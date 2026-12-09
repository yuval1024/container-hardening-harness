"""
Shared test helpers for SafeContainers image tests.

Import these in each image's conftest.py to avoid code duplication.

Usage in images/<name>/tests/conftest.py:
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))
    from test_helpers import cleanup_container, is_vanilla
"""

import contextlib
import os
import re
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator

import docker
import docker.models.containers
import docker.models.volumes


# ---------------------------------------------------------------------------
# Port helpers
# ---------------------------------------------------------------------------

def find_free_port() -> int:
    """Find a free TCP port on localhost."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def http_get(
    port: int,
    path: str = "/",
    host: str = "localhost",
    timeout: int = 5,
) -> tuple[int, str, dict]:
    """Send HTTP GET and return (status_code, body, headers)."""
    url = f"http://{host}:{port}{path}"
    try:
        req = urllib.request.Request(url, headers={"Host": host})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            headers = dict(resp.headers)
            return resp.status, body, headers
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace") if e.fp else ""
        return e.code, body, dict(e.headers) if e.headers else {}
    except Exception as e:
        return -1, str(e), {}


def wait_for_http(
    port: int,
    path: str = "/",
    timeout: int = 30,
    interval: float = 1.0,
    accept_codes: set[int | None] = None,
) -> bool:
    """Wait until HTTP endpoint returns an acceptable status code."""
    if accept_codes is None:
        accept_codes = {200, 301, 302, 401, 403, 404, 405}
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status, _, _ = http_get(port, path, timeout=3)
        if status in accept_codes:
            return True
        time.sleep(interval)
    return False


def wait_for_tcp(
    port: int,
    host: str = "localhost",
    timeout: int = 30,
    interval: float = 1.0,
) -> bool:
    """Wait until a TCP port is accepting connections."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=3):
                return True
        except (ConnectionRefusedError, OSError):
            time.sleep(interval)
    return False


def config_mount(host_path: str, container_path: str, mode: str = "ro") -> dict:
    """Build a volume mount dict for Docker SDK."""
    return {host_path: {"bind": container_path, "mode": mode}}


# ---------------------------------------------------------------------------
# Container lifecycle
# ---------------------------------------------------------------------------

def wait_for_ready(
    container: docker.models.containers.Container,
    check_fn: Callable[[docker.models.containers.Container], bool],
    timeout: int = 60,
    interval: float = 1.0,
) -> bool:
    """Wait until a container passes the readiness check."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            container.reload()
            if container.status != "running":
                time.sleep(interval)
                continue
            if check_fn(container):
                return True
        except Exception:
            pass
        time.sleep(interval)
    return False


def run_query(
    container: docker.models.containers.Container,
    command: list[str],
    timeout: int = 30,
) -> tuple[int, str]:
    """Execute a command inside a container."""
    exit_code, output = container.exec_run(command, demux=False)
    text = output.decode("utf-8", errors="replace") if output else ""
    return exit_code, text


def cleanup_container(
    container: docker.models.containers.Container | None,
    volume: docker.models.volumes.Volume | None = None,
) -> None:
    """Stop and remove a container and its volume."""
    if container:
        try:
            container.stop(timeout=10)
        except Exception:
            pass
        try:
            container.remove(force=True)
        except Exception:
            pass
    if volume:
        try:
            volume.remove(force=True)
        except Exception:
            pass


@contextlib.contextmanager
def removed_on_error(
    container: docker.models.containers.Container,
    *paths: str | None,
) -> Iterator[None]:
    """Remove `container` and delete `paths` if the block raises, then re-raise.

    Start helpers wrap the steps after containers.run() in this, so a failure there
    (reload, port lookup) does not leave the container or its temp config behind.
    """
    try:
        yield
    except BaseException:
        cleanup_container(container)
        for path in paths:
            if path:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(path)
        raise


# ---------------------------------------------------------------------------
# Image tags
# ---------------------------------------------------------------------------

HARDENED_PREFIX = "localhost/safecontainers/"


def is_vanilla(image_tag: str, *, by_suffix: bool = False) -> bool:
    """True when image_tag is the official image rather than a SafeContainers build.

    Default: a tag is vanilla when it contains "vanilla" (the `-vanilla` wrapper) or
    does not start with HARDENED_PREFIX (a plain official tag such as 'nats:2.14').
    by_suffix=True: a tag is vanilla when it contains "-vanilla" or lacks "-hardened",
    whatever its registry prefix (the haproxy and nginx suites use this rule).
    """
    if by_suffix:
        return "-vanilla" in image_tag or "-hardened" not in image_tag
    return "vanilla" in image_tag or not image_tag.startswith(HARDENED_PREFIX)


def image_version(image_tag: str) -> str:
    """Extract the semantic version from an image tag.

    'localhost/safecontainers/memcached:1.6.43-hardened' -> '1.6.43'
    'memcached:1.6.42' -> '1.6.42'
    Returns '' if no version-looking component is found.
    """
    tag = image_tag.rsplit(":", 1)[-1]
    m = re.search(r"v?(\d+\.\d+(?:\.\d+)?)", tag)
    return m.group(1) if m else ""
