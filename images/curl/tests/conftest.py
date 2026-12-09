"""
Test fixtures for curl image tests (NON-DAEMON CLI image).

curl is not a daemon: there is no port, no readiness probe, no healthcheck.
Instead of the daemon fixture used by the other images (ports={...} + wait_for_ready on a
service port), the suite:

  - creates a private docker network (no host ports at all),
  - starts an nginx BACKEND on it (http + https with a self-signed cert
    generated per test session) and a second nginx acting as PROXY target,
  - keeps a "tool" container of the image under test alive via an
    entrypoint override (`sleep infinity`) and drives the shipped curl
    binary with `docker exec` (container-exec based tests).

Works identically on the hardened image (debian bookworm-slim, coreutils
sleep) and the official curlimages/curl (alpine/busybox sleep).
"""

import os
import subprocess
import sys
import time
from pathlib import Path

# Add shared lib to path
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import pytest
from test_helpers import (
    cleanup_container,
    image_version,
)

import docker

# Names the test module imports from this conftest.
__all__ = [
    "cleanup_container",
    "image_version",
]

DEFAULT_IMAGE = "localhost/safecontainers/curl:8.21.0-hardened"

# Backend/origin server for HTTP/TLS/proxy tests. Present locally; pinned at
# onboarding (2026-07-04) to digest
# sha256:516475cc129da42866742567714ddc681e5eed7b9ee0b9e9c015e464b4221a00
NGINX_IMAGE = os.environ.get("SC_TEST_NGINX_IMAGE", "nginx:1.25-alpine")


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--image",
        action="store",
        default=DEFAULT_IMAGE,
        help="Container image tag to test",
    )


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def curl_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


def _openssl(*args: str) -> None:
    subprocess.run(["openssl", *args], check=True, capture_output=True)


def _make_certs(certs_dir: Path, backend_name: str) -> None:
    """Self-signed CA + server cert for the backend's DNS name."""
    ca_key = certs_dir / "ca.key"
    ca_crt = certs_dir / "ca.crt"
    srv_key = certs_dir / "server.key"
    srv_csr = certs_dir / "server.csr"
    srv_crt = certs_dir / "server.crt"
    ext = certs_dir / "san.ext"

    _openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "30",
             "-keyout", str(ca_key), "-out", str(ca_crt),
             "-subj", "/CN=sc-curl-test-ca",
             "-addext", "basicConstraints=critical,CA:TRUE")
    _openssl("req", "-newkey", "rsa:2048", "-nodes",
             "-keyout", str(srv_key), "-out", str(srv_csr),
             "-subj", f"/CN={backend_name}")
    ext.write_text(f"subjectAltName=DNS:{backend_name}\n")
    _openssl("x509", "-req", "-days", "30", "-in", str(srv_csr),
             "-CA", str(ca_crt), "-CAkey", str(ca_key), "-CAcreateserial",
             "-out", str(srv_crt), "-extfile", str(ext))

    # Bind-mounted files must be readable inside the containers.
    for f in certs_dir.iterdir():
        f.chmod(0o644)
    certs_dir.chmod(0o755)


BACKEND_CONF = """\
server {{
    listen 80 default_server;
    listen 443 ssl default_server;
    server_name {backend};

    ssl_certificate     /certs/server.crt;
    ssl_certificate_key /certs/server.key;

    location = /echo   {{ default_type text/plain; return 200 "$http_x_test"; }}
    location = /post   {{ default_type text/plain; return 200 "$request_method"; }}
    location = /redir  {{ return 302 /target; }}
    location = /target {{ default_type text/plain; return 200 "landed"; }}
    location = /nope   {{ return 404; }}
    location /         {{ default_type text/plain; return 200 "BACKEND-ONE"; }}
}}
"""

# The proxy target is a plain nginx: it answers any request — including the
# absolute-URI form a proxying curl sends — with its own marker body.
PROXY_CONF = """\
server {
    listen 80 default_server;
    server_name _;
    location / { default_type text/plain; return 200 "PROXY-TWO"; }
}
"""


class CurlStack:
    """Private network + nginx backend/proxy + exec-driven curl tool container."""

    def __init__(self, backend: str, proxy: str, tool):
        self.backend = backend          # DNS name of the http/https backend
        self.proxy = proxy              # DNS name of the proxy-target nginx
        self.tool = tool                # container of the image under test

    def curl(self, *args: str, env: dict | None = None) -> tuple[int, str]:
        """Run the shipped curl binary inside the image under test."""
        code, out = self.tool.exec_run(["curl", *args], environment=env, demux=False)
        return code, (out or b"").decode("utf-8", errors="replace")

    def sh(self, script: str) -> tuple[int, str]:
        code, out = self.tool.exec_run(["/bin/sh", "-c", script], demux=False)
        return code, (out or b"").decode("utf-8", errors="replace")


@pytest.fixture(scope="module")
def curl_stack(docker_client, curl_image, tmp_path_factory):
    ts = time.time_ns()
    net_name = f"sc-curl-test-net-{ts}"
    backend_name = f"sc-curl-test-backend-{ts}"
    proxy_name = f"sc-curl-test-proxy-{ts}"
    tool_name = f"sc-curl-test-tool-{ts}"

    workdir = tmp_path_factory.mktemp("curl-stack")
    certs_dir = workdir / "certs"
    certs_dir.mkdir()
    _make_certs(certs_dir, backend_name)

    backend_conf = workdir / "backend.conf"
    backend_conf.write_text(BACKEND_CONF.format(backend=backend_name))
    proxy_conf = workdir / "proxy.conf"
    proxy_conf.write_text(PROXY_CONF)
    backend_conf.chmod(0o644)
    proxy_conf.chmod(0o644)
    workdir.chmod(0o755)

    network = docker_client.networks.create(net_name, driver="bridge")
    backend = proxy = tool = None
    try:
        backend = docker_client.containers.run(
            NGINX_IMAGE,
            detach=True,
            name=backend_name,
            network=net_name,
            volumes={
                str(backend_conf): {"bind": "/etc/nginx/conf.d/default.conf", "mode": "ro"},
                str(certs_dir): {"bind": "/certs", "mode": "ro"},
            },
        )
        proxy = docker_client.containers.run(
            NGINX_IMAGE,
            detach=True,
            name=proxy_name,
            network=net_name,
            volumes={str(proxy_conf): {"bind": "/etc/nginx/conf.d/default.conf", "mode": "ro"}},
        )
        # Non-daemon pattern: keep the image under test alive with a sleep
        # entrypoint override, then exec the shipped curl binary per test.
        tool = docker_client.containers.run(
            curl_image,
            detach=True,
            name=tool_name,
            network=net_name,
            entrypoint=["sleep"],
            command=["infinity"],
            volumes={str(certs_dir): {"bind": "/certs", "mode": "ro"}},
        )

        stack = CurlStack(backend_name, proxy_name, tool)

        # Readiness: DNS + backend answering, probed with the binary under test.
        deadline = time.monotonic() + 30
        ready = False
        while time.monotonic() < deadline:
            code, _ = stack.curl("-s", "-m", "2", "-o", "/dev/null",
                                 f"http://{backend_name}/")
            if code == 0:
                ready = True
                break
            time.sleep(0.5)
        assert ready, "nginx backend did not become reachable within 30s"

        yield stack
    finally:
        for c in (tool, proxy, backend):
            cleanup_container(c)
        try:
            network.remove()
        except Exception:
            pass
