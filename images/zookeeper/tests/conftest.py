"""
Test fixtures for Apache ZooKeeper image tests (hardened AND vanilla —
vanilla is ground truth).

Client model: no external ZooKeeper client library. The suite talks to the
server three ways, all dependency-free:
  - four-letter-words over a raw TCP socket from the host (whitelisted via
    ZOO_4LW_COMMANDS_WHITELIST env, honored by both entrypoints);
  - the AdminServer HTTP API (:8080/commands/<cmd>) from the host;
  - the shipped zkCli.sh via exec_run inside the container (tests the shipped
    client tooling as a bonus).
"""

import json
import socket
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import pytest
from test_helpers import removed_on_error

import docker

DEFAULT_IMAGE = "localhost/safecontainers/zookeeper:3.9.5-hardened"
CLIENT_PORT = 2181
ADMIN_PORT = 8080


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE,
                     help="Container image tag to test")


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def zookeeper_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


def cleanup_zk(container, volumes=()) -> None:
    """Stop + remove a container INCLUDING its anonymous volumes (the image
    mirrors the official VOLUME /data /datalog /logs — remove(v=True) or every
    test leaks three dangling volumes)."""
    if container:
        try:
            container.stop(timeout=15)
        except Exception:
            pass
        try:
            container.remove(force=True, v=True)
        except Exception:
            pass
    for vol in volumes:
        try:
            vol.remove(force=True)
        except Exception:
            pass


def run_zookeeper(docker_client, image, environment=None, command=None,
                  volumes=None):
    """Start a zookeeper container with 2181+8080 mapped to random host ports;
    return (container, client_port, admin_port)."""
    name = f"sc-zookeeper-test-{time.time_ns()}"
    container = docker_client.containers.run(
        image,
        command=command,
        detach=True,
        name=name,
        environment=environment or {},
        ports={f"{CLIENT_PORT}/tcp": None, f"{ADMIN_PORT}/tcp": None},
        volumes=volumes or {},
    )
    with removed_on_error(container):
        container.reload()
        ports = container.attrs["NetworkSettings"]["Ports"]
        client_port = int(ports[f"{CLIENT_PORT}/tcp"][0]["HostPort"])
        admin_port = int(ports[f"{ADMIN_PORT}/tcp"][0]["HostPort"])
    return container, client_port, admin_port


def four_letter(port: int, cmd: str, timeout: float = 5.0) -> str:
    """Send a four-letter-word command over TCP; return the text response.
    Non-whitelisted commands return an error line; connection failures raise."""
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as s:
        s.sendall(cmd.encode("ascii"))
        s.shutdown(socket.SHUT_WR)
        chunks = []
        while True:
            data = s.recv(4096)
            if not data:
                break
            chunks.append(data)
    return b"".join(chunks).decode("utf-8", errors="replace")


def admin_get(port: int, command: str, timeout: float = 5.0) -> dict:
    """GET the AdminServer /commands/<command> endpoint; return parsed JSON."""
    url = f"http://127.0.0.1:{port}/commands/{command}"
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def wait_zk_ready(client_port: int, timeout: int = 60) -> bool:
    """Wait until `ruok` over the client port answers `imok` (requires the
    container to run with ZOO_4LW_COMMANDS_WHITELIST=* or a whitelisting cfg)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if four_letter(client_port, "ruok") == "imok":
                return True
        except Exception:
            pass
        time.sleep(1.0)
    return False


def wait_zk_ready_admin(admin_port: int, timeout: int = 60) -> bool:
    """Readiness via the AdminServer (enabled by default on both variants) —
    used when the container runs WITHOUT a 4lw whitelist."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            data = admin_get(admin_port, "ruok")
            if data.get("error") is None:
                return True
        except Exception:
            pass
        time.sleep(1.0)
    return False


def zkcli(container, *args):
    """Run the shipped zkCli.sh against localhost inside the container.
    Returns (exit_code, output_text). zkCli exits 1 on errors such as
    'get' of a nonexistent node (verified against the official image)."""
    exit_code, output = container.exec_run(
        ["zkCli.sh", "-server", "localhost:2181", *args]
    )
    return exit_code, (output.decode("utf-8", errors="replace") if output else "")


@pytest.fixture(scope="module")
def zookeeper_container(docker_client, zookeeper_image):
    """Module-scoped standalone server with all 4lw commands whitelisted."""
    container, client_port, admin_port = run_zookeeper(
        docker_client, zookeeper_image,
        environment={"ZOO_4LW_COMMANDS_WHITELIST": "*"},
    )
    try:
        assert wait_zk_ready(client_port), \
            "zookeeper did not answer ruok=imok within 60s"
        yield container, client_port, admin_port
    finally:
        cleanup_zk(container)
