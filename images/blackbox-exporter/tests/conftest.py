"""
Test fixtures for blackbox_exporter image tests (hardened AND vanilla —
vanilla is ground truth).

Both variants are ENTRYPOINT ["/bin/blackbox_exporter"] with
CMD ["--config.file=/etc/blackbox_exporter/config.yml"]: `command=[...]` in
the Docker SDK supplies FLAGS only (never repeat the binary name).

Probe targets are an nginx backend on a PRIVATE docker network (zero host
ports for the backend); the exporter's :9115 is mapped to a RANDOM host port.
The backend is addressed by its network IP (deterministic; no reliance on
docker's embedded DNS).
"""

import contextlib
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import pytest
from test_helpers import (
    cleanup_container,
    http_get,
    is_vanilla,
    removed_on_error,
    wait_for_http,
)

import docker

# Names the test module imports from this conftest.
__all__ = [
    "TEST_CONFIG",
    "blackbox",
    "http_post",
    "is_vanilla",
    "metric_value",
    "probe",
    "start_blackbox",
    "write_config_dir",
]

DEFAULT_IMAGE = "localhost/safecontainers/blackbox-exporter:0.28.0-hardened"
BB_PORT = 9115

# Backend/probe-target server. Present locally; pinned at onboarding
# (2026-07-04, same pin as images/curl) to digest
# sha256:516475cc129da42866742567714ddc681e5eed7b9ee0b9e9c015e464b4221a00
NGINX_IMAGE = os.environ.get("SC_TEST_NGINX_IMAGE", "nginx:1.25-alpine")

# Test module config: http_2xx + tcp_connect (+ icmp, present but only used by
# the sanctioned-skip test). Short timeouts so failure probes return fast.
TEST_CONFIG = """\
modules:
  http_2xx:
    prober: http
    timeout: 5s
    http:
      preferred_ip_protocol: "ip4"
  tcp_connect:
    prober: tcp
    timeout: 5s
    tcp:
      preferred_ip_protocol: "ip4"
  icmp:
    prober: icmp
    timeout: 5s
    icmp:
      preferred_ip_protocol: "ip4"
"""


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE,
                     help="Container image tag to test")


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def blackbox_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


# ---------------------------------------------------------------------------
# HTTP helpers beyond test_helpers (POST + probe endpoint + metric parsing)
# ---------------------------------------------------------------------------

def http_post(port: int, path: str, host: str = "localhost",
              timeout: int = 10) -> tuple[int, str]:
    """POST with an empty body; returns (status, body). -1 on socket error."""
    url = f"http://{host}:{port}{path}"
    req = urllib.request.Request(url, data=b"", method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace") if e.fp else ""
        return e.code, body
    except Exception as e:
        return -1, str(e)


def probe(port: int, target: str, module: str,
          timeout: int = 20) -> tuple[int, str]:
    """GET /probe?target=...&module=...; returns (status, body)."""
    qs = urllib.parse.urlencode({"target": target, "module": module})
    return http_get(port, f"/probe?{qs}", timeout=timeout)[:2]


def metric_value(body: str, name: str):
    """Value of the first sample line for a metric (label-insensitive)."""
    for line in body.splitlines():
        if (line.startswith(name) and len(line) > len(name)
                and line[len(name)] in " {"):
            return float(line.rsplit(" ", 1)[1])
    return None


def wait_for_probe_success(port: int, target: str, module: str,
                           timeout: int = 30) -> bool:
    """Poll /probe until probe_success 1 (covers backend startup races)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status, body = probe(port, target, module)
        if status == 200 and metric_value(body, "probe_success") == 1:
            return True
        time.sleep(0.5)
    return False


# ---------------------------------------------------------------------------
# Container helpers
# ---------------------------------------------------------------------------

def write_config_dir(tmp_path, config_text: str):
    """Write blackbox.yml into a world-readable dir to be mounted at /config
    (container user is non-root on the hardened variant)."""
    cfg = tmp_path / "blackbox-cfg"
    cfg.mkdir(parents=True, exist_ok=True)
    cfg.chmod(0o755)
    f = cfg / "blackbox.yml"
    f.write_text(config_text)
    f.chmod(0o644)
    return cfg


def start_blackbox(docker_client, image, config_dir=None, command=None,
                   network=None, name=None, config_mode="ro"):
    """Start a blackbox_exporter container with a RANDOM host port for 9115.
    config_dir, if given, is mounted at /config and
    --config.file=/config/blackbox.yml is passed (unless a custom command
    already is). Returns (container, host_port)."""
    name = name or f"sc-blackbox-test-{time.time_ns()}"
    volumes = {}
    if config_dir is not None:
        volumes[str(config_dir)] = {"bind": "/config", "mode": config_mode}
        if command is None:
            command = ["--config.file=/config/blackbox.yml"]
    container = docker_client.containers.run(
        image,
        command=command,  # flags to ENTRYPOINT ["/bin/blackbox_exporter"]
        detach=True,
        name=name,
        ports={f"{BB_PORT}/tcp": None},
        volumes=volumes,
        network=network,
    )
    with removed_on_error(container):
        container.reload()
        binding = (container.attrs["NetworkSettings"]["Ports"] or {}).get(
            f"{BB_PORT}/tcp")
        host_port = int(binding[0]["HostPort"]) if binding else None
    return container, host_port


@contextlib.contextmanager
def blackbox(docker_client, image, **kwargs):
    """Context manager: start blackbox_exporter, yield (container, port)."""
    container, port = start_blackbox(docker_client, image, **kwargs)
    try:
        yield container, port
    finally:
        cleanup_container(container)


@pytest.fixture(scope="module")
def probe_stack(docker_client, blackbox_image, tmp_path_factory):
    """Module-scoped: private network + nginx backend (no host ports) +
    blackbox_exporter with the TEST_CONFIG modules mounted read-only.
    Yields (container, exporter_host_port, backend_ip)."""
    ts = time.time_ns()
    net = docker_client.networks.create(f"sc-blackbox-testnet-{ts}")
    backend = container = None
    try:
        backend = docker_client.containers.run(
            NGINX_IMAGE, detach=True, network=net.name,
            name=f"sc-blackbox-test-backend-{ts}")
        backend.reload()
        backend_ip = backend.attrs[
            "NetworkSettings"]["Networks"][net.name]["IPAddress"]

        cfg = write_config_dir(tmp_path_factory.mktemp("probe"), TEST_CONFIG)
        container, port = start_blackbox(
            docker_client, blackbox_image, config_dir=cfg, network=net.name)

        assert wait_for_http(port, "/-/healthy", timeout=30, accept_codes={200}), \
            "blackbox_exporter did not become healthy within 30s"
        assert wait_for_probe_success(port, f"http://{backend_ip}:80/",
                                      "http_2xx", timeout=30), \
            "backend nginx never became probeable within 30s"
        yield container, port, backend_ip
    finally:
        cleanup_container(container)
        cleanup_container(backend)
        net.remove()
