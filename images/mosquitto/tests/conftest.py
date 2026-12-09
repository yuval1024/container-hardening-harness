"""
Test fixtures for mosquitto image tests.

Imports shared helpers from lib/test_helpers.py and adds mosquitto-specific
fixtures (--image flag, container helpers) plus a minimal, dependency-free
MQTT 3.1.1 client implemented with raw packets over a TCP socket
(CONNECT/CONNACK, PUBLISH QoS0-2, SUBSCRIBE/SUBACK, UNSUBSCRIBE, PING, will,
retain) so the suite has no dependency on paho-mqtt being installed.
"""

import os
import socket
import struct
import sys
import tempfile
import time
from pathlib import Path

# Add shared lib to path
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import pytest
from test_helpers import (
    cleanup_container,
    removed_on_error,
)

import docker

DEFAULT_IMAGE = "localhost/safecontainers/mosquitto:2.1.2-hardened"
MQTT_PORT = 1883

# Test listener config (mirrors the official mosquitto-no-auth.conf)
ANON_CONF = "listener 1883\nallow_anonymous true\n"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--image",
        action="store",
        default=DEFAULT_IMAGE,
        help="Container image tag to test",
    )


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def mosquitto_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


# ---------------------------------------------------------------------------
# Minimal raw MQTT 3.1.1 client
# ---------------------------------------------------------------------------

CONNECT, CONNACK, PUBLISH, PUBACK, PUBREC, PUBREL, PUBCOMP = 1, 2, 3, 4, 5, 6, 7
SUBSCRIBE, SUBACK, UNSUBSCRIBE, UNSUBACK, PINGREQ, PINGRESP, DISCONNECT = (
    8, 9, 10, 11, 12, 13, 14,
)


def _mqtt_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("!H", len(b)) + b


def _remaining_len(n: int) -> bytes:
    out = bytearray()
    while True:
        byte = n % 128
        n //= 128
        if n > 0:
            byte |= 0x80
        out.append(byte)
        if n == 0:
            return bytes(out)


class Message:
    def __init__(self, topic: str, payload: bytes, qos: int, retain: bool):
        self.topic = topic
        self.payload = payload
        self.qos = qos
        self.retain = retain

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"Message({self.topic!r}, {self.payload!r}, qos={self.qos}, retain={self.retain})"


class MqttClient:
    """Dependency-free MQTT 3.1.1 client. Interleaved PUBLISH frames received
    while awaiting an ack are buffered (never discarded)."""

    def __init__(
        self,
        port: int,
        host: str = "127.0.0.1",
        client_id: str | None = None,
        username: str | None = None,
        password: str | None = None,
        will: tuple[str, bytes, int, bool] | None = None,
        clean_session: bool = True,
        keepalive: int = 60,
        timeout: float = 5.0,
    ):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self.buf = b""
        self.pending: list[Message] = []
        self._mid = 0
        self.client_id = client_id or f"sc-test-{time.time_ns()}"
        self.connack_rc = self._connect(username, password, will, clean_session, keepalive)

    # --- low-level framing ---------------------------------------------------

    def _recv_exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("broker closed connection")
            self.buf += chunk
        data, self.buf = self.buf[:n], self.buf[n:]
        return data

    def _read_packet(self) -> tuple[int, int, bytes]:
        first = self._recv_exact(1)[0]
        ptype, flags = first >> 4, first & 0x0F
        mult, length = 1, 0
        while True:
            byte = self._recv_exact(1)[0]
            length += (byte & 0x7F) * mult
            if not byte & 0x80:
                break
            mult *= 128
        return ptype, flags, self._recv_exact(length) if length else b""

    def _send(self, ptype: int, flags: int, body: bytes) -> None:
        self.sock.sendall(bytes([(ptype << 4) | flags]) + _remaining_len(len(body)) + body)

    def _next_mid(self) -> int:
        self._mid = (self._mid % 65535) + 1
        return self._mid

    def _handle_publish(self, flags: int, body: bytes) -> Message:
        qos = (flags >> 1) & 0x03
        retain = bool(flags & 0x01)
        (tlen,) = struct.unpack("!H", body[:2])
        topic = body[2 : 2 + tlen].decode("utf-8")
        rest = body[2 + tlen :]
        if qos > 0:
            (mid,) = struct.unpack("!H", rest[:2])
            payload = rest[2:]
            if qos == 1:
                self._send(PUBACK, 0, struct.pack("!H", mid))
            else:
                self._send(PUBREC, 0, struct.pack("!H", mid))
        else:
            payload = rest
        return Message(topic, payload, qos, retain)

    def _await(self, want_type: int) -> tuple[int, bytes]:
        """Read packets until want_type arrives; buffer PUBLISH, answer PUBREL."""
        while True:
            ptype, flags, body = self._read_packet()
            if ptype == PUBLISH:
                self.pending.append(self._handle_publish(flags, body))
            elif ptype == PUBREL:
                self._send(PUBCOMP, 0, body[:2])
            elif ptype == want_type:
                return flags, body
            elif ptype == PINGRESP:
                continue
            else:
                raise AssertionError(
                    f"unexpected packet type {ptype} while waiting for {want_type}"
                )

    # --- MQTT operations ------------------------------------------------------

    def _connect(self, username, password, will, clean_session, keepalive) -> int:
        flags = 0x02 if clean_session else 0x00
        payload = _mqtt_str(self.client_id)
        if will is not None:
            wtopic, wpayload, wqos, wretain = will
            flags |= 0x04 | (wqos << 3) | (0x20 if wretain else 0)
            payload += _mqtt_str(wtopic)
            payload += struct.pack("!H", len(wpayload)) + wpayload
        if username is not None:
            flags |= 0x80
            payload += _mqtt_str(username)
        if password is not None:
            flags |= 0x40
            pw = password.encode("utf-8")
            payload += struct.pack("!H", len(pw)) + pw
        vh = _mqtt_str("MQTT") + bytes([0x04, flags]) + struct.pack("!H", keepalive)
        self._send(CONNECT, 0, vh + payload)
        ptype, _, body = self._read_packet()
        assert ptype == CONNACK, f"expected CONNACK, got type {ptype}"
        return body[1]

    def subscribe(self, topic: str, qos: int = 0) -> int:
        mid = self._next_mid()
        self._send(SUBSCRIBE, 0x02, struct.pack("!H", mid) + _mqtt_str(topic) + bytes([qos]))
        _, body = self._await(SUBACK)
        (ack_mid,) = struct.unpack("!H", body[:2])
        assert ack_mid == mid
        granted = body[2]
        assert granted != 0x80, f"subscription to {topic!r} refused"
        return granted

    def unsubscribe(self, topic: str) -> None:
        mid = self._next_mid()
        self._send(UNSUBSCRIBE, 0x02, struct.pack("!H", mid) + _mqtt_str(topic))
        _, body = self._await(UNSUBACK)
        (ack_mid,) = struct.unpack("!H", body[:2])
        assert ack_mid == mid

    def publish(self, topic: str, payload: bytes, qos: int = 0, retain: bool = False) -> None:
        flags = (qos << 1) | (1 if retain else 0)
        body = _mqtt_str(topic)
        mid = None
        if qos > 0:
            mid = self._next_mid()
            body += struct.pack("!H", mid)
        body += payload
        self._send(PUBLISH, flags, body)
        if qos == 1:
            _, ack = self._await(PUBACK)
            assert struct.unpack("!H", ack[:2])[0] == mid
        elif qos == 2:
            _, rec = self._await(PUBREC)
            assert struct.unpack("!H", rec[:2])[0] == mid
            self._send(PUBREL, 0x02, struct.pack("!H", mid))
            _, comp = self._await(PUBCOMP)
            assert struct.unpack("!H", comp[:2])[0] == mid

    def recv_message(self, timeout: float = 5.0) -> Message:
        if self.pending:
            return self.pending.pop(0)
        old = self.sock.gettimeout()
        self.sock.settimeout(timeout)
        try:
            while True:
                try:
                    ptype, flags, body = self._read_packet()
                except socket.timeout:
                    raise TimeoutError(f"no PUBLISH within {timeout}s") from None
                if ptype == PUBLISH:
                    return self._handle_publish(flags, body)
                if ptype == PUBREL:
                    self._send(PUBCOMP, 0, body[:2])
        finally:
            self.sock.settimeout(old)

    def ping(self) -> None:
        self._send(PINGREQ, 0, b"")
        self._await(PINGRESP)

    def disconnect(self) -> None:
        try:
            self._send(DISCONNECT, 0, b"")
        finally:
            self.close()

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Container helpers
# ---------------------------------------------------------------------------


