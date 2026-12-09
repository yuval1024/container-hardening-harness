"""
Test fixtures for Gitea image tests (hardened AND vanilla — vanilla is ground
truth).

Vanilla is the official ROOT variant (gitea/gitea:<tag>): alpine, s6-svscan as
PID 1 (root) supervising sshd + su-exec'd gitea (user git, uid 1000).
The hardened image runs gitea directly as PID 1, uid 10001. Both honor the
same first-run env config: INSTALL_LOCK=true + GITEA__SECTION__KEY vars
(environment-to-ini) — verified against the official image before these tests
were written.

CLI execs (gitea admin ...) run as the SERVER user per variant: default
container user (10001) on hardened, `git` on vanilla — running the CLI as
root on vanilla would create root-owned sqlite WAL files the git-owned server
can no longer write.

All host ports are random (docker port mapping); git clone/push traffic runs
on a private docker network from a pinned helper image with git. Both images
declare VOLUME /data, so every cleanup removes volumes (v=True).
"""

import contextlib
import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import pytest
from test_helpers import (
    http_get,
    image_version,
    is_vanilla,
    wait_for_http,
)

import docker

# Names the test module imports from this conftest.
__all__ = [
    "ADMIN_PASS",
    "ADMIN_USER",
    "api",
    "cleanup",
    "gitea_cli",
    "http_get",
    "image_version",
    "is_vanilla",
    "run_git_helper",
    "start_gitea",
]

DEFAULT_IMAGE = "localhost/safecontainers/gitea:1.26.4-hardened"
HTTP_PORT = 3000

# Helper image with git for clone/push over http on the private network (pinned)
GIT_IMAGE = "alpine/git:v2.47.2"

ADMIN_USER = "scadmin"
ADMIN_PASS = "sc-gitea-Passw0rd"  # URL-safe: usable verbatim in clone URLs
ADMIN_EMAIL = "scadmin@example.com"

# First-run auto-config via env (same on both variants)
BASE_ENV = {
    "INSTALL_LOCK": "true",
    "GITEA__database__DB_TYPE": "sqlite3",
    "GITEA__server__DISABLE_SSH": "true",
}


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE,
                     help="Container image tag to test")


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def gitea_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


def cli_user(image_tag: str) -> str:
    """exec user for gitea CLI calls: server user per variant."""
    return "git" if is_vanilla(image_tag) else ""


def cleanup(container) -> None:
    """Stop + remove a container AND its anonymous volumes (VOLUME /data)."""
    if container is None:
        return
    with contextlib.suppress(Exception):
        container.stop(timeout=10)
    with contextlib.suppress(Exception):
        container.remove(force=True, v=True)


def api(port: int, path: str, method: str = "GET", body: dict | None = None,
        auth: tuple[str, str] | None = None, timeout: float = 10.0):
    """Gitea REST API call. Returns (status, parsed-json-or-text)."""
    url = f"http://127.0.0.1:{port}/api/v1{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if auth:
        import base64
        cred = base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
        req.add_header("Authorization", f"Basic {cred}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace") if e.fp else ""
        status = e.code
    except Exception as e:
        return -1, str(e)
    try:
        return status, json.loads(raw)
    except (ValueError, TypeError):
        return status, raw


def start_gitea(docker_client, image, name=None, environment=None,
                network=None, volumes=None, http_port=HTTP_PORT,
                wait_ready=True, timeout=90):
    """Start a gitea container with a random host port for http_port.

    Returns (container, host_port). Readiness = /api/healthz answering 200.
    """
    name = name or f"sc-gitea-test-{time.time_ns()}"
    env = dict(BASE_ENV)
    env.update(environment or {})
    container = docker_client.containers.run(
        image,
        detach=True,
        name=name,
        ports={f"{http_port}/tcp": None},
        environment=env,
        network=network,
        volumes=volumes or {},
    )
    # On any failure below, remove the container and its anonymous volume before
    # the error propagates (cleanup(), not removed_on_error: it also drops /data).
    try:
        container.reload()
        binding = container.attrs["NetworkSettings"]["Ports"].get(f"{http_port}/tcp")
        host_port = int(binding[0]["HostPort"]) if binding else None
        if wait_ready:
            ok = wait_for_http(host_port, "/api/healthz", timeout=timeout,
                               accept_codes={200})
            if not ok:
                logs = container.logs().decode(errors="replace")[-2000:]
                raise AssertionError(f"gitea did not become ready:\n{logs}")
    except BaseException:
        cleanup(container)
        raise
    return container, host_port


def gitea_cli(container, image_tag, args: list[str]) -> tuple[int, str]:
    """Run the gitea CLI inside the container as the per-variant server user."""
    kwargs = {}
    user = cli_user(image_tag)
    if user:
        kwargs["user"] = user
    code, out = container.exec_run(["gitea", *args], **kwargs)
    return code, (out or b"").decode("utf-8", errors="replace")


def run_git_helper(docker_client, network_name: str, script: str) -> str:
    """Run a git script in the pinned helper container on the private network.

    Raises docker.errors.ContainerError on non-zero exit. Returns logs.
    """
    out = docker_client.containers.run(
        GIT_IMAGE,
        entrypoint=["sh", "-ec"],
        command=[script],
        network=network_name,
        remove=True,
        detach=False,
        stderr=True,
    )
    return (out or b"").decode("utf-8", errors="replace")


@pytest.fixture(scope="module")
def gitea_net(docker_client):
    net = docker_client.networks.create(f"sc-gitea-testnet-{time.time_ns()}")
    try:
        yield net
    finally:
        with contextlib.suppress(Exception):
            net.remove()


@pytest.fixture(scope="module")
def gitea(docker_client, gitea_image, gitea_net):
    """Module-scoped gitea on a private network + random host port.

    Yields (container, host_port, container_name).
    """
    name = f"sc-gitea-test-{time.time_ns()}"
    container, port = start_gitea(docker_client, gitea_image, name=name,
                                  network=gitea_net.name)
    try:
        yield container, port, name
    finally:
        cleanup(container)


@pytest.fixture(scope="module")
def admin(gitea, gitea_image):
    """Admin user created once via the gitea CLI (the documented mechanism)."""
    container, _port, _name = gitea
    code, out = gitea_cli(container, gitea_image, [
        "admin", "user", "create", "--username", ADMIN_USER,
        "--password", ADMIN_PASS, "--email", ADMIN_EMAIL,
        "--admin", "--must-change-password=false",
    ])
    assert code == 0, f"admin user create failed ({code}): {out}"
    return ADMIN_USER, ADMIN_PASS


@pytest.fixture(scope="module")
def repo(gitea, admin):
    """PRIVATE repo 'screpo' created via the API (auto_init -> has README.md).

    Private on purpose: API-created repos default to public, and a public repo
    is anonymously readable — a bad-credentials clone would then SUCCEED
    (verified against the official image).
    """
    _container, port, _name = gitea
    status, body = api(port, "/user/repos", method="POST",
                       body={"name": "screpo", "auto_init": True,
                             "private": True}, auth=admin)
    assert status == 201, f"repo create failed ({status}): {body}"
    return "screpo"
