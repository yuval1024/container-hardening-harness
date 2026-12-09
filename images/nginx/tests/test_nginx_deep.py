#!/usr/bin/env python3
"""
Deep functional tests for nginx hardened image.

Tests:
  - HTTP GET returns 200
  - Custom nginx.conf serves static file
  - Config reload without downtime (SIGHUP)
  - Graceful shutdown on SIGTERM
  - No process runs as root (hardened; sanctioned exception on vanilla)
  - Port 80 binds without the unprivileged-port sysctl (file capability)

Usage:
    cd images/nginx/1.28 && make test
    # or directly:
    pytest test_nginx_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/nginx:1.28.3-hardened
"""

import os
import tempfile
import time
import uuid
from pathlib import Path
from typing import Generator

import docker
import docker.errors
import pytest
import requests

from conftest import (
    cleanup_container,
    find_free_port,
    healthcheck_argv,
    http_get,
    is_vanilla,
    process_uids,
    wait_for_http,
)

NGINX_PORT = 80


@pytest.fixture(scope="module")
def nginx_container(
    docker_client: docker.DockerClient, nginx_image: str
) -> Generator[tuple, None, None]:
    """Start nginx container, yield (container, host_port)."""
    host_port = find_free_port()
    name = f"safecontainers-nginxdeep-{uuid.uuid4().hex[:8]}"

    container = docker_client.containers.run(
        nginx_image,
        detach=True,
        name=name,
        ports={f"{NGINX_PORT}/tcp": host_port},
        remove=False,
    )

    try:
        ready = wait_for_http(host_port, timeout=30)
        assert ready, "nginx did not become ready within 30s"
        yield container, host_port
    finally:
        cleanup_container(container)


# ── Test 1: HTTP GET returns 200 ──────────────────────────────────

class TestNginxHttpGet:
    """Test: HTTP GET returns 200."""

    def test_root_returns_200(self, nginx_container: tuple) -> None:
        _, host_port = nginx_container
        status, body, headers = http_get(host_port, "/")
        assert status == 200, f"Expected 200, got {status}"

    def test_response_has_server_header(self, nginx_container: tuple) -> None:
        _, host_port = nginx_container
        status, _, headers = http_get(host_port, "/")
        assert status == 200
        assert headers.get("Server", "").startswith("nginx"), headers

    def test_404_for_missing_path(self, nginx_container: tuple) -> None:
        _, host_port = nginx_container
        status, _, _ = http_get(host_port, "/this-path-does-not-exist-safecontainers")
        assert status == 404


# ── Test 2: Custom nginx.conf serves static file ─────────────────

class TestNginxCustomConfig:
    """Test: custom nginx.conf serves static file."""

    def test_custom_config_serves_file(
        self, docker_client: docker.DockerClient, nginx_image: str
    ) -> None:
        host_port = find_free_port()
        name = f"safecontainers-nginxconf-{uuid.uuid4().hex[:8]}"
        container = None

        # Custom nginx config and content
        custom_conf = (
            "worker_processes 1;\n"
            "pid /tmp/nginx.pid;\n"
            "events { worker_connections 64; }\n"
            "http {\n"
            "    access_log /dev/null;\n"
            "    client_body_temp_path /tmp/client_temp;\n"
            "    proxy_temp_path /tmp/proxy_temp;\n"
            "    fastcgi_temp_path /tmp/fastcgi_temp;\n"
            "    uwsgi_temp_path /tmp/uwsgi_temp;\n"
            "    scgi_temp_path /tmp/scgi_temp;\n"
            "    server {\n"
            "        listen 80;\n"
            "        location / {\n"
            "            root /usr/share/nginx/html;\n"
            "            index index.html;\n"
            "        }\n"
            "        location /safecontainers-test {\n"
            "            return 200 'safecontainers-custom-ok';\n"
            "            add_header Content-Type text/plain;\n"
            "        }\n"
            "    }\n"
            "}\n"
        )

        try:
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".conf", delete=False
            ) as f:
                f.write(custom_conf)
                conf_path = f.name
            # NamedTemporaryFile is 0600; the container uid must read it
            os.chmod(conf_path, 0o644)

            container = docker_client.containers.run(
                nginx_image,
                detach=True,
                name=name,
                ports={f"{NGINX_PORT}/tcp": host_port},
                volumes={
                    conf_path: {
                        "bind": "/etc/nginx/nginx.conf",
                        "mode": "ro",
                    }
                },
                remove=False,
            )

            ready = wait_for_http(host_port, timeout=30)
            assert ready, "nginx with custom config did not start"

            # Test custom endpoint
            status, body, _ = http_get(host_port, "/safecontainers-test")
            assert status == 200, f"Expected 200, got {status}"
            assert "safecontainers-custom-ok" in body

        finally:
            cleanup_container(container)
            try:
                Path(conf_path).unlink(missing_ok=True)
            except Exception:
                pass


