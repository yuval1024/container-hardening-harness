"""
Test fixtures for CoreDNS image tests (hardened AND vanilla — vanilla is ground truth).

DNS client: dnspython when installed, else a minimal raw-socket DNS
implementation (same result shape) — both speak UDP and TCP.

The official image (and ours, mirroring it) is ENTRYPOINT ["/coredns"] with no
CMD: `command=[...]` in the Docker SDK supplies ARGS to /coredns (never repeat
the binary name). With no args and no /Corefile, coredns serves the default
config (whoami on .:53, UDP+TCP).
"""

import contextlib
import random
import socket
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import pytest
from test_helpers import (
    cleanup_container,
    is_vanilla,
    removed_on_error,
)

import docker

# Names the test module imports from this conftest.
__all__ = [
    "DNS_PORT",
    "HEALTH_PORT",
    "METRICS_PORT",
    "ZONE_COREFILE",
    "ZONE_FILE",
    "ZONE_NAME",
    "coredns",
    "dns_query",
    "is_vanilla",
    "start_coredns",
    "wait_for_dns",
    "write_config_dir",
]

DEFAULT_IMAGE = "localhost/safecontainers/coredns:1.14.4-hardened"
DNS_PORT = 53
HEALTH_PORT = 8080
METRICS_PORT = 9153

try:
    import dns.message
    import dns.query
    import dns.rcode
    import dns.rdatatype

    HAVE_DNSPYTHON = True
except ImportError:  # pragma: no cover - environment-dependent
    HAVE_DNSPYTHON = False


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE,
                     help="Container image tag to test")


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def coredns_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


# ---------------------------------------------------------------------------
# DNS client: dnspython if available, else raw sockets. Both return DnsResult.
# ---------------------------------------------------------------------------

class DnsResult:
    """rcode as text ('NOERROR', 'NXDOMAIN', ...) + (name, type, rdata-text)
    tuples for each section. rdata text is unquoted for TXT."""

    def __init__(self, rcode: str, answers, authority, additional):
        self.rcode = rcode
        self.answers = answers
        self.authority = authority
        self.additional = additional

    def records(self, section, rtype):
        return [r for r in getattr(self, section) if r[1] == rtype]

    def rdata(self, rtype, section="answers"):
        return [r[2] for r in getattr(self, section) if r[1] == rtype]


_RCODES = {0: "NOERROR", 1: "FORMERR", 2: "SERVFAIL", 3: "NXDOMAIN",
           4: "NOTIMP", 5: "REFUSED"}
_QTYPES = {"A": 1, "NS": 2, "CNAME": 5, "SOA": 6, "TXT": 16, "AAAA": 28,
           "SRV": 33}
_QTYPE_NAMES = {v: k for k, v in _QTYPES.items()}


def _encode_name(name: str) -> bytes:
    out = b""
    for label in name.rstrip(".").split("."):
        if label:
            out += bytes([len(label)]) + label.encode()
    return out + b"\x00"


def _decode_name(msg: bytes, off: int) -> tuple[str, int]:
    labels, jumped, guard = [], False, 0
    end = off
    while True:
        guard += 1
        assert guard < 128, "DNS name decompression loop"
        length = msg[off]
        if length & 0xC0 == 0xC0:  # compression pointer
            if not jumped:
                end = off + 2
            off = ((length & 0x3F) << 8) | msg[off + 1]
            jumped = True
            continue
        if length == 0:
            if not jumped:
                end = off + 1
            break
        labels.append(msg[off + 1:off + 1 + length].decode(errors="replace"))
        off += 1 + length
    return ".".join(labels) + ".", end


def _decode_rdata(msg: bytes, rtype: int, off: int, rdlen: int) -> str:
    data = msg[off:off + rdlen]
    if rtype == 1 and rdlen == 4:  # A
        return socket.inet_ntop(socket.AF_INET, data)
    if rtype == 28 and rdlen == 16:  # AAAA
        return socket.inet_ntop(socket.AF_INET6, data)
    if rtype == 16:  # TXT: concat character-strings
        txt, i = [], 0
        while i < rdlen:
            n = data[i]
            txt.append(data[i + 1:i + 1 + n].decode(errors="replace"))
            i += 1 + n
        return "".join(txt)
    if rtype in (2, 5, 6):  # NS, CNAME, SOA -> (m)name only
        name, _ = _decode_name(msg, off)
        return name
    return data.hex()


