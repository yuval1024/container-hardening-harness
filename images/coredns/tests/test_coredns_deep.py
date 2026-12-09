"""
Deep functional tests for coredns (hardened AND vanilla — vanilla is ground truth).

Run:
    python3 -m pytest test_coredns_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/coredns:1.14.4-hardened
    python3 -m pytest test_coredns_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/coredns:1.14.4-vanilla

DNS queries use dnspython when installed, else a raw-socket fallback (conftest).
All host ports are random (docker-assigned), 53/udp and 53/tcp both mapped.
Sanctioned vanilla-parity exceptions are enumerated in ../TESTING.md ("Known
deltas"); tests gated on them reference that section in their skip reason.
"""

import time

import pytest
from conftest import (
    DNS_PORT,
    HEALTH_PORT,
    METRICS_PORT,
    ZONE_COREFILE,
    ZONE_FILE,
    ZONE_NAME,
    coredns,
    dns_query,
    is_vanilla,
    start_coredns,
    wait_for_dns,
    write_config_dir,
)
from test_helpers import cleanup_container, http_get, image_version

UDP = f"{DNS_PORT}/udp"
TCP = f"{DNS_PORT}/tcp"


class TestBinaryIdentity:
    def test_version_matches_tag(self, zone_container, coredns_image):
        container, _ = zone_container
        # exec-form works on both variants (vanilla is distroless: no shell)
        exit_code, output = container.exec_run(["/coredns", "-version"])
        assert exit_code == 0
        assert f"CoreDNS-{image_version(coredns_image)}" in output.decode()

    def test_runs_as_nonroot_uid_10001(self, docker_client, zone_container,
                                       coredns_image):
        if is_vanilla(coredns_image):
            pytest.skip("sanctioned exception (TESTING.md Known deltas): "
                        "official distroless image runs as nonroot 65532, not "
                        "our 10001 convention (both distroless: no `id` binary)")
        container, _ = zone_container
        # Both variants are distroless (no `id`, no shell): assert the declared
        # user and read the live process uid with `docker top`.
        assert container.attrs["Config"]["User"] == "10001:10001"
        top = docker_client.api.top(container.id)
        uid_col = top["Titles"].index("UID")
        uids = {proc[uid_col] for proc in top["Processes"]}
        assert "root" not in uids, f"process running as root: {uids}"
        assert uids == {"10001"}, f"expected all procs uid 10001, got {uids}"


class TestDefaultConfig:
    def test_default_whoami_responds_udp(self, docker_client, coredns_image):
        # No Corefile anywhere -> default config: whoami on .:53
        with coredns(docker_client, coredns_image) as (_, mapped):
            assert wait_for_dns(mapped[UDP], "example.org.", "A", timeout=30,
                                expect_rcode="NOERROR")
            r = dns_query(mapped[UDP], "example.org.", "A")
            assert r.rcode == "NOERROR"
            assert r.answers == []  # whoami answers via the additional section
            assert r.records("additional", "SRV") or r.records("additional", "A")

    def test_default_whoami_responds_tcp(self, docker_client, coredns_image):
        with coredns(docker_client, coredns_image) as (_, mapped):
            assert wait_for_dns(mapped[UDP], "example.org.", "A", timeout=30,
                                expect_rcode="NOERROR")
            r = dns_query(mapped[TCP], "example.org.", "A", tcp=True)
            assert r.rcode == "NOERROR"


class TestFileZone:
    """file-plugin zone serving: Corefile + zone file mounted at /etc/coredns."""

    def test_a_record_udp(self, zone_container):
        _, mapped = zone_container
        r = dns_query(mapped[UDP], f"www.{ZONE_NAME}.", "A")
        assert r.rcode == "NOERROR"
        assert "10.53.0.10" in r.rdata("A")

    def test_a_record_tcp(self, zone_container):
        _, mapped = zone_container
        r = dns_query(mapped[TCP], f"www.{ZONE_NAME}.", "A", tcp=True)
        assert r.rcode == "NOERROR"
        assert "10.53.0.10" in r.rdata("A")

    def test_aaaa_record(self, zone_container):
        _, mapped = zone_container
        r = dns_query(mapped[UDP], f"www.{ZONE_NAME}.", "AAAA")
        assert r.rcode == "NOERROR"
        assert "fd00:53::10" in r.rdata("AAAA")

    def test_txt_record(self, zone_container):
        _, mapped = zone_container
        r = dns_query(mapped[UDP], f"txt.{ZONE_NAME}.", "TXT")
        assert r.rcode == "NOERROR"
        assert "sc-coredns-txt-payload" in r.rdata("TXT")

    def test_soa_record(self, zone_container):
        _, mapped = zone_container
        r = dns_query(mapped[UDP], f"{ZONE_NAME}.", "SOA")
        assert r.rcode == "NOERROR"
        assert any(v.startswith(f"ns1.{ZONE_NAME}.") for v in r.rdata("SOA"))

    def test_ns_record(self, zone_container):
        _, mapped = zone_container
        r = dns_query(mapped[UDP], f"{ZONE_NAME}.", "NS")
        assert r.rcode == "NOERROR"
        assert f"ns1.{ZONE_NAME}." in r.rdata("NS")

    def test_nxdomain_with_soa_authority(self, zone_container):
        _, mapped = zone_container
        r = dns_query(mapped[UDP], f"no-such-name.{ZONE_NAME}.", "A")
        assert r.rcode == "NXDOMAIN"
        assert r.answers == []
        assert r.records("authority", "SOA"), "negative answer must carry SOA"


