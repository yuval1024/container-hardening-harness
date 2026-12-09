"""
Test fixtures for PostgreSQL image tests (hardened AND vanilla).

Uses psycopg2 from the host against a randomly-mapped port.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import psycopg2
import pytest
from test_helpers import (
    cleanup_container,
    removed_on_error,
)

import docker

DEFAULT_IMAGE = "localhost/safecontainers/postgresql:18.4-hardened"
PG_PORT = 5432
PG_PASSWORD = "sc-test-password"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE,
                     help="Container image tag to test")


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="module")
def pg_image(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--image")


def run_postgres(docker_client, image, environment=None, command=None, volumes=None):
    """Start a postgres container on a random host port; return (container, port)."""
    env = {"POSTGRES_PASSWORD": PG_PASSWORD}
    if environment:
        env.update(environment)
    name = f"sc-postgresql-test-{time.time_ns()}"
    container = docker_client.containers.run(
        image,
        command=command,
        detach=True,
        name=name,
        environment=env,
        ports={f"{PG_PORT}/tcp": None},
        volumes=volumes or {},
    )
    with removed_on_error(container):
        container.reload()
        port = int(container.attrs["NetworkSettings"]["Ports"][f"{PG_PORT}/tcp"][0]["HostPort"])
    return container, port


def connect(port, password=PG_PASSWORD, dbname="postgres", timeout=5):
    return psycopg2.connect(
        host="127.0.0.1", port=port, user="postgres",
        password=password, dbname=dbname, connect_timeout=timeout,
    )


def wait_pg_ready(port, timeout=60) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            conn = connect(port, timeout=3)
            conn.close()
            return True
        except Exception:
            time.sleep(1.0)
    return False


def sql(port, query, dbname="postgres", password=PG_PASSWORD):
    """Run one query; return all rows (or None for non-SELECT)."""
    conn = connect(port, password=password, dbname=dbname)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(query)
            if cur.description:
                return cur.fetchall()
            return None
    finally:
        conn.close()


@pytest.fixture(scope="module")
def pg_container(docker_client, pg_image):
    container, port = run_postgres(docker_client, pg_image)
    try:
        assert wait_pg_ready(port), "postgres did not become ready within 60s"
        yield container, port
    finally:
        cleanup_container(container)