def write_conf(text: str) -> str:
    """Write a config to a temp file readable by the container user (chmod 644,
    NamedTemporaryFile default 0600 is unreadable for uid 10001)."""
    f = tempfile.NamedTemporaryFile(
        mode="w", suffix=".conf", prefix="sc-mosquitto-", delete=False
    )
    f.write(text)
    f.close()
    os.chmod(f.name, 0o644)
    return f.name


def run_mosquitto(docker_client, image, conf_text=None, extra_mounts=None, **kwargs):
    """Start a mosquitto container on a random host port; return (container, host_port).

    conf_text, if given, is mounted over /mosquitto/config/mosquitto.conf (the
    path the default CMD points at)."""
    volumes = dict(extra_mounts or {})
    if conf_text is not None:
        conf_path = write_conf(conf_text)
        volumes[conf_path] = {"bind": "/mosquitto/config/mosquitto.conf", "mode": "ro"}
    name = f"sc-mosquitto-test-{time.time_ns()}"
    container = docker_client.containers.run(
        image,
        detach=True,
        name=name,
        ports={f"{MQTT_PORT}/tcp": None},
        volumes=volumes or None,
        **kwargs,
    )
    with removed_on_error(container):
        container.reload()
        binding = container.attrs["NetworkSettings"]["Ports"][f"{MQTT_PORT}/tcp"]
        host_port = int(binding[0]["HostPort"])
    return container, host_port


def wait_for_connack(port: int, timeout: float = 30.0):
    """Wait until the broker answers a CONNECT with any CONNACK; return the rc
    (0 = accepted, 5 = not authorized, ...) or None on timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            c = MqttClient(port, timeout=2)
            rc = c.connack_rc
            c.close()
            return rc
        except Exception:
            time.sleep(0.5)
    return None


@pytest.fixture(scope="module")
def broker(docker_client, mosquitto_image):
    """Module-scoped broker with an anonymous listener on 1883 (mounted conf)."""
    container, port = run_mosquitto(docker_client, mosquitto_image, conf_text=ANON_CONF)
    try:
        rc = wait_for_connack(port)
        assert rc == 0, f"broker did not accept connections within 30s (rc={rc})"
        yield container, port
    finally:
        cleanup_container(container)


@pytest.fixture()
def client(broker):
    """Fresh connected MQTT client per test."""
    _, port = broker
    c = MqttClient(port)
    assert c.connack_rc == 0
    yield c
    c.close()
