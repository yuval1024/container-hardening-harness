"""Shared fixtures for Redis functional tests."""
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import docker
import pytest

from test_helpers import cleanup_container, wait_for_ready, run_query

DEFAULT_IMAGE = "localhost/safecontainers/redis:7.4.8-hardened"


def pytest_addoption(parser):
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE)


@pytest.fixture(scope="session")
def docker_client():
    return docker.from_env()


@pytest.fixture(scope="module")
def redis_image(request):
    return request.config.getoption("--image")


def redis_ready(container):
    """Check if Redis is accepting connections."""
    try:
        exit_code, output = container.exec_run(["redis-cli", "ping"])
        return exit_code == 0 and b"PONG" in output
    except Exception:
        return False


def redis_cli(container, *args):
    """Execute redis-cli command inside the container."""
    return run_query(container, ["redis-cli"] + list(args))


@pytest.fixture(scope="module")
def redis_container(docker_client, redis_image):
    """Start Redis container for the module, clean up after."""
    name = f"sc-redis-test-{uuid.uuid4().hex[:8]}"
    container = docker_client.containers.run(
        redis_image,
        detach=True,
        name=name,
        ports={"6379/tcp": None},
        remove=False,
    )
    try:
        ready = wait_for_ready(container, redis_ready, timeout=30)
        assert ready, "Redis did not become ready within 30s"
        yield container
    finally:
        cleanup_container(container)
