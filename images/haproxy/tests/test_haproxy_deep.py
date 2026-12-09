"""
Deep functional tests for HAProxy hardened image.

Tests:
  - Stats endpoint availability
  - Prometheus metrics export
  - Health check endpoint
  - Config validation
  - Version info
  - Graceful shutdown (SIGUSR1)
  - Custom config mount
  - HTTP proxying

Usage:
    cd images/haproxy/3.0 && make test
    # or directly:
    pytest test_haproxy_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/haproxy:3.0.7-hardened
"""

import os
import tempfile
import time
import uuid
from pathlib import Path

import pytest

from conftest import (
    haproxy_exec,
    haproxy_ready,
    get_mapped_port,
    cleanup_container,
    default_volumes,
    healthcheck_argv,
    is_vanilla,
    process_uids,
    wait_for_ready,
)

# Import shared helpers
import sys

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))
from test_helpers import http_get


class TestHAProxyStats:
    """Test the stats and monitoring endpoints."""

    def test_stats_page(self, haproxy_container):
        """Stats page returns 200."""
        port = get_mapped_port(haproxy_container, "8404/tcp")
        assert port, "Stats port not mapped"
        status, body, _ = http_get(port, "/stats")
        assert status == 200
        assert "HAProxy" in body or "haproxy" in body

    def test_healthz_endpoint(self, haproxy_container):
        """Health check endpoint returns 200."""
        port = get_mapped_port(haproxy_container, "8404/tcp")
        status, body, _ = http_get(port, "/healthz")
        assert status == 200

    def test_stats_csv(self, haproxy_container):
        """Stats CSV endpoint returns data."""
        port = get_mapped_port(haproxy_container, "8404/tcp")
        status, body, _ = http_get(port, "/stats;csv")
        assert status == 200
        assert "http_front" in body or "pxname" in body


class TestHAProxyVersion:
    """Test version and build info."""

    def test_version_output(self, haproxy_container):
        """haproxy -v returns version string."""
        code, output = haproxy_exec(haproxy_container, "haproxy", "-v")
        assert code == 0
        assert "HAProxy" in output or "HA-Proxy" in output

    def test_version_verbose(self, haproxy_container):
        """haproxy -vv shows build options."""
        code, output = haproxy_exec(haproxy_container, "haproxy", "-vv")
        assert code == 0
        assert "OpenSSL" in output or "SSL" in output

    def test_built_with_pcre2(self, haproxy_container):
        """Verify PCRE2 support is compiled in."""
        code, output = haproxy_exec(haproxy_container, "haproxy", "-vv")
        assert code == 0
        assert "PCRE2" in output

    def test_built_with_lua(self, haproxy_container):
        """Verify Lua support is compiled in."""
        code, output = haproxy_exec(haproxy_container, "haproxy", "-vv")
        assert code == 0
        assert "Lua" in output or "lua" in output


class TestHAProxyConfig:
    """Test configuration handling."""

    def test_config_check(self, haproxy_container):
        """haproxy -c validates the loaded config (exit code 0 = valid)."""
        code, output = haproxy_exec(
            haproxy_container, "haproxy", "-c", "-f", "/usr/local/etc/haproxy/haproxy.cfg"
        )
        assert code == 0

    def test_custom_config_mount(self, docker_client, haproxy_image):
        """A mounted config replaces the image's: its proxies are the ones that run."""
        name = f"sc-haproxy-conf-{uuid.uuid4().hex[:8]}"
        container = None
        conf_path = None

        custom_cfg = """
global
    log stdout format raw local0
    maxconn 2048

defaults
    mode http
    timeout connect 5s
    timeout client  30s
    timeout server  30s

frontend custom_front
    bind *:8080
    default_backend custom_back

backend custom_back
    server local 127.0.0.1:9999 check

frontend stats
    bind *:8404
    mode http
    stats enable
    stats uri /stats
    monitor-uri /healthz
"""
        try:
            with tempfile.NamedTemporaryFile(mode="w", suffix=".cfg", delete=False) as f:
                f.write(custom_cfg)
                conf_path = f.name
            os.chmod(conf_path, 0o644)

            container = docker_client.containers.run(
                haproxy_image,
                detach=True,
                name=name,
                ports={"8080/tcp": None, "8404/tcp": None},
                volumes={conf_path: {"bind": "/usr/local/etc/haproxy/haproxy.cfg", "mode": "ro"}},
                remove=False,
            )
            assert wait_for_ready(container, haproxy_ready, timeout=30)

            stats_port = get_mapped_port(container, "8404/tcp")
            status, csv, _ = http_get(stats_port, "/stats;csv")
            assert status == 200
            proxies = {line.split(",", 1)[0] for line in csv.splitlines()[1:] if line}
            assert {"custom_front", "custom_back"} <= proxies, proxies
            assert "http_front" not in proxies, "the image's own config is still loaded"

            port = get_mapped_port(container, "8080/tcp")
            assert port, "custom frontend port not mapped"
            status, _, _ = http_get(port, "/")
            assert status == 503  # the custom backend points at a closed port
        finally:
            cleanup_container(container)
            if conf_path:
                Path(conf_path).unlink(missing_ok=True)


