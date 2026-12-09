"""
Deep functional tests for PostgreSQL (hardened and vanilla — vanilla is ground truth).

Run:
    python3 -m pytest test_postgresql_deep.py -v \
        --image localhost/safecontainers/postgresql:18.4-hardened
    python3 -m pytest test_postgresql_deep.py -v \
        --image localhost/safecontainers/postgresql:18.4-vanilla
"""

import time

import psycopg2
import pytest
from conftest import (
    connect,
    run_postgres,
    sql,
    wait_pg_ready,
)
from test_helpers import cleanup_container, image_version


class TestBasics:
    def test_version_matches_tag(self, pg_container, pg_image):
        _, port = pg_container
        (ver,) = sql(port, "SHOW server_version")[0]
        assert ver.split()[0] == image_version(pg_image)

    def test_crud_roundtrip(self, pg_container):
        _, port = pg_container
        sql(port, "DROP TABLE IF EXISTS sc_t1")
        sql(port, "CREATE TABLE sc_t1 (id serial PRIMARY KEY, name text NOT NULL)")
        sql(port, "INSERT INTO sc_t1 (name) VALUES ('alpha'), ('beta')")
        rows = sql(port, "SELECT name FROM sc_t1 ORDER BY id")
        assert [r[0] for r in rows] == ["alpha", "beta"]
        sql(port, "UPDATE sc_t1 SET name='gamma' WHERE name='beta'")
        assert sql(port, "SELECT count(*) FROM sc_t1 WHERE name='gamma'")[0][0] == 1
        sql(port, "DROP TABLE sc_t1")

    def test_transactions_rollback(self, pg_container):
        _, port = pg_container
        sql(port, "DROP TABLE IF EXISTS sc_tx; CREATE TABLE sc_tx (v int)")
        conn = connect(port)
        try:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO sc_tx VALUES (1)")
            conn.rollback()
        finally:
            conn.close()
        assert sql(port, "SELECT count(*) FROM sc_tx")[0][0] == 0

    def test_create_drop_database(self, pg_container):
        _, port = pg_container
        sql(port, "DROP DATABASE IF EXISTS sc_db_x")
        sql(port, "CREATE DATABASE sc_db_x")
        assert sql(port, "SELECT 1", dbname="sc_db_x")[0][0] == 1
        sql(port, "DROP DATABASE sc_db_x")

    def test_contrib_extension_pgcrypto(self, pg_container):
        _, port = pg_container
        sql(port, "CREATE EXTENSION IF NOT EXISTS pgcrypto")
        (digest_hex,) = sql(port, "SELECT encode(digest('abc','sha256'),'hex')")[0]
        assert digest_hex == (
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        )

    def test_scram_wrong_password_rejected(self, pg_container):
        _, port = pg_container
        with pytest.raises(psycopg2.OperationalError):
            connect(port, password="definitely-wrong")


class TestServerBehavior:
    def test_pg_isready_healthcheck(self, pg_container):
        container, _ = pg_container
        exit_code, out = container.exec_run(["pg_isready", "-U", "postgres"])
        assert exit_code == 0, out.decode()

    def test_server_process_not_root(self, pg_container):
        container, _ = pg_container
        # postgres refuses to run as root on both variants; official image starts
        # as root and drops via gosu, so check pid 1's uid, not exec uid.
        exit_code, out = container.exec_run(["sh", "-c", "grep ^Uid: /proc/1/status"])
        assert exit_code == 0
        assert out.decode().split()[1] != "0"

    def test_runtime_param_override(self, docker_client, pg_image):
        container, port = run_postgres(
            docker_client, pg_image, command=["postgres", "-c", "max_connections=142"]
        )
        try:
            assert wait_pg_ready(port)
            assert sql(port, "SHOW max_connections")[0][0] == "142"
        finally:
            cleanup_container(container)

    def test_postgres_db_env_creates_database(self, docker_client, pg_image):
        container, port = run_postgres(
            docker_client, pg_image, environment={"POSTGRES_DB": "appdb"}
        )
        try:
            assert wait_pg_ready(port)
            assert sql(port, "SELECT 1", dbname="appdb")[0][0] == 1
        finally:
            cleanup_container(container)


class TestPersistenceAndLifecycle:
    def test_data_survives_restart(self, docker_client, pg_image):
        vol = docker_client.volumes.create(name=f"sc-pg-vol-{time.time_ns()}")
        # Mount the PARENT dir: official 18+ images moved PGDATA to a versioned path
        # under /var/lib/postgresql (pg_upgrade support), 16/17 use .../data, ours
        # uses .../data — the parent covers every variant.
        container, port = run_postgres(
            docker_client, pg_image,
            volumes={vol.name: {"bind": "/var/lib/postgresql", "mode": "rw"}},
        )
        try:
            assert wait_pg_ready(port)
            sql(port, "CREATE TABLE sc_persist (v text); INSERT INTO sc_persist VALUES ('kept')")
            container.restart(timeout=30)
            container.reload()
            port2 = int(
                container.attrs["NetworkSettings"]["Ports"]["5432/tcp"][0]["HostPort"]
            )
            assert wait_pg_ready(port2), "not ready after restart"
            assert sql(port2, "SELECT v FROM sc_persist")[0][0] == "kept"
        finally:
            cleanup_container(container, volume=vol)

    def test_sigterm_fast_shutdown_clean(self, docker_client, pg_image):
        container, port = run_postgres(docker_client, pg_image)
        try:
            assert wait_pg_ready(port)
            container.stop(timeout=30)  # SIGTERM = smart shutdown
            state = docker_client.api.inspect_container(container.id)["State"]
            assert state["Running"] is False
            assert state["ExitCode"] == 0, f"non-graceful exit: {state['ExitCode']}"
        finally:
            cleanup_container(container)

    def test_missing_password_refuses_start(self, docker_client, pg_image):
        name = f"sc-postgresql-test-{time.time_ns()}"
        container = docker_client.containers.run(
            pg_image, detach=True, name=name, environment={},
            ports={"5432/tcp": None},
        )
        try:
            deadline = time.monotonic() + 30
            exited = False
            while time.monotonic() < deadline:
                container.reload()
                if container.status == "exited":
                    exited = True
                    break
                time.sleep(1)
            assert exited, "container should refuse to start without POSTGRES_PASSWORD"
            logs = container.logs().decode()
            assert "POSTGRES_PASSWORD" in logs
        finally:
            cleanup_container(container)