def _raw_dns_query(host, port, name, rtype_txt, tcp, timeout):
    rtype = _QTYPES[rtype_txt]
    qid = random.randint(0, 0xFFFF)
    # header: id, flags RD, qdcount=1
    query = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    query += _encode_name(name) + struct.pack(">HH", rtype, 1)

    if tcp:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.sendall(struct.pack(">H", len(query)) + query)
            hdr = b""
            while len(hdr) < 2:
                chunk = s.recv(2 - len(hdr))
                assert chunk, "TCP DNS: connection closed before length"
                hdr += chunk
            (rlen,) = struct.unpack(">H", hdr)
            msg = b""
            while len(msg) < rlen:
                chunk = s.recv(rlen - len(msg))
                assert chunk, "TCP DNS: connection closed mid-message"
                msg += chunk
    else:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(timeout)
            s.sendto(query, (host, port))
            msg, _ = s.recvfrom(65535)

    (rid, flags, qd, an, ns, ar) = struct.unpack(">HHHHHH", msg[:12])
    assert rid == qid, "DNS response id mismatch"
    rcode = _RCODES.get(flags & 0xF, str(flags & 0xF))
    off = 12
    for _ in range(qd):  # skip question section
        _, off = _decode_name(msg, off)
        off += 4
    sections = []
    for count in (an, ns, ar):
        recs = []
        for _ in range(count):
            rname, off = _decode_name(msg, off)
            rrtype, _, _, rdlen = struct.unpack(">HHIH", msg[off:off + 10])
            off += 10
            if rrtype == 41:  # OPT pseudo-record (EDNS) — skip
                off += rdlen
                continue
            recs.append((rname, _QTYPE_NAMES.get(rrtype, str(rrtype)),
                         _decode_rdata(msg, rrtype, off, rdlen)))
            off += rdlen
        sections.append(recs)
    return DnsResult(rcode, *sections)


def _dnspython_query(host, port, name, rtype_txt, tcp, timeout):
    q = dns.message.make_query(name, rtype_txt)
    fn = dns.query.tcp if tcp else dns.query.udp
    r = fn(q, host, port=port, timeout=timeout)

    def conv(rrsets):
        out = []
        for rrset in rrsets:
            for rr in rrset:
                text = rr.to_text()
                if rrset.rdtype == dns.rdatatype.TXT:
                    text = "".join(
                        s.decode(errors="replace") for s in rr.strings)
                elif rrset.rdtype == dns.rdatatype.SOA:
                    text = text.split()[0]  # mname only, like the raw client
                out.append((str(rrset.name),
                            dns.rdatatype.to_text(rrset.rdtype), text))
        return out

    return DnsResult(dns.rcode.to_text(r.rcode()), conv(r.answer),
                     conv(r.authority), conv(r.additional))


def dns_query(port, name, rtype="A", tcp=False, host="127.0.0.1",
              timeout=5.0) -> DnsResult:
    """Query 127.0.0.1:<port>; dnspython if installed, else raw sockets."""
    if HAVE_DNSPYTHON:
        return _dnspython_query(host, port, name, rtype, tcp, timeout)
    return _raw_dns_query(host, port, name, rtype, tcp, timeout)


