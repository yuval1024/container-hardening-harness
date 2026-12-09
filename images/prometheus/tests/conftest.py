"""
Test fixtures for Prometheus image tests (hardened AND vanilla — vanilla is
ground truth).

Both variants are ENTRYPOINT ["/bin/prometheus"] with
CMD ["--config.file=/etc/prometheus/prometheus.yml", "--storage.tsdb.path=/prometheus"]:
`command=[...]` in the Docker SDK supplies FLAGS only (never repeat the binary
name) and replaces the whole CMD — so any override must restate --config.file
and --storage.tsdb.path if it still needs them.

All host ports are random (docker-assigned). Containers: sc-prometheus-test-*.
"""

import contextlib
import json
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import pytest
from test_helpers import (
    http_get,
    is_vanilla,
    removed_on_error,
    wait_for_http,
)

import docker

# Names the test module imports from this conftest.
__all__ = [
    "api_get",
    "is_vanilla",
    "prometheus",
    "query_scalar_values",
    "remove_with_volumes",
    "rewrite_config",
    "start_prometheus",
    "wait_for_query",
    "wait_ready",
    "write_config_dir",
]

DEFAULT_IMAGE = "localhost/safecontainers/prometheus:3.13.0-hardened"
PROM_PORT = 9090

# Default CMD of both images — restate it when adding flags in `command=`.
DEFAULT_CMD = [
    "--config.file=/etc/prometheus/prometheus.yml",
    "--storage.tsdb.path=/prometheus",
]

# Fast self-scrape config: 1s scrape/eval so `up` and recording rules appear
# within a few seconds. external_labels carries a reload marker the reload
# tests rewrite and assert via /api/v1/status/config.
PROM_CONFIG_TMPL = """\
global:
  scrape_interval: 1s
  evaluation_interval: 1s
  external_labels:
    sc_reload_marker: "{marker}"
rule_files:
  - /etc/prometheus/rules.yml
scrape_configs:
  - job_name: prometheus
    static_configs:
      - targets: ["localhost:9090"]
"""

RULES_YML = """\
groups:
  - name: sc_test_rules
    interval: 1s
    rules:
      - record: job:up:sum
        expr: sum by (job) (up)
"""


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE,
                     help="Container image tag to test")


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def prometheus_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


# ---------------------------------------------------------------------------
# Config dir helper (mounted at /etc/prometheus; container user is non-root
# on both variants — files must be world-readable)
# ---------------------------------------------------------------------------

def write_config_dir(tmp_path, marker="v1", rules=RULES_YML, config_text=None):
    """Write prometheus.yml (+ rules.yml) into a world-readable dir to be
    mounted at /etc/prometheus. Returns the dir Path."""
    cfg = tmp_path / "prom-cfg"
    cfg.mkdir(parents=True, exist_ok=True)
    cfg.chmod(0o755)
    text = config_text if config_text is not None \
        else PROM_CONFIG_TMPL.format(marker=marker)
    (cfg / "prometheus.yml").write_text(text)
    (cfg / "prometheus.yml").chmod(0o644)
    if rules is not None:
        (cfg / "rules.yml").write_text(rules)
        (cfg / "rules.yml").chmod(0o644)
    return cfg


def rewrite_config(cfg_dir, marker):
    """Rewrite the mounted prometheus.yml with a new reload marker."""
    p = cfg_dir / "prometheus.yml"
    p.write_text(PROM_CONFIG_TMPL.format(marker=marker))
    p.chmod(0o644)


# ---------------------------------------------------------------------------
# Container helpers
# ---------------------------------------------------------------------------