class TestHAProxyProcess:
    """Test process management and signals."""

    def test_master_worker_mode(self, haproxy_image, haproxy_container):
        """HAProxy runs in master-worker mode (-W flag)."""
        if is_vanilla(haproxy_image):
            pytest.skip(
                "sanctioned exception (TESTING.md): the official image's default "
                "command is `haproxy -f <cfg>` without -W"
            )
        # Check /proc for haproxy worker processes (ps not available in slim image)
        code, output = haproxy_exec(
            haproxy_container, "cat", "/proc/1/cmdline"
        )
        assert code == 0
        assert "haproxy" in output
        # -W flag means master-worker mode
        assert "-W" in output

    def test_runs_as_nonroot(self, docker_client, haproxy_image, haproxy_container):
        """Neither the master nor the worker runs as root."""
        uids = process_uids(docker_client, haproxy_container)
        assert uids, "docker top returned no processes"
        assert "root" not in uids and "0" not in uids, f"a process runs as root: {uids}"
        if not is_vanilla(haproxy_image):
            haproxy_container.reload()
            assert haproxy_container.attrs["Config"]["User"] == "10001:10001"
            assert uids == {"10001"}, f"expected master and worker as uid 10001, got {uids}"

    def test_binds_port_80_without_unprivileged_port_sysctl(self, docker_client, haproxy_image):
        """With ip_unprivileged_port_start=1024 (the Kubernetes default) uid 10001
        can bind :80 only through the file capability on the binary."""
        if is_vanilla(haproxy_image):
            pytest.skip(
                "sanctioned exception (TESTING.md): the official image runs as a "
                "non-root user without a file capability and relies on the sysctl"
            )
        name = f"sc-haproxy-cap-{uuid.uuid4().hex[:8]}"
        container = docker_client.containers.run(
            haproxy_image,
            detach=True,
            name=name,
            ports={"80/tcp": None, "8404/tcp": None},
            sysctls={"net.ipv4.ip_unprivileged_port_start": "1024"},
            remove=False,
        )
        try:
            assert wait_for_ready(container, haproxy_ready, timeout=30), "haproxy did not start"
            port = get_mapped_port(container, "80/tcp")
            status, _, _ = http_get(port, "/")
            assert status == 503  # frontend answers; the default backend is down
        finally:
            cleanup_container(container)

    def test_graceful_shutdown(self, docker_client, haproxy_image):
        """SIGUSR1 triggers graceful shutdown."""
        name = f"sc-haproxy-stop-{uuid.uuid4().hex[:8]}"
        container = docker_client.containers.run(
            haproxy_image,
            detach=True,
            name=name,
            ports={"8404/tcp": None},
            volumes=default_volumes(haproxy_image),
            remove=False,
        )
        try:
            assert wait_for_ready(container, haproxy_ready, timeout=30)
            container.kill(signal="SIGUSR1")
            time.sleep(3)
            container.reload()
            assert container.status in ("exited", "removing")
        finally:
            cleanup_container(container)

    def test_healthcheck_command_succeeds(self, docker_client, haproxy_image, haproxy_container):
        """The image's own HEALTHCHECK command exits 0 in a running container."""
        argv = healthcheck_argv(docker_client, haproxy_image)
        if argv is None:
            pytest.skip("sanctioned exception (TESTING.md): the official image has no HEALTHCHECK")
        code, output = haproxy_container.exec_run(argv)
        assert code == 0, f"healthcheck failed: {output.decode(errors='replace')}"

    def test_pid_one_is_haproxy(self, haproxy_container):
        """PID 1 is the haproxy process."""
        code, output = haproxy_exec(haproxy_container, "cat", "/proc/1/cmdline")
        assert code == 0
        assert "haproxy" in output


class TestHAProxyHTTP:
    """Test HTTP proxying behavior."""

    def test_frontend_answers_503_when_the_backend_is_down(self, haproxy_container):
        """The frontend on port 80 accepts the request; its only backend is down."""
        port = get_mapped_port(haproxy_container, "80/tcp")
        assert port, "HTTP port not mapped"
        status, _, _ = http_get(port, "/")
        assert status == 503

    def test_stats_shows_backends(self, haproxy_container):
        """Stats page shows configured backends."""
        port = get_mapped_port(haproxy_container, "8404/tcp")
        status, body, _ = http_get(port, "/stats")
        assert status == 200
        assert "http_back" in body or "http_front" in body
