"""
Test fixtures for Traefik image tests (hardened AND vanilla — vanilla is ground truth).

Dependency-free helpers: shared lib test_helpers + a raw http.client GET that
allows a custom Host header (host-rule routing) without urllib's redirect
following / header normalization.

Both images accept flags or traefik subcommands as the container command and
forward them to the traefik binary — the vanilla image via the official
/entrypoint.sh, the hardened (distroless) image via a direct binary ENTRYPOINT
(traefik's own CLI; TESTING.md Known deltas #5). So `command=["--api.insecure",
...]` behaves identically on hardened and vanilla.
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
    "API_PORT",
    "BASICAUTH_PASSWORD",
    "BASICAUTH_USER",
    "WEB_PORT",
    "http_get_raw",
    "is_vanilla",
    "traefik",
]

DEFAULT_IMAGE = "localhost/safecontainers/traefik:3.7.6-hardened"
WEB_PORT = 80
API_PORT = 8080
# Backend for routing tests — pinned tag (official traefik test backend image)
WHOAMI_IMAGE = "traefik/whoami:v1.11.0"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE,
                     help="Container image tag to test")


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def traefik_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


def http_get_raw(port: int, path: str = "/", headers: dict | None = None,
                 timeout: float = 5.0) -> tuple[int, bytes, dict]:
    """HTTP GET without urllib's redirect-following / header normalization.

    Returns (status, raw body bytes, lowercase-keyed headers).
    Status -1 means the connection failed (refused / reset / timeout).
    """
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, body, hdrs
    except Exception as e:
        return -1, str(e).encode(), {}
    finally:
        with contextlib.suppress(Exception):
            conn.close()


def write_temp_config(text: str, suffix: str) -> str:
    """Write config text to a 0644 temp file (container uid must read it)."""
    fd, path = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(path, 0o644)
    return path


def start_traefik(docker_client, image, command=None, extra_ports=(),
                  volumes=None, network=None, name=None, environment=None):
    """Start a traefik container with random host ports for 80 + extras.

    command is a list of traefik FLAGS forwarded to the traefik binary
    identically on hardened (direct binary ENTRYPOINT) and vanilla
    (official /entrypoint.sh). Returns (container, {cport: hport}).
    """
    name = name or f"sc-traefik-test-{time.time_ns()}"
    ports = {f"{WEB_PORT}/tcp": None}
    for p in extra_ports:
        ports[f"{p}/tcp"] = None
    container = docker_client.containers.run(
        image,
        command=command,
        detach=True,
        name=name,
        ports=ports,
        volumes=volumes or {},
        environment=environment,
        network=network,
    )
    with removed_on_error(container):
        container.reload()
        mapped = {}
        for key, binding in (container.attrs["NetworkSettings"]["Ports"] or {}).items():
            if binding:
                mapped[int(key.split("/")[0])] = int(binding[0]["HostPort"])
    return container, mapped


@contextlib.contextmanager
def traefik(docker_client, image, config_files=None, **kwargs):
    """Context manager: start traefik, yield (container, mapped_ports), clean up.

    config_files: {container_path: text} — each written to a 0644 temp file and
    mounted ro at container_path.
    """
    tmp_paths = []
    volumes = dict(kwargs.pop("volumes", {}) or {})
    for cpath, text in (config_files or {}).items():
        hpath = write_temp_config(text, suffix=Path(cpath).suffix or ".yml")
        tmp_paths.append(hpath)
        volumes[hpath] = {"bind": cpath, "mode": "ro"}
    container, mapped = start_traefik(docker_client, image, volumes=volumes,
                                      **kwargs)
    try:
        yield container, mapped
    finally:
        cleanup_container(container)
        for p in tmp_paths:
            with contextlib.suppress(OSError):
                os.unlink(p)


def start_whoami(docker_client, network, name):
    """Start a whoami backend on a private network — NO host ports."""
    return docker_client.containers.run(
        WHOAMI_IMAGE,
        detach=True,
        name=name,
        network=network,
    )


# --- basicauth credentials used by the routing stack (user sc / sc-secret) ---
# apr1 hash precomputed with: openssl passwd -apr1 -salt SCSALT01 sc-secret
BASICAUTH_USER = "sc"
BASICAUTH_PASSWORD = "sc-secret"
BASICAUTH_HTPASSWD = "sc:$apr1$SCSALT01$pLqxMk22mdPlQaUr7TukT1"

DYNAMIC_CONFIG = """\
http:
  routers:
    r-host:
      rule: Host(`whoami.sc.test`)
      service: s-lb
    r-strip:
      rule: PathPrefix(`/svc`)
      middlewares: [m-strip]
      service: s-one
    r-headers:
      rule: PathPrefix(`/hdr`)
      middlewares: [m-headers]
      service: s-one
    r-auth:
      rule: PathPrefix(`/auth`)
      middlewares: [m-auth]
      service: s-one
    r-redir:
      rule: PathPrefix(`/old`)
      middlewares: [m-redir]
      service: s-one
  middlewares:
    m-strip:
      stripPrefix:
        prefixes: ["/svc"]
    m-headers:
      headers:
        customResponseHeaders:
          X-SC-Test: "enabled"
    m-auth:
      basicAuth:
        users:
          - "{htpasswd}"
    m-redir:
      redirectRegex:
        regex: "^(https?://[^/]+)/old(.*)"
        replacement: "${{1}}/new${{2}}"
        permanent: true
  services:
    s-one:
      loadBalancer:
        servers:
          - url: "http://{b1}:80"
    s-lb:
      loadBalancer:
        servers:
          - url: "http://{b1}:80"
          - url: "http://{b2}:80"