class TestEndpoints:
    def test_health_endpoint(self, zone_container):
        _, mapped = zone_container
        status, body, _ = http_get(mapped[f"{HEALTH_PORT}/tcp"], "/health")
        assert status == 200
        assert "OK" in body

    def test_prometheus_build_info(self, zone_container, coredns_image):
        _, mapped = zone_container
        status, body, _ = http_get(mapped[f"{METRICS_PORT}/tcp"], "/metrics")
        assert status == 200
        assert "coredns_build_info" in body
        assert f'version="{image_version(coredns_image)}"' in body

    def test_prometheus_counts_requests(self, zone_container):
        _, mapped = zone_container
        for _ in range(3):
            dns_query(mapped[UDP], f"www.{ZONE_NAME}.", "A")
        lines: list[str] = []
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            _, body, _ = http_get(mapped[f"{METRICS_PORT}/tcp"], "/metrics")
            lines = [ln for ln in body.splitlines()
                     if ln.startswith("coredns_dns_requests_total")]
            if lines and any(float(ln.rsplit(" ", 1)[1]) >= 3 for ln in lines):
                return
            time.sleep(0.5)
        pytest.fail(f"coredns_dns_requests_total did not reach 3: {lines}")


class TestForward:
    def test_forward_to_second_coredns(self, docker_client, coredns_image,
                                       tmp_path):
        """forward plugin: front coredns forwards to a second coredns that
        serves the zone via the file plugin (upstream referenced by IP —
        forward TO accepts IPs, not container names)."""
        ts = time.time_ns()
        net = docker_client.networks.create(f"sc-coredns-testnet-{ts}")
        upstream = front = None
        try:
            up_cfg = write_config_dir(tmp_path / "up", ZONE_COREFILE, ZONE_FILE)
            upstream, _ = start_coredns(
                docker_client, coredns_image, config_dir=up_cfg,
                network=net.name, name=f"sc-coredns-test-upstream-{ts}")
            upstream.reload()
            up_ip = upstream.attrs["NetworkSettings"]["Networks"][net.name]["IPAddress"]

            front_corefile = f".:53 {{\n    forward . {up_ip}:53\n    errors\n}}\n"
            front_cfg = write_config_dir(tmp_path / "front", front_corefile)
            front, mapped = start_coredns(
                docker_client, coredns_image, config_dir=front_cfg,
                network=net.name, name=f"sc-coredns-test-front-{ts}")

            assert wait_for_dns(mapped[UDP], f"www.{ZONE_NAME}.", "A",
                                timeout=30, expect_rcode="NOERROR",
                                expect_answer=True), "forward chain not ready"
            r = dns_query(mapped[UDP], f"www.{ZONE_NAME}.", "A")
            assert r.rcode == "NOERROR"
            assert "10.53.0.10" in r.rdata("A")
            # NXDOMAIN propagates through the forwarder too
            r2 = dns_query(mapped[UDP], f"missing.{ZONE_NAME}.", "A")
            assert r2.rcode == "NXDOMAIN"
        finally:
            cleanup_container(front)
            cleanup_container(upstream)
            net.remove()


class TestLifecycle:
    def test_invalid_corefile_exits_nonzero(self, docker_client, coredns_image,
                                            tmp_path):
        # Note: brace/zone garbage parses as zone names (verified) — an unknown
        # directive is what reliably fails Corefile parsing.
        cfg = write_config_dir(tmp_path, ".:53 {\n    no_such_plugin_sc\n}\n")
        container, _ = start_coredns(docker_client, coredns_image,
                                     config_dir=cfg)
        try:
            result = container.wait(timeout=30)
            assert result["StatusCode"] != 0, \
                "coredns accepted an invalid Corefile"
        finally:
            cleanup_container(container)

    def test_graceful_stop_sigterm_exit0(self, docker_client, coredns_image,
                                         tmp_path):
        cfg = write_config_dir(tmp_path, ZONE_COREFILE, ZONE_FILE)
        with coredns(docker_client, coredns_image,
                     config_dir=cfg) as (container, mapped):
            assert wait_for_dns(mapped[UDP], f"www.{ZONE_NAME}.", "A",
                                timeout=30, expect_rcode="NOERROR")
            container.stop(timeout=15)
            state = docker_client.api.inspect_container(container.id)["State"]
            assert state["Running"] is False
            assert state["ExitCode"] == 0, f"non-graceful exit: {state['ExitCode']}"

    def test_restart_keeps_serving(self, docker_client, coredns_image,
                                   tmp_path):
        cfg = write_config_dir(tmp_path, ZONE_COREFILE, ZONE_FILE)
        with coredns(docker_client, coredns_image,
                     config_dir=cfg) as (container, mapped):
            assert wait_for_dns(mapped[UDP], f"www.{ZONE_NAME}.", "A",
                                timeout=30, expect_rcode="NOERROR")
            container.restart(timeout=10)
            container.reload()
            new_udp = int(container.attrs["NetworkSettings"]["Ports"][UDP][0]["HostPort"])
            assert wait_for_dns(new_udp, f"www.{ZONE_NAME}.", "A", timeout=30,
                                expect_rcode="NOERROR", expect_answer=True), \
                "not serving after restart"
