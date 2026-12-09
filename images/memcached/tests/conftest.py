"""
Test fixtures for memcached image tests.

Imports shared helpers from lib/test_helpers.py and adds
memcached-specific fixtures (--image flag, container fixture, protocol client).
"""

import socket
import sys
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

DEFAULT_IMAGE = "localhost/safecontainers/memcached:1.6.43-hardened"
MEMCACHED_PORT = 11211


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
def memcached_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


class McClient:
    """Minimal memcached text-protocol client (dependency-free)."""

    def __init__(self, port: int, host: str = "127.0.0.1", timeout: float = 5.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.buf = b""

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass

    def _read_line(self) -> bytes:
        while b"\r\n" not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("memcached closed connection")
            self.buf += chunk
        line, self.buf = self.buf.split(b"\r\n", 1)
        return line

    def _read_exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("memcached closed connection")
            self.buf += chunk
        data, self.buf = self.buf[:n], self.buf[n:]
        return data

    def command(self, line: str) -> bytes:
        """Send one command line, return the first response line."""
        self.sock.sendall(line.encode() + b"\r\n")
        return self._read_line()

    def store(self, verb: str, key: str, value: bytes, flags: int = 0, exptime: int = 0,
              cas: int | None = None) -> bytes:
        header = f"{verb} {key} {flags} {exptime} {len(value)}"
        if cas is not None:
            header += f" {cas}"
        self.sock.sendall(header.encode() + b"\r\n" + value + b"\r\n")
        return self._read_line()

    def get(self, key: str, verb: str = "get") -> tuple[bytes, int] | None:
        """Return (value, cas) for gets / (value, 0) for get, or None on miss."""
        self.sock.sendall(f"{verb} {key}\r\n".encode())
        line = self._read_line()
        if line == b"END":
            return None
        # VALUE <key> <flags> <bytes> [<cas>]
        parts = line.split()
        nbytes = int(parts[3])
        cas = int(parts[4]) if len(parts) > 4 else 0
        value = self._read_exact(nbytes)
        self._read_exact(2)  # trailing \r\n
        end = self._read_line()
        assert end == b"END", f"expected END, got {end!r}"
        return value, cas

    def stats(self, sub: str = "") -> dict[str, str]:
        cmd = f"stats {sub}".strip()
        self.sock.sendall(cmd.encode() + b"\r\n")
        out: dict[str, str] = {}
        while True:
            line = self._read_line()
            if line == b"END":
                return out
            if line.startswith(b"STAT "):
                _, k, v = line.decode().split(" ", 2)
                out[k] = v


def _ready_check(port: int, timeout: int = 30) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            c = McClient(port, timeout=2)
            try:
                if c.command("version").startswith(b"VERSION"):
                    return True
            finally:
                c.close()
        except Exception:
            pass
        time.sleep(0.5)
    return False


def run_memcached(docker_client, image, command=None, **kwargs):
    """Start a memcached container on a random host port; return (container, host_port)."""
    name = f"sc-memcached-test-{time.time_ns()}"
    container = docker_client.containers.run(
        image,
        command=command,
        detach=True,
        name=name,
        ports={f"{MEMCACHED_PORT}/tcp": None},
        **kwargs,
    )
    with removed_on_error(container):
        container.reload()
        binding = container.attrs["NetworkSettings"]["Ports"][f"{MEMCACHED_PORT}/tcp"]
        host_port = int(binding[0]["HostPort"])
    return container, host_port


@pytest.fixture(scope="module")
def memcached_container(docker_client, memcached_image):
    """Module-scoped memcached container with a connected client factory."""
    container, port = run_memcached(docker_client, memcached_image)
    try:
        assert _ready_check(port), "memcached did not become ready within 30s"
        yield container, port
    finally:
        cleanup_container(container)


@pytest.fixture()
def mc(memcached_container):
    """Fresh protocol client per test."""
    _, port = memcached_container
    client = McClient(port)
    yield client
    client.close()
