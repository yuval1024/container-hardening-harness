"""
Test fixtures for MariaDB image tests (hardened AND vanilla).

Client: PyMySQL from the host against a randomly-mapped port (PyMySQL
is installed on the host for this suite — pure-python, mirrors the
postgresql suite's host-client pattern; exec-ing the in-container mariadb
client is kept only for the healthcheck probe test).
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import pymysql
import pytest
from test_helpers import (
    cleanup_container,
    removed_on_error,
)

import docker

DEFAULT_IMAGE = "localhost/safecontainers/mariadb:11.8.8-hardened"
MARIADB_PORT = 3306
ROOT_PASSWORD = "sc-test-password"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE,
                     help="Container image tag to test")


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def mariadb_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


def run_mariadb(docker_client, image, environment=None, command=None, volumes=None):
    """Start a mariadb container on a random host port; return (container, port)."""
    env = {"MARIADB_ROOT_PASSWORD": ROOT_PASSWORD}
    if environment:
        env.update(environment)
    name = f"sc-mariadb-test-{time.time_ns()}"
    container = docker_client.containers.run(
        image,
        command=command,
        detach=True,
        name=name,
        environment=env,
        ports={f"{MARIADB_PORT}/tcp": None},
        volumes=volumes or {},
    )
    with removed_on_error(container):
        container.reload()
        port = int(
            container.attrs["NetworkSettings"]["Ports"][f"{MARIADB_PORT}/tcp"][0]["HostPort"]
        )
    return container, port


def connect(port, password=ROOT_PASSWORD, dbname=None, timeout=5, **kwargs):
    return pymysql.connect(
        host="127.0.0.1", port=port, user="root",
        password=password, database=dbname, connect_timeout=timeout, **kwargs,
    )


def wait_mariadb_ready(port, timeout=120) -> bool:
    """Wait until root@'%' can log in over TCP (init on first boot takes a while,
    especially on the official image which restarts after its temp-server init)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            conn = connect(port, timeout=3)
            conn.close()
            return True
        except Exception:
            time.sleep(1.0)
    return False


def sql(port, query, dbname=None, password=ROOT_PASSWORD):
    """Run one query autocommitted; return all rows (or None for non-SELECT)."""
    conn = connect(port, password=password, dbname=dbname)
    conn.autocommit(True)
    try:
        with conn.cursor() as cur:
            cur.execute(query)
            if cur.description:
                return cur.fetchall()
            return None
    finally:
        conn.close()


@pytest.fixture(scope="module")
def mariadb_container(docker_client, mariadb_image):
    container, port = run_mariadb(docker_client, mariadb_image)
    try:
        assert wait_mariadb_ready(port), "mariadb did not become ready within 120s"
        yield container, port
    finally:
        cleanup_container(container)
