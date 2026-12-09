"""
Test fixtures for node_exporter image tests (hardened and vanilla — vanilla is
ground truth).

The official image (and ours, mirroring it) is ENTRYPOINT ["/bin/node_exporter"]
with no CMD: `command=[...]` in the Docker SDK supplies flags to the binary
(never repeat the binary name).

node_exporter reads /proc and /sys — inside a container that is the
container's own view, which is what these tests exercise. Production
deployments mount host paths (--path.rootfs); tests do not mount host /proc
or /sys (see ../TESTING.md).

All host ports are docker-assigned (random). Containers are named
sc-node-exporter-test-*.
"""

import contextlib
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import pytest
from test_helpers import (
    cleanup_container,
    http_get,
    is_vanilla,
    removed_on_error,
)

import docker

# Names the test module imports from this conftest.
__all__ = [
    "METRICS_PORT",
    "fetch_metrics",
    "is_vanilla",
    "metric_lines",
    "node_exporter",
    "scrape_success_collectors",
    "start_node_exporter",
    "wait_for_metrics",
]

DEFAULT_IMAGE = "localhost/safecontainers/node-exporter:1.11.1-hardened"
METRICS_PORT = 9100


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE,
                     help="Container image tag to test")


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def node_exporter_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


# ---------------------------------------------------------------------------
# Metrics helpers
# ---------------------------------------------------------------------------

def fetch_metrics(port: int, path: str = "/metrics") -> str:
    """GET the metrics text; assert HTTP 200."""
    status, body, _ = http_get(port, path)
    assert status == 200, f"GET {path} -> {status}"
    return body


def metric_lines(body: str, name: str) -> list[str]:
    """Sample lines (no HELP/TYPE) whose metric name is exactly `name`.

    The name ends at `{` (labels) or whitespace (value), so `node_cpu_seconds_total`
    does not match `node_cpu_seconds_total_extra`.
    """
    return [ln for ln in body.splitlines()
            if not ln.startswith("#") and ln.split("{", 1)[0].split(" ", 1)[0] == name]


def scrape_success_collectors(body: str) -> set[str]:
    """Collector names from node_scrape_collector_success{collector="..."}.

    Every reported collector is included, whether its success value is 1 or 0.
    """
    out = set()
    for ln in metric_lines(body, "node_scrape_collector_success"):
        if 'collector="' in ln:
            out.add(ln.split('collector="', 1)[1].split('"', 1)[0])
    return out


def wait_for_metrics(port: int, path: str = "/metrics", timeout: int = 30) -> bool:
    """Poll until /metrics answers 200 with node_exporter_build_info present."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        # http_get returns status -1 on a connection error; it does not raise.
        status, body, _ = http_get(port, path)
        if status == 200 and "node_exporter_build_info" in body:
            return True
        time.sleep(0.5)
    return False


# ---------------------------------------------------------------------------
# Container helpers
# ---------------------------------------------------------------------------

def start_node_exporter(docker_client, image, command=None, ports=(METRICS_PORT,),
                        volumes=None, name=None):
    """Start a node_exporter container with random host ports for each TCP
    port in `ports`. `command` is a list of flags appended to the entrypoint
    (identical semantics on hardened and vanilla).
    Returns (container, {'9100/tcp': hostport, ...}). If a step after the start
    fails, the container is removed before the error propagates."""
    name = name or f"sc-node-exporter-test-{time.time_ns()}"
    port_map = {f"{p}/tcp": None for p in ports}
    container = docker_client.containers.run(
        image,
        command=command,  # flags to ENTRYPOINT ["/bin/node_exporter"]
        detach=True,
        name=name,
        ports=port_map,
        volumes=volumes or {},
    )
    with removed_on_error(container):
        container.reload()
        mapped = {}
        for key, binding in (container.attrs["NetworkSettings"]["Ports"] or {}).items():
            if binding:
                mapped[key] = int(binding[0]["HostPort"])
    return container, mapped


@contextlib.contextmanager
def node_exporter(docker_client, image, **kwargs):
    """Context manager: start node_exporter, yield (container, mapped), clean up."""
    container, mapped = start_node_exporter(docker_client, image, **kwargs)
    try:
        yield container, mapped
    finally:
        cleanup_container(container)


@pytest.fixture(scope="module")
def default_container(docker_client, node_exporter_image):
    """Module-scoped node_exporter with default flags (listens on :9100)."""
    container, mapped = start_node_exporter(docker_client, node_exporter_image)
    try:
        assert wait_for_metrics(mapped[f"{METRICS_PORT}/tcp"]), \
            "node_exporter did not serve /metrics within 30s"
        yield container, mapped
    finally:
        cleanup_container(container)
