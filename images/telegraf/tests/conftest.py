"""
Test fixtures for Telegraf image tests (hardened AND vanilla — vanilla is
ground truth).

ENTRYPOINT differs by variant (TESTING.md Known deltas #5): vanilla is the
official ENTRYPOINT ["/entrypoint.sh"] + CMD ["telegraf"] (bash wrapper that
prepends `telegraf` when the first arg starts with '-'); the hardened distroless
image is ENTRYPOINT ["/usr/bin/telegraf"] directly (no shell, no CMD). For FLAG
`command=` values (--test, --config ...) both behave identically (`telegraf
--flag`); a bare `command=None` runs the agent on both. Only explicit
subcommands diverge — vanilla needs the `telegraf` token (["telegraf","version"]),
hardened must omit it (["version"]) — those tests branch on is_vanilla().

Telegraf's default config has no listening port; tests that need to observe
metrics use [[outputs.prometheus_client]] on :9273 and scrape /metrics via a
random host port (no shared volumes needed).
"""

import contextlib
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import pytest
from test_helpers import (
    http_get,
    is_vanilla,
    removed_on_error,
)

import docker

# Names the test module imports from this conftest.
__all__ = [
    "PROM_CONFIG",
    "PROM_PORT",
    "cleanup",
    "is_vanilla",
    "scrape",
    "start_telegraf",
    "telegraf",
    "wait_for_exit",
    "wait_for_log",
    "wait_for_metric",
    "write_conf",
]

DEFAULT_IMAGE = "localhost/safecontainers/telegraf:1.39.1-hardened"
PROM_PORT = 9273

# Base config used by most tests: 1s cadence, cpu+mem inputs, prometheus
# exposition on :9273 (scraped through a random host port).
PROM_CONFIG = """\
[agent]
  interval = "1s"
  flush_interval = "1s"

[[inputs.cpu]]
[[inputs.mem]]

[[outputs.prometheus_client]]
  listen = ":9273"
"""


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE,
                     help="Container image tag to test")


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def telegraf_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


def write_conf(text: str, suffix: str = ".telegraf.conf") -> str:
    """Write config text to a 0644 temp file (container user must read it)."""
    fd, path = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(path, 0o644)
    return path


def cleanup(container) -> None:
    if container is None:
        return
    with contextlib.suppress(Exception):
        container.stop(timeout=10)
    with contextlib.suppress(Exception):
        container.remove(force=True, v=True)


def start_telegraf(docker_client, image, config_text=None, command=None,
                   map_ports=(PROM_PORT,), name=None, volumes=None,
                   network=None):
    """Start a telegraf container with random host ports.

    config_text, if given, is written to a temp file (0644) and mounted ro at
    /etc/telegraf/telegraf.conf (the default config path).

    Returns (container, {container_port: host_port}, cfg_path).
    """
    name = name or f"sc-telegraf-test-{time.time_ns()}"
    ports = {f"{p}/tcp": None for p in map_ports}
    vols = dict(volumes or {})
    cfg_path = None
    if config_text is not None:
        cfg_path = write_conf(config_text)
        vols[cfg_path] = {"bind": "/etc/telegraf/telegraf.conf", "mode": "ro"}
    container = docker_client.containers.run(
        image,
        command=command,
        detach=True,
        name=name,
        ports=ports or None,
        volumes=vols,
        network=network,
    )
    with removed_on_error(container, cfg_path):
        container.reload()
        mapped = {}
        for key, binding in (container.attrs["NetworkSettings"]["Ports"] or {}).items():
            if binding:
                mapped[int(key.split("/")[0])] = int(binding[0]["HostPort"])
    return container, mapped, cfg_path


@contextlib.contextmanager
def telegraf(docker_client, image, **kwargs):
    """Start telegraf, yield (container, mapped, cfg_path), clean up."""
    container, mapped, cfg_path = start_telegraf(docker_client, image, **kwargs)
    try:
        yield container, mapped, cfg_path
    finally:
        cleanup(container)
        if cfg_path:
            with contextlib.suppress(OSError):
                os.unlink(cfg_path)


def scrape(port: int, timeout: float = 5.0) -> str:
    """GET /metrics; returns body text ('' on connection error)."""
    status, body, _ = http_get(port, "/metrics", timeout=timeout)
    return body if status == 200 else ""


def wait_for_metric(port: int, needle: str, timeout: int = 30) -> str:
    """Wait until /metrics contains needle; returns the body ('' on timeout).

    The cpu plugin needs two gather cycles before it reports usage, so
    readiness on cpu_usage_* implies the agent has completed >= 2 intervals.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = scrape(port)
        if needle in body:
            return body
        time.sleep(0.5)
    return ""


def wait_for_log(container, needle: str, timeout: int = 20) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        logs = container.logs().decode("utf-8", errors="replace")
        if needle in logs:
            return True
        time.sleep(0.5)
    return False


def wait_for_exit(container, timeout: int = 30) -> int:
    """Wait until the container stops running; returns its exit code."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        container.reload()
        if container.status != "running":
            return container.attrs["State"]["ExitCode"]
        time.sleep(0.5)
    raise TimeoutError("container still running")


@pytest.fixture(scope="module")
def prom_container(docker_client, telegraf_image):
    """Module-scoped telegraf running PROM_CONFIG, ready (cpu metrics up)."""
    container, mapped, cfg_path = start_telegraf(
        docker_client, telegraf_image, config_text=PROM_CONFIG)
    try:
        body = wait_for_metric(mapped[PROM_PORT], "cpu_usage_idle")
        assert body, "telegraf did not expose cpu metrics within 30s"
        yield container, mapped
    finally:
        cleanup(container)
        if cfg_path:
            with contextlib.suppress(OSError):
                os.unlink(cfg_path)
