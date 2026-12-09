"""Shared fixtures for Valkey functional tests."""
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import docker
import pytest

from test_helpers import (
    cleanup_container,
    image_version,
    run_query,
    wait_for_ready,
)

# Names the test module imports from this conftest.
__all__ = [
    "cleanup_container",
    "image_version",
    "valkey_cli",
    "valkey_ready",
    "wait_for_ready",
]

DEFAULT_IMAGE = "localhost/safecontainers/valkey:9.1.0-hardened"


def pytest_addoption(parser):
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE)


@pytest.fixture(scope="session")
def docker_client():
    return docker.from_env()


@pytest.fixture(scope="module")
def valkey_image(request):
    return request.config.getoption("--image")


def valkey_ready(container):
    """Check if Valkey is accepting connections."""
    try:
        exit_code, output = container.exec_run(["valkey-cli", "ping"])
        return exit_code == 0 and b"PONG" in output
    except Exception:
        return False


def valkey_cli(container, *args):
    """Execute valkey-cli command inside the container."""
    return run_query(container, ["valkey-cli"] + list(args))


@pytest.fixture(scope="module")
def valkey_container(docker_client, valkey_image):
    """Start Valkey container for the module, clean up after."""
    name = f"sc-valkey-test-{uuid.uuid4().hex[:8]}"
    container = docker_client.containers.run(
        valkey_image,
        detach=True,
        name=name,
        ports={"6379/tcp": None},  # random host port
        remove=False,
    )
    try:
        ready = wait_for_ready(container, valkey_ready, timeout=30)
        assert ready, "Valkey did not become ready within 30s"
        yield container
    finally:
        cleanup_container(container)