def start_prometheus(docker_client, image, config_dir=None, extra_flags=(),
                     volume=None, name=None, command=None):
    """Start a prometheus container with a RANDOM host port for 9090.

    config_dir, if given, is mounted read-only at /etc/prometheus (its
    prometheus.yml replaces the shipped example — same path as the default
    CMD). extra_flags are appended to the restated default CMD. volume, if
    given, is a named-volume name mounted rw at /prometheus (TSDB path).
    Returns (container, host_port).
    """
    name = name or f"sc-prometheus-test-{time.time_ns()}"
    volumes = {}
    if config_dir is not None:
        volumes[str(config_dir)] = {"bind": "/etc/prometheus", "mode": "ro"}
    if volume is not None:
        volumes[volume] = {"bind": "/prometheus", "mode": "rw"}
    if command is None and extra_flags:
        command = DEFAULT_CMD + list(extra_flags)
    container = docker_client.containers.run(
        image,
        command=command,  # flags to ENTRYPOINT ["/bin/prometheus"], or None = default CMD
        detach=True,
        name=name,
        ports={f"{PROM_PORT}/tcp": None},
        volumes=volumes,
    )
    with removed_on_error(container):
        container.reload()
        binding = container.attrs["NetworkSettings"]["Ports"].get(f"{PROM_PORT}/tcp")
        host_port = int(binding[0]["HostPort"]) if binding else None
    return container, host_port


def remove_with_volumes(container):
    """Stop + remove a container INCLUDING its anonymous volumes (the image
    declares VOLUME /prometheus, so plain remove leaks one per container)."""
    if container is None:
        return
    try:
        container.stop(timeout=15)
    except Exception:
        pass
    try:
        container.remove(v=True, force=True)
    except Exception:
        pass


@contextlib.contextmanager
def prometheus(docker_client, image, **kwargs):
    """Context manager: start prometheus, yield (container, port), clean up."""
    container, port = start_prometheus(docker_client, image, **kwargs)
    try:
        yield container, port
    finally:
        remove_with_volumes(container)


def wait_ready(port, timeout=60):
    """Wait for /-/ready to return 200."""
    return wait_for_http(port, "/-/ready", timeout=timeout, accept_codes={200})


# ---------------------------------------------------------------------------
# HTTP API helpers
# ---------------------------------------------------------------------------

def api_get(port, path):
    """GET an API path, return parsed JSON (asserts HTTP 200 + status=success)."""
    status, body, _ = http_get(port, path, timeout=10)
    assert status == 200, f"GET {path} -> {status}: {body[:300]}"
    data = json.loads(body)
    assert data.get("status") == "success", f"GET {path} -> {data}"
    return data["data"]


def api_query(port, promql, at_time=None):
    """Instant query; returns the result list from /api/v1/query."""
    q = f"/api/v1/query?query={urllib.parse.quote(promql)}"
    if at_time is not None:
        q += f"&time={at_time}"
    return api_get(port, q)["result"]


def query_scalar_values(port, promql, at_time=None):
    """Instant vector query -> list of float sample values."""
    return [float(r["value"][1]) for r in api_query(port, promql, at_time)]


def wait_for_query(port, promql, predicate, timeout=30, interval=0.5):
    """Poll an instant query until predicate(values) is truthy; return values."""
    deadline = time.monotonic() + timeout
    last = []
    while time.monotonic() < deadline:
        try:
            last = query_scalar_values(port, promql)
            if predicate(last):
                return last
        except Exception:
            pass
        time.sleep(interval)
    return last


# ---------------------------------------------------------------------------
# Module-scoped main container: mounted self-scrape config (1s interval),
# recording rules, lifecycle API enabled, one non-default flag override.
# ---------------------------------------------------------------------------

MAIN_EXTRA_FLAGS = ("--web.enable-lifecycle", "--web.max-connections=256")


@pytest.fixture(scope="module")
def main_prom(docker_client, prometheus_image, tmp_path_factory):
    """(container, port, cfg_dir) — self-scraping prometheus with rules,
    --web.enable-lifecycle and --web.max-connections=256."""
    cfg = write_config_dir(tmp_path_factory.mktemp("main"), marker="v1")
    container, port = start_prometheus(
        docker_client, prometheus_image, config_dir=cfg,
        extra_flags=MAIN_EXTRA_FLAGS)
    try:
        assert wait_ready(port), \
            f"prometheus not ready in 60s; logs:\n{container.logs().decode()[-2000:]}"
        yield container, port, cfg
    finally:
        remove_with_volumes(container)