def wait_for_dns(port, name="ready-probe.invalid.", rtype="A", tcp=False,
                 timeout=30, expect_rcode=None, expect_answer=False) -> bool:
    """Poll until the server answers (optionally with a given rcode/answers)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            r = dns_query(port, name, rtype, tcp=tcp, timeout=2.0)
            if expect_rcode is not None and r.rcode != expect_rcode:
                raise AssertionError(f"rcode {r.rcode}")
            if expect_answer and not r.answers:
                raise AssertionError("no answers yet")
            return True
        except Exception:
            time.sleep(0.5)
    return False


# ---------------------------------------------------------------------------
# Container helpers
# ---------------------------------------------------------------------------

ZONE_NAME = "example.test"
ZONE_FILE = f"""\
$ORIGIN {ZONE_NAME}.
$TTL 3600
@\tIN\tSOA\tns1.{ZONE_NAME}. admin.{ZONE_NAME}. (2026070401 7200 3600 1209600 300)
@\tIN\tNS\tns1.{ZONE_NAME}.
ns1\tIN\tA\t10.53.0.1
www\tIN\tA\t10.53.0.10
www\tIN\tAAAA\tfd00:53::10
txt\tIN\tTXT\t"sc-coredns-txt-payload"
"""

ZONE_COREFILE = f"""\
{ZONE_NAME}:53 {{
    file /etc/coredns/db.{ZONE_NAME}
    health :{HEALTH_PORT}
    prometheus :{METRICS_PORT}
    errors
}}
"""


def write_config_dir(tmp_path, corefile_text, zone_file_text=None):
    """Write Corefile (+ optional zone file) into a world-readable dir to be
    mounted at /etc/coredns (container user is non-root on both variants)."""
    cfg = tmp_path / "coredns-cfg"
    cfg.mkdir(parents=True, exist_ok=True)
    cfg.chmod(0o755)
    (cfg / "Corefile").write_text(corefile_text)
    (cfg / "Corefile").chmod(0o644)
    if zone_file_text is not None:
        zf = cfg / f"db.{ZONE_NAME}"
        zf.write_text(zone_file_text)
        zf.chmod(0o644)
    return cfg


def start_coredns(docker_client, image, config_dir=None, extra_tcp_ports=(),
                  command=None, network=None, name=None):
    """Start a coredns container with RANDOM host ports for 53/udp + 53/tcp
    (and any extra TCP ports). config_dir, if given, is mounted read-only at
    /etc/coredns and -conf /etc/coredns/Corefile is passed (unless a custom
    command already is). Returns (container, {'53/udp': hostport, ...})."""
    name = name or f"sc-coredns-test-{time.time_ns()}"
    ports = {f"{DNS_PORT}/udp": None, f"{DNS_PORT}/tcp": None}
    for p in extra_tcp_ports:
        ports[f"{p}/tcp"] = None
    volumes = {}
    if config_dir is not None:
        volumes[str(config_dir)] = {"bind": "/etc/coredns", "mode": "ro"}
        if command is None:
            command = ["-conf", "/etc/coredns/Corefile"]
    container = docker_client.containers.run(
        image,
        command=command,  # args to ENTRYPOINT ["/coredns"] on both variants
        detach=True,
        name=name,
        ports=ports,
        volumes=volumes,
        network=network,
    )
    with removed_on_error(container):
        container.reload()
        mapped = {}
        for key, binding in (container.attrs["NetworkSettings"]["Ports"] or {}).items():
            if binding:
                mapped[key] = int(binding[0]["HostPort"])
    return container, mapped


@contextlib.contextmanager
def coredns(docker_client, image, **kwargs):
    """Context manager: start coredns, yield (container, mapped), clean up."""
    container, mapped = start_coredns(docker_client, image, **kwargs)
    try:
        yield container, mapped
    finally:
        cleanup_container(container)


@pytest.fixture(scope="module")
def zone_container(docker_client, coredns_image, tmp_path_factory):
    """Module-scoped coredns serving the example.test zone via the file
    plugin, with health (:8080) and prometheus (:9153) enabled."""
    cfg = write_config_dir(tmp_path_factory.mktemp("zone"),
                           ZONE_COREFILE, ZONE_FILE)
    container, mapped = start_coredns(
        docker_client, coredns_image, config_dir=cfg,
        extra_tcp_ports=(HEALTH_PORT, METRICS_PORT))
    try:
        assert wait_for_dns(mapped[f"{DNS_PORT}/udp"], f"www.{ZONE_NAME}.",
                            "A", timeout=30, expect_rcode="NOERROR",
                            expect_answer=True), \
            "coredns did not serve the zone within 30s"
        yield container, mapped
    finally:
        cleanup_container(container)
