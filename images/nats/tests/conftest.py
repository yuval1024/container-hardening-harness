"""
Test fixtures for NATS server image tests.

Dependency-free: a minimal NATS text-protocol client plus HTTP monitoring helpers.
"""

import json
import socket
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import pytest
from test_helpers import (
    cleanup_container,
    removed_on_error,
)

import docker

DEFAULT_IMAGE = "localhost/safecontainers/nats:2.14.3-hardened"
CLIENT_PORT = 4222
MONITOR_PORT = 8222


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE,
                     help="Container image tag to test")


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def nats_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


class NatsClient:
    """Minimal NATS text-protocol client (INFO/CONNECT/PUB/SUB/MSG/PING)."""

    def __init__(self, port: int, host: str = "127.0.0.1", timeout: float = 5.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.buf = b""
        self.pending: list[tuple[str, bytes, str]] = []  # MSGs seen while awaiting PONG
        self.info = json.loads(self._read_line().split(b" ", 1)[1])
        self._send('CONNECT {"verbose":false,"pedantic":false}')
        self.ping()

    def _send(self, line: str, payload: bytes | None = None) -> None:
        data = line.encode() + b"\r\n"
        if payload is not None:
            data += payload + b"\r\n"
        self.sock.sendall(data)

    def _read_line(self) -> bytes:
        while b"\r\n" not in self.buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("nats closed connection")
            self.buf += chunk
        line, self.buf = self.buf.split(b"\r\n", 1)
        return line

    def _read_exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("nats closed connection")
            self.buf += chunk
        data, self.buf = self.buf[:n], self.buf[n:]
        return data

    def _parse_msg(self, line: bytes) -> tuple[str, bytes, str]:
        parts = line.decode().split()
        # MSG <subject> <sid> [reply-to] <#bytes>
        if len(parts) == 5:
            _, subject, _sid, reply, nbytes = parts
        else:
            _, subject, _sid, nbytes = parts
            reply = ""
        payload = self._read_exact(int(nbytes))
        self._read_exact(2)
        return subject, payload, reply

    def ping(self) -> None:
        self._send("PING")
        while True:
            line = self._read_line()
            if line == b"PONG":
                return
            if line.startswith(b"MSG "):
                # a delivery interleaved with our PONG — keep it for next_msg()
                self.pending.append(self._parse_msg(line))
                continue
            if line == b"PING":
                self._send("PONG")
                continue
            if line.startswith(b"-ERR"):
                raise RuntimeError(line.decode())

    def sub(self, subject: str, sid: str = "1") -> None:
        self._send(f"SUB {subject} {sid}")
        self.ping()

    def pub(self, subject: str, payload: bytes, reply: str = "") -> None:
        rp = f" {reply}" if reply else ""
        self._send(f"PUB {subject}{rp} {len(payload)}", payload)
        self.ping()

    def next_msg(self, timeout: float = 5.0) -> tuple[str, bytes, str]:
        """Return (subject, payload, reply) of the next MSG."""
        if self.pending:
            return self.pending.pop(0)
        self.sock.settimeout(timeout)
        while True:
            line = self._read_line()
            if line.startswith(b"MSG "):
                return self._parse_msg(line)
            if line == b"PING":
                self._send("PONG")

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


def monitor_get(port: int, path: str, timeout: float = 5.0) -> tuple[int, dict]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
        body = r.read()
        return r.status, (json.loads(body) if body.strip().startswith(b"{") else {})


def run_nats(docker_client, image, command=None, **kwargs):
    """Start a nats container with client+monitor ports on random host ports."""
    name = f"sc-nats-test-{time.time_ns()}"
    container = docker_client.containers.run(
        image,
        command=command,
        detach=True,
        name=name,
        ports={f"{CLIENT_PORT}/tcp": None, f"{MONITOR_PORT}/tcp": None},
        **kwargs,
    )
    with removed_on_error(container):
        container.reload()
        ports = container.attrs["NetworkSettings"]["Ports"]
        client_port = int(ports[f"{CLIENT_PORT}/tcp"][0]["HostPort"])
        monitor_port = int(ports[f"{MONITOR_PORT}/tcp"][0]["HostPort"])
    return container, client_port, monitor_port


def wait_healthy(monitor_port: int, timeout: int = 30) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            status, _ = monitor_get(monitor_port, "/healthz", timeout=2)
            if status == 200:
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


@pytest.fixture(scope="module")
def nats_container(docker_client, nats_image):
    container, client_port, monitor_port = run_nats(docker_client, nats_image)
    try:
        assert wait_healthy(monitor_port), "nats did not become healthy within 30s"
        yield container, client_port, monitor_port
    finally:
        cleanup_container(container)


@pytest.fixture()
def nc(nats_container):
    _, client_port, _ = nats_container
    client = NatsClient(client_port)
    yield client
    client.close()
