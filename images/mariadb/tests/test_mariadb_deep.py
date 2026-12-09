"""
Deep functional tests for MariaDB (hardened AND vanilla — vanilla is ground truth).

Run:
    python3 -m pytest test_mariadb_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/mariadb:11.8.8-hardened
    python3 -m pytest test_mariadb_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/mariadb:11.8.8-vanilla
"""

import os
import tempfile
import time

import pymysql
import pytest
from conftest import (
    connect,
    run_mariadb,
    sql,
    wait_mariadb_ready,
)
from test_helpers import cleanup_container, image_version


class TestBasics:
    def test_version_matches_tag(self, mariadb_container, mariadb_image):
        _, port = mariadb_container
        (ver,) = sql(port, "SELECT VERSION()")[0]
        # e.g. hardened: '11.8.8-MariaDB'; official: '11.8.8-MariaDB-ubu2404'
        assert ver.split("-")[0] == image_version(mariadb_image)
        assert "MariaDB" in ver

    def test_root_login_with_password(self, mariadb_container):
        _, port = mariadb_container
        assert sql(port, "SELECT 1")[0][0] == 1

    def test_wrong_password_rejected(self, mariadb_container):
        _, port = mariadb_container
        with pytest.raises(pymysql.err.OperationalError) as exc:
            connect(port, password="definitely-wrong")
        assert exc.value.args[0] == 1045  # ER_ACCESS_DENIED_ERROR

    def test_crud_roundtrip(self, mariadb_container):
        _, port = mariadb_container
        sql(port, "CREATE DATABASE IF NOT EXISTS sc_crud")
        try:
            sql(port, "CREATE TABLE t1 (id INT AUTO_INCREMENT PRIMARY KEY, "
                      "name VARCHAR(100) NOT NULL)", dbname="sc_crud")
            sql(port, "INSERT INTO t1 (name) VALUES ('alpha'), ('beta')",
                dbname="sc_crud")
            rows = sql(port, "SELECT name FROM t1 ORDER BY id", dbname="sc_crud")
            assert [r[0] for r in rows] == ["alpha", "beta"]
            sql(port, "UPDATE t1 SET name='gamma' WHERE name='beta'", dbname="sc_crud")
            assert sql(port, "SELECT COUNT(*) FROM t1 WHERE name='gamma'",
                       dbname="sc_crud")[0][0] == 1
            sql(port, "DROP TABLE t1", dbname="sc_crud")
        finally:
            sql(port, "DROP DATABASE IF EXISTS sc_crud")

    def test_transactions_rollback(self, mariadb_container):
        _, port = mariadb_container
        sql(port, "CREATE DATABASE IF NOT EXISTS sc_tx")
        try:
            sql(port, "CREATE TABLE tx (v INT) ENGINE=InnoDB", dbname="sc_tx")
            conn = connect(port, dbname="sc_tx")
            try:
                with conn.cursor() as cur:
                    cur.execute("INSERT INTO tx VALUES (1)")
                conn.rollback()
            finally:
                conn.close()
            assert sql(port, "SELECT COUNT(*) FROM tx", dbname="sc_tx")[0][0] == 0
        finally:
            sql(port, "DROP DATABASE IF EXISTS sc_tx")

    def test_utf8mb4_roundtrip(self, mariadb_container):
        _, port = mariadb_container
        sql(port, "CREATE DATABASE IF NOT EXISTS sc_utf8 CHARACTER SET utf8mb4")
        try:
            conn = connect(port, dbname="sc_utf8", charset="utf8mb4")
            conn.autocommit(True)
            try:
                with conn.cursor() as cur:
                    cur.execute("CREATE TABLE u (s VARCHAR(64)) "
                                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
                    cur.execute("INSERT INTO u VALUES (%s)", ("snowman ☃ emoji \U0001f40d",))
                    cur.execute("SELECT s FROM u")
                    assert cur.fetchone()[0] == "snowman ☃ emoji \U0001f40d"
            finally:
                conn.close()
        finally:
            sql(port, "DROP DATABASE IF EXISTS sc_utf8")


class TestConfigAndEnv:
    def test_mariadb_database_env(self, docker_client, mariadb_image):
        container, port = run_mariadb(
            docker_client, mariadb_image, environment={"MARIADB_DATABASE": "appdb"}
        )
        try:
            assert wait_mariadb_ready(port)
            assert sql(port, "SELECT 1", dbname="appdb")[0][0] == 1
        finally:
            cleanup_container(container)

    def test_custom_config_mount(self, docker_client, mariadb_image):
        # Drop-in config via the conf.d include dir (present on both variants).
        with tempfile.NamedTemporaryFile(
            "w", suffix=".cnf", delete=False
        ) as f:
            f.write("[mysqld]\nmax_connections = 142\n")
            cnf_path = f.name
        os.chmod(cnf_path, 0o644)  # NamedTemporaryFile is 0600; the container uid must read it
        container = None
        try:
            container, port = run_mariadb(
                docker_client, mariadb_image,
                volumes={cnf_path: {"bind": "/etc/mysql/conf.d/sc-test.cnf",
                                    "mode": "ro"}},
            )
            assert wait_mariadb_ready(port)
            rows = sql(port, "SHOW VARIABLES LIKE 'max_connections'")
            assert rows[0][1] == "142"
        finally:
            cleanup_container(container)
            os.unlink(cnf_path)

    def test_runtime_arg_override(self, docker_client, mariadb_image):
        # Option-only command: both entrypoints prepend mariadbd when $1 is a flag.
        container, port = run_mariadb(
            docker_client, mariadb_image, command=["--max-connections=143"]
        )
        try:
            assert wait_mariadb_ready(port)
            rows = sql(port, "SHOW VARIABLES LIKE 'max_connections'")
            assert rows[0][1] == "143"
        finally:
            cleanup_container(container)


class TestSecurityAndLifecycle:
    def test_server_process_not_root(self, mariadb_container):
        container, _ = mariadb_container
        # Official image starts as root and drops via gosu (pid 1 becomes mariadbd
        # as uid 999); ours is USER 10001 throughout — check pid 1's uid, not the
        # exec uid.
        exit_code, out = container.exec_run(["sh", "-c", "grep ^Uid: /proc/1/status"])
        assert exit_code == 0
        assert out.decode().split()[1] != "0"

    def test_healthcheck_ping(self, mariadb_container):
        container, _ = mariadb_container
        # Unauthenticated ping exits 0 when the server answers (both variants).
        exit_code, out = container.exec_run(
            ["mariadb-admin", "ping", "-h", "127.0.0.1", "--silent"]
        )
        assert exit_code == 0, out.decode()

    def test_data_survives_new_container(self, docker_client, mariadb_image):
        # Named volume at /var/lib/mysql — the official image's VOLUME path
        # (unversioned, unlike postgres 18+, so no parent-dir indirection needed).
        vol = docker_client.volumes.create(name=f"sc-mariadb-vol-{time.time_ns()}")
        container = None
        try:
            container, port = run_mariadb(
                docker_client, mariadb_image,
                volumes={vol.name: {"bind": "/var/lib/mysql", "mode": "rw"}},
            )
            assert wait_mariadb_ready(port)
            sql(port, "CREATE DATABASE persist_db")
            sql(port, "CREATE TABLE persist_db.t (v VARCHAR(32))")
            sql(port, "INSERT INTO persist_db.t VALUES ('kept')")
            cleanup_container(container)
            container = None

            container, port = run_mariadb(
                docker_client, mariadb_image,
                volumes={vol.name: {"bind": "/var/lib/mysql", "mode": "rw"}},
            )
            assert wait_mariadb_ready(port), "not ready after re-create"
            assert sql(port, "SELECT v FROM persist_db.t")[0][0] == "kept"
        finally:
            cleanup_container(container, volume=vol)

    def test_sigterm_clean_shutdown(self, docker_client, mariadb_image):
        container, port = run_mariadb(docker_client, mariadb_image)
        try:
            assert wait_mariadb_ready(port)
            container.stop(timeout=60)  # SIGTERM
            state = docker_client.api.inspect_container(container.id)["State"]
            assert state["Running"] is False
            assert state["ExitCode"] == 0, f"non-graceful exit: {state['ExitCode']}"
        finally:
            cleanup_container(container)

    def test_no_crash_recovery_after_restart(self, docker_client, mariadb_image):
        container, port = run_mariadb(docker_client, mariadb_image)
        try:
            assert wait_mariadb_ready(port)
            restart_ts = int(time.time())
            container.restart(timeout=60)
            container.reload()
            port2 = int(
                container.attrs["NetworkSettings"]["Ports"]["3306/tcp"][0]["HostPort"]
            )
            assert wait_mariadb_ready(port2), "not ready after restart"
            logs = container.logs(since=restart_ts).decode(errors="replace")
            # A clean SIGTERM shutdown must not leave InnoDB needing recovery.
            assert "Starting crash recovery" not in logs
            assert "Crash recovery finished" not in logs
        finally:
            cleanup_container(container)
