"""
Test fixtures for nginx image tests.

Imports shared helpers from lib/test_helpers.py and adds
nginx-specific fixtures (--image flag, nginx_image fixture).
"""

import functools
import sys
from pathlib import Path

# Add shared lib to path
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import pytest
from test_helpers import (
    cleanup_container,
    find_free_port,
    http_get,
    is_vanilla as shared_is_vanilla,
    wait_for_http,
)

import docker

# Names the test module imports from this conftest.
__all__ = [
    "cleanup_container",
    "find_free_port",
    "healthcheck_argv",
    "http_get",
    "is_vanilla",
    "process_uids",
    "wait_for_http",
]

DEFAULT_IMAGE = "localhost/safecontainers/nginx:1.28.3-hardened"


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
def nginx_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


# This suite classifies by the -hardened/-vanilla tag suffix, whatever the registry prefix.
is_vanilla = functools.partial(shared_is_vanilla, by_suffix=True)


def healthcheck_argv(client: docker.DockerClient, image_tag: str) -> list[str] | None:
    """The image's HEALTHCHECK as an argv list, or None when it defines none."""
    test = (client.images.get(image_tag).attrs["Config"].get("Healthcheck") or {}).get("Test")
    if not test or test[0] == "NONE":
        return None
    if test[0] == "CMD-SHELL":
        return ["sh", "-c", test[1]]
    return test[1:]


def process_uids(client: docker.DockerClient, container) -> set[str]:
    """UID column of `docker top` for every process in the container."""
    top = client.api.top(container.id)
    uid_col = top["Titles"].index("UID")
    return {proc[uid_col] for proc in top["Processes"]}
