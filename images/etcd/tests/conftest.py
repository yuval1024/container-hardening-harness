"""
Test fixtures for etcd image tests (hardened and vanilla — vanilla is ground truth).

The official image is gcr.io/distroless/static: no shell, no coreutils — only
etcd/etcdctl/etcdutl exist. Every exec-based helper therefore invokes those
binaries directly (exec form); everything else goes over the mapped client port
(HTTP /health, /version, and the /v3 gRPC gateway).

etcd is v3-API only in every version under test (>= 3.5): the v2 HTTP API is
gone and etcdctl defaults to API v3, so no ETCDCTL_API env is needed.
"""

import http.client
import json
import sys
import time
import urllib.request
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
    "etcdctl",
    "etcdctl_json",
    "http_json",
    "http_post_json",
    "is_vanilla",
    "run_etcd",
    "wait_healthy",
]

DEFAULT_IMAGE = "localhost/safecontainers/etcd:3.6.13-hardened"
CLIENT_PORT = 2379

# Standard single-node command under test. The default CMD (bare etcd) listens
# on localhost only, so any real deployment — and any port-mapped test — must
# pass listen/advertise client URLs; this mirrors upstream's documented
# single-node invocation. Full binary path works identically on hardened and
# vanilla (both are CMD-only images with the binaries in /usr/local/bin).
SINGLE_NODE_CMD = [
    "/usr/local/bin/etcd",
    "--name", "s1",
    "--data-dir", "/var/lib/etcd",
    "--listen-client-urls", "http://0.0.0.0:2379",
    "--advertise-client-urls", "http://127.0.0.1:2379",
]


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE,
                     help="Container image tag to test")


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def etcd_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


def http_json(port: int, path: str, timeout: float = 5.0) -> tuple[int, dict]:
    """GET a JSON endpoint on 127.0.0.1:<port>."""
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
        body = r.read()
        return r.status, (json.loads(body) if body.strip() else {})


def http_post_json(port: int, path: str, payload: dict,
                   timeout: float = 5.0) -> tuple[int, dict]:
    """POST JSON to the etcd gRPC gateway (/v3/...) on 127.0.0.1:<port>."""
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        return r.status, (json.loads(body) if body.strip() else {})


def etcdctl(container, *args: str) -> tuple[int, str]:
    """Run etcdctl inside the container (works on distroless: direct exec)."""
    exit_code, output = container.exec_run(["etcdctl", *args])
    text = output.decode("utf-8", errors="replace") if output else ""
    return exit_code, text


def etcdctl_json(container, *args: str) -> tuple[int, dict]:
    """Run etcdctl -w json and parse the output."""
    exit_code, text = etcdctl(container, *args, "-w", "json")
    return exit_code, (json.loads(text) if exit_code == 0 else {})


def run_etcd(docker_client, image, command=SINGLE_NODE_CMD, volumes=None, name=None):
    """Start an etcd container with the client port on a random host port.

    Returns (container, host_port). If a step after the start fails, the container
    is removed before the error propagates.
    """
    name = name or f"sc-etcd-test-{time.time_ns()}"
    container = docker_client.containers.run(
        image,
        command=command,
        detach=True,
        name=name,
        ports={f"{CLIENT_PORT}/tcp": None},
        volumes=volumes or {},
    )
    with removed_on_error(container):
        container.reload()
        ports = container.attrs["NetworkSettings"]["Ports"] or {}
        binding = ports.get(f"{CLIENT_PORT}/tcp")
        assert binding, (
            f"no host port bound for {CLIENT_PORT}/tcp "
            f"(container status: {container.status})"
        )
        client_port = int(binding[0]["HostPort"])
    return container, client_port


def wait_healthy(client_port: int, timeout: int = 30) -> bool:
    """Wait until GET /health reports {"health":"true"}.

    Connection errors and malformed replies are retried; on timeout the last one is
    printed (pytest shows it with the failing test).
    """
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            status, body = http_json(client_port, "/health", timeout=2)
            if status == 200 and body.get("health") == "true":
                return True
            last = f"HTTP {status}: {body}"
        except (OSError, ValueError, http.client.HTTPException) as e:
            last = repr(e)
        time.sleep(0.5)
    print(f"etcd /health on port {client_port} not healthy; last result: {last}",
          file=sys.stderr)
    return False


@pytest.fixture(scope="module")
def etcd_container(docker_client, etcd_image):
    """Module-scoped single-node etcd with the standard flags."""
    container, client_port = run_etcd(docker_client, etcd_image)
    try:
        assert wait_healthy(client_port), "etcd did not become healthy within 30s"
        yield container, client_port
    finally:
        cleanup_container(container)