"""


@pytest.fixture(scope="module")
def routing_stack(docker_client, traefik_image):
    """Private network + 2 whoami backends (no host ports) + traefik routing
    to them via the file provider. Yields (container, mapped_ports)."""
    ts = time.time_ns()
    net = docker_client.networks.create(f"sc-traefik-testnet-{ts}")
    b1_name = f"sc-traefik-test-whoami1-{ts}"
    b2_name = f"sc-traefik-test-whoami2-{ts}"
    b1 = b2 = proxy = None
    cfg_path = None
    try:
        b1 = start_whoami(docker_client, net.name, b1_name)
        b2 = start_whoami(docker_client, net.name, b2_name)
        dyn = DYNAMIC_CONFIG.format(b1=b1_name, b2=b2_name,
                                    htpasswd=BASICAUTH_HTPASSWD)
        cfg_path = write_temp_config(dyn, suffix=".yml")
        proxy, mapped = start_traefik(
            docker_client, traefik_image,
            command=[
                "--entrypoints.web.address=:80",
                "--api.insecure",
                "--ping",
                "--providers.file.filename=/etc/traefik/dynamic.yml",
                "--log.level=INFO",
            ],
            extra_ports=(API_PORT,),
            volumes={cfg_path: {"bind": "/etc/traefik/dynamic.yml",
                                "mode": "ro"}},
            network=net.name,
            name=f"sc-traefik-test-proxy-{ts}",
        )
        assert wait_for_http(mapped[API_PORT], "/ping", timeout=30,
                             accept_codes={200}), "traefik did not become ready"
        yield proxy, mapped
    finally:
        cleanup_container(proxy)
        cleanup_container(b1)
        cleanup_container(b2)
        with contextlib.suppress(Exception):
            net.remove()
        if cfg_path:
            with contextlib.suppress(OSError):
                os.unlink(cfg_path)


@pytest.fixture(scope="module")
def api_container(docker_client, traefik_image):
    """Module-scoped traefik with --api.insecure --ping (default entrypoints)."""
    container, mapped = start_traefik(
        docker_client, traefik_image,
        command=["--api.insecure", "--ping"],
        extra_ports=(API_PORT,),
    )
    try:
        assert wait_for_http(mapped[API_PORT], "/ping", timeout=30,
                             accept_codes={200}), "traefik did not become ready"
        yield container, mapped
    finally:
        cleanup_container(container)