# ── Test 3: Config reload without downtime (SIGHUP) ──────────────

class TestNginxReload:
    """Test: config reload without downtime (SIGHUP)."""

    def test_sighup_reload(self, nginx_container: tuple) -> None:
        container, host_port = nginx_container

        # Verify serving before reload
        status_before, _, _ = http_get(host_port, "/")
        assert status_before == 200, "Not serving before SIGHUP"

        # Send SIGHUP to reload config
        container.kill(signal="SIGHUP")
        time.sleep(2)

        # Verify still serving after reload
        status_after, _, _ = http_get(host_port, "/")
        assert status_after == 200, f"Not serving after SIGHUP: {status_after}"


# ── Test 4: Graceful shutdown on SIGTERM ──────────────────────────

class TestNginxShutdown:
    """Test: graceful shutdown on SIGTERM."""

    def test_sigterm_graceful_shutdown(
        self, docker_client: docker.DockerClient, nginx_image: str
    ) -> None:
        """nginx should exit cleanly within 10s of SIGTERM."""
        host_port = find_free_port()
        name = f"safecontainers-nginxterm-{uuid.uuid4().hex[:8]}"

        container = docker_client.containers.run(
            nginx_image,
            detach=True,
            name=name,
            ports={f"{NGINX_PORT}/tcp": host_port},
            remove=False,
        )

        try:
            ready = wait_for_http(host_port, timeout=30)
            assert ready, "nginx did not start for shutdown test"

            # Send SIGTERM
            container.kill(signal="SIGTERM")

            try:
                result = container.wait(timeout=10)
            except (requests.exceptions.ConnectionError, requests.exceptions.ReadTimeout) as e:
                pytest.fail(f"nginx did not exit within 10s of SIGTERM: {e}")
            assert result["StatusCode"] == 0, f"non-zero exit code: {result['StatusCode']}"
        finally:
            cleanup_container(container)



# ── Test 5: process user and privileged port ─────────────────────

class TestNginxProcessUser:
    """Test: nothing runs as root, and port 80 binds without the runtime's help."""

    def test_no_process_runs_as_root(
        self, docker_client: docker.DockerClient, nginx_image: str, nginx_container: tuple
    ) -> None:
        if is_vanilla(nginx_image):
            pytest.skip(
                "sanctioned exception (TESTING.md): the official image starts the "
                "nginx master as root and only the workers drop to the nginx user"
            )
        container, _ = nginx_container
        container.reload()
        assert container.attrs["Config"]["User"] == "10001:10001"
        uids = process_uids(docker_client, container)
        assert uids == {"10001"}, f"expected master and workers as uid 10001, got {uids}"

    def test_healthcheck_command_succeeds(
        self, docker_client: docker.DockerClient, nginx_image: str, nginx_container: tuple
    ) -> None:
        """The image's own HEALTHCHECK command exits 0 in a running container."""
        argv = healthcheck_argv(docker_client, nginx_image)
        assert argv, "image defines no HEALTHCHECK"
        container, _ = nginx_container
        code, output = container.exec_run(argv)
        assert code == 0, f"healthcheck failed: {output.decode(errors='replace')}"

    def test_binds_port_80_without_unprivileged_port_sysctl(
        self, docker_client: docker.DockerClient, nginx_image: str
    ) -> None:
        """With ip_unprivileged_port_start=1024 (the Kubernetes default) only the
        file capability on the binary (hardened) or root (vanilla) can bind :80."""
        host_port = find_free_port()
        name = f"safecontainers-nginxcap-{uuid.uuid4().hex[:8]}"
        container = docker_client.containers.run(
            nginx_image,
            detach=True,
            name=name,
            ports={f"{NGINX_PORT}/tcp": host_port},
            sysctls={"net.ipv4.ip_unprivileged_port_start": "1024"},
            remove=False,
        )
        try:
            assert wait_for_http(host_port, timeout=30), "nginx did not bind port 80"
            status, _, _ = http_get(host_port, "/")
            assert status == 200
        finally:
            cleanup_container(container)

