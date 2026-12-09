"""Shared fixtures for HAProxy functional tests."""
import functools
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import docker
import pytest

from test_helpers import (
    cleanup_container,
    http_get,
    is_vanilla as shared_is_vanilla,
    run_query,
    wait_for_ready,
)

DEFAULT_IMAGE = "localhost/safecontainers/haproxy:3.2.5-hardened"


def pytest_addoption(parser):
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE)


@pytest.fixture(scope="session")
def docker_client():
    return docker.from_env()


@pytest.fixture(scope="module")
def haproxy_image(request):
    return request.config.getoption("--image")


# This suite classifies by the -hardened/-vanilla tag suffix, whatever the registry prefix.
is_vanilla = functools.partial(shared_is_vanilla, by_suffix=True)


def process_uids(client, container):
    """UID column of `docker top` for every process in the container."""
    top = client.api.top(container.id)
    uid_col = top["Titles"].index("UID")
    return {proc[uid_col] for proc in top["Processes"]}


# The official image ships no config file. Vanilla runs mount this repo's default
# config so that both variants serve the same frontends (TESTING.md, sanctioned
# deviations). The file is identical in every version directory.
REPO_DEFAULT_CFG = Path(__file__).resolve().parent.parent / "3.2" / "image" / "haproxy.cfg"
CFG_PATH = "/usr/local/etc/haproxy/haproxy.cfg"


def default_volumes(image_tag):
    """Volumes for a container that runs the image's default command."""
    if is_vanilla(image_tag):
        return {str(REPO_DEFAULT_CFG): {"bind": CFG_PATH, "mode": "ro"}}
    return {}


def healthcheck_argv(client, image_tag):
    """The image's HEALTHCHECK as an argv list, or None when it defines none."""
    test = (client.images.get(image_tag).attrs["Config"].get("Healthcheck") or {}).get("Test")
    if not test or test[0] == "NONE":
        return None
    if test[0] == "CMD-SHELL":
        return ["sh", "-c", test[1]]
    return test[1:]


def haproxy_ready(container):
    """Ready when the monitor URI answers 200 on the published stats port.

    Probed from the host: the image ships no HTTP client.
    """
    try:
        port = get_mapped_port(container, "8404/tcp")
    except docker.errors.APIError:
        return False  # the container exited or cannot be inspected yet
    if not port:
        return False
    status, _, _ = http_get(port, "/healthz")  # http_get reports network errors as -1
    return status == 200


def haproxy_exec(container, *args):
    """Execute a command inside the HAProxy container."""
    return run_query(container, list(args))


@pytest.fixture(scope="module")
def haproxy_container(docker_client, haproxy_image):
    """Start HAProxy container for the module, clean up after."""
    name = f"sc-haproxy-test-{uuid.uuid4().hex[:8]}"
    container = docker_client.containers.run(
        haproxy_image,
        detach=True,
        name=name,
        ports={"80/tcp": None, "8404/tcp": None},
        volumes=default_volumes(haproxy_image),
        remove=False,
    )
    try:
        ready = wait_for_ready(container, haproxy_ready, timeout=30)
        assert ready, "HAProxy did not become ready within 30s"
        yield container
    finally:
        cleanup_container(container)


def get_mapped_port(container, container_port="8404/tcp"):
    """Get the host-mapped port for a container port."""
    container.reload()
    ports = container.attrs["NetworkSettings"]["Ports"]
    if container_port in ports and ports[container_port]:
        return int(ports[container_port][0]["HostPort"])
    return None
