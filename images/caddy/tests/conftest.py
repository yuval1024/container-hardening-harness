"""
Test fixtures for Caddy image tests (hardened AND vanilla — vanilla is ground truth).

Dependency-free helpers: shared lib test_helpers + a raw http.client GET that
allows custom request headers (gzip, redirects) which urllib normalizes away.
"""

import contextlib
import http.client
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import pytest
from test_helpers import (
    cleanup_container,
    is_vanilla,
    removed_on_error,
    wait_for_http,
)

import docker

# Names the test module imports from this conftest.
__all__ = [
    "ADMIN_PORT",
    "HTTP_PORT",
    "caddy",
    "http_get_raw",
    "is_vanilla",
]

DEFAULT_IMAGE = "localhost/safecontainers/caddy:2.11.4-hardened"
HTTP_PORT = 80
ADMIN_PORT = 2019


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE,
                     help="Container image tag to test")


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def caddy_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


def http_get_raw(port: int, path: str = "/", headers: dict | None = None,
                 timeout: float = 5.0) -> tuple[int, bytes, dict]:
    """HTTP GET without urllib's redirect-following / header normalization.

    Returns (status, raw body bytes, lowercase-keyed headers).
    """
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, body, hdrs
    finally:
        conn.close()


def start_caddy(docker_client, image, caddyfile_text=None, extra_ports=(),
                command=None, environment=None, network=None, volumes=None,
                name=None):
    """Start a caddy container with random host ports.

    caddyfile_text, if given, is written to a temp file (0644) and mounted at
    /etc/caddy/Caddyfile. Returns (container, {container_port: host_port}, cfg_path).
    """
    name = name or f"sc-caddy-test-{time.time_ns()}"
    ports = {f"{HTTP_PORT}/tcp": None}
    for p in extra_ports:
        ports[f"{p}/tcp"] = None
    vols = dict(volumes or {})
    cfg_path = None
    if caddyfile_text is not None:
        fd, cfg_path = tempfile.mkstemp(suffix=".Caddyfile")
        with os.fdopen(fd, "w") as f:
            f.write(caddyfile_text)
        os.chmod(cfg_path, 0o644)  # container user must be able to read it
        vols[cfg_path] = {"bind": "/etc/caddy/Caddyfile", "mode": "ro"}
    container = docker_client.containers.run(
        image,
        command=command,
        detach=True,
        name=name,
        ports=ports,
        volumes=vols,
        environment=environment,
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
def caddy(docker_client, image, **kwargs):
    """Context manager: start caddy, yield (container, mapped_ports), clean up."""
    container, mapped, cfg_path = start_caddy(docker_client, image, **kwargs)
    try:
        yield container, mapped
    finally:
        cleanup_container(container)
        if cfg_path:
            with contextlib.suppress(OSError):
                os.unlink(cfg_path)


@pytest.fixture(scope="module")
def caddy_container(docker_client, caddy_image):
    """Module-scoped caddy running its shipped default config."""
    container, mapped, _ = start_caddy(docker_client, caddy_image)
    try:
        assert wait_for_http(mapped[HTTP_PORT], "/", timeout=30, accept_codes={200}), \
            "caddy did not serve / within 30s"
        yield container, mapped
    finally:
        cleanup_container(container)
