"""
Test fixtures for Alertmanager image tests (hardened AND vanilla — vanilla is
ground truth).

Dependency-free helpers: shared lib test_helpers + raw http.client wrappers for
the JSON api/v2 (POST/DELETE with bodies, which urllib makes awkward).
"""

import contextlib
import http.client
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import pytest
from test_helpers import (
    is_vanilla,
    removed_on_error,
    wait_for_http,
)

import docker

# Names the test module imports from this conftest.
__all__ = [
    "CLUSTER_PORT",
    "MINIMAL_CONFIG",
    "WEB_PORT",
    "alertmanager",
    "api_get_json",
    "api_request",
    "is_vanilla",
    "wait_ready",
]

DEFAULT_IMAGE = "localhost/safecontainers/alertmanager:0.33.0-hardened"
WEB_PORT = 9093
CLUSTER_PORT = 9094

# Minimal valid Alertmanager config (route + one matching receiver).
MINIMAL_CONFIG = """\
route:
  receiver: sc-minimal-receiver
receivers:
  - name: sc-minimal-receiver
"""


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE,
                     help="Container image tag to test")


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def am_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


def api_request(port: int, method: str, path: str, body=None,
                timeout: float = 5.0) -> tuple[int, str, dict]:
    """HTTP request with optional JSON body.

    Returns (status, body text, lowercase-keyed headers); status -1 on error.
    """
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        payload = None
        headers = {}
        if body is not None:
            payload = json.dumps(body)
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        text = resp.read().decode("utf-8", errors="replace")
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, text, hdrs
    except Exception as e:
        return -1, str(e), {}
    finally:
        conn.close()


def api_get_json(port: int, path: str, timeout: float = 5.0):
    """GET returning (status, parsed JSON or None)."""
    status, text, _ = api_request(port, "GET", path, timeout=timeout)
    try:
        return status, json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return status, None


def cleanup_am(container) -> None:
    """Stop + remove a container AND its anonymous volume.

    Both images declare `VOLUME /alertmanager` (mirroring the official image),
    so plain remove(force=True) would leak one anonymous volume per test.
    """
    if container is None:
        return
    with contextlib.suppress(Exception):
        container.stop(timeout=10)
    with contextlib.suppress(Exception):
        container.remove(force=True, v=True)


def start_am(docker_client, image, config_text=None, command=None,
             extra_ports=(), name=None, volumes=None):
    """Start an alertmanager container with random host ports.

    config_text, if given, is written to a temp file (0644) and mounted ro at
    /etc/alertmanager/alertmanager.yml (the default CMD's --config.file path).
    NOTE: both images use ENTRYPOINT ["/bin/alertmanager"], so `command=` is a
    FLAG LIST only — never repeat the binary name.

    Returns (container, {container_port: host_port}, cfg_path).
    """
    name = name or f"sc-alertmanager-test-{time.time_ns()}"
    ports = {f"{WEB_PORT}/tcp": None}
    for p in extra_ports:
        ports[f"{p}/tcp"] = None
    vols = dict(volumes or {})
    cfg_path = None
    if config_text is not None:
        fd, cfg_path = tempfile.mkstemp(suffix=".alertmanager.yml")
        with os.fdopen(fd, "w") as f:
            f.write(config_text)
        os.chmod(cfg_path, 0o644)  # container user must be able to read it
        vols[cfg_path] = {"bind": "/etc/alertmanager/alertmanager.yml",
                          "mode": "ro"}
    container = docker_client.containers.run(
        image,
        command=command,
        detach=True,
        name=name,
        ports=ports,
        volumes=vols,
    )
    with removed_on_error(container, cfg_path):
        container.reload()
        mapped = {}
        for key, binding in (container.attrs["NetworkSettings"]["Ports"] or {}).items():
            if binding:
                mapped[int(key.split("/")[0])] = int(binding[0]["HostPort"])
    return container, mapped, cfg_path


@contextlib.contextmanager
def alertmanager(docker_client, image, **kwargs):
    """Context manager: start alertmanager, yield (container, mapped, cfg_path),
    clean up container + anonymous volume + temp config."""
    container, mapped, cfg_path = start_am(docker_client, image, **kwargs)
    try:
        yield container, mapped, cfg_path
    finally:
        cleanup_am(container)
        if cfg_path:
            with contextlib.suppress(OSError):
                os.unlink(cfg_path)


def wait_ready(port: int, timeout: int = 30) -> bool:
    """Wait until /-/ready returns 200."""
    return wait_for_http(port, "/-/ready", timeout=timeout, accept_codes={200})


@pytest.fixture(scope="module")
def am_container(docker_client, am_image):
    """Module-scoped alertmanager running its shipped default config."""
    container, mapped, _ = start_am(docker_client, am_image)
    try:
        assert wait_ready(mapped[WEB_PORT]), \
            "alertmanager did not become ready within 30s"
        yield container, mapped
    finally:
        cleanup_am(container)
