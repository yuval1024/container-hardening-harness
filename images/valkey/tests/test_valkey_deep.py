"""
Deep functional tests for the Valkey hardened image.

Adapted from images/redis/tests/test_redis_deep.py (valkey is a redis fork)
with valkey semantics: valkey-cli client, valkey_version in INFO, sorted-set
coverage, non-root server assertion.

All tests must pass on BOTH the hardened image and the vanilla official image
(valkey/valkey) — vanilla is the ground truth for expected behavior.

Usage:
    cd images/valkey/9.1 && make test
    # or directly:
    pytest test_valkey_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/valkey:9.1.0-hardened
"""

import os
import tempfile
import time
import uuid
from pathlib import Path


from conftest import valkey_cli, valkey_ready, cleanup_container, wait_for_ready, image_version


class TestValkeyStringOps:
    def test_set(self, valkey_container):
        code, output = valkey_cli(valkey_container, "SET", "test:key1", "hello")
        assert code == 0 and "OK" in output

    def test_get(self, valkey_container):
        valkey_cli(valkey_container, "SET", "test:key1", "hello")
        code, output = valkey_cli(valkey_container, "GET", "test:key1")
        assert code == 0 and "hello" in output

    def test_set_with_expiry(self, valkey_container):
        code, output = valkey_cli(valkey_container, "SET", "test:ttl", "temp", "EX", "3600")
        assert code == 0 and "OK" in output
        code, output = valkey_cli(valkey_container, "TTL", "test:ttl")
        assert code == 0 and int(output.strip()) > 0

    def test_del(self, valkey_container):
        valkey_cli(valkey_container, "SET", "test:delme", "gone")
        code, output = valkey_cli(valkey_container, "DEL", "test:delme")
        assert code == 0 and "1" in output
        code, output = valkey_cli(valkey_container, "EXISTS", "test:delme")
        assert code == 0 and "0" in output

    def test_mset_mget(self, valkey_container):
        code, output = valkey_cli(
            valkey_container, "MSET", "test:a", "1", "test:b", "2", "test:c", "3"
        )
        assert code == 0 and "OK" in output
        code, output = valkey_cli(valkey_container, "MGET", "test:a", "test:b", "test:c")
        assert code == 0 and "1" in output and "2" in output and "3" in output

    def test_incr_decr(self, valkey_container):
        valkey_cli(valkey_container, "SET", "test:counter", "10")
        code, output = valkey_cli(valkey_container, "INCR", "test:counter")
        assert code == 0 and "11" in output
        code, output = valkey_cli(valkey_container, "DECR", "test:counter")
        assert code == 0 and "10" in output


class TestValkeyListOps:
    def test_lpush_rpush_lrange(self, valkey_container):
        valkey_cli(valkey_container, "DEL", "test:list")
        valkey_cli(valkey_container, "LPUSH", "test:list", "c", "b", "a")
        valkey_cli(valkey_container, "RPUSH", "test:list", "d", "e")
        code, output = valkey_cli(valkey_container, "LRANGE", "test:list", "0", "-1")
        assert code == 0 and "a" in output and "e" in output

    def test_lpop_rpop(self, valkey_container):
        valkey_cli(valkey_container, "DEL", "test:poplist")
        valkey_cli(valkey_container, "RPUSH", "test:poplist", "x", "y", "z")
        code, output = valkey_cli(valkey_container, "LPOP", "test:poplist")
        assert code == 0 and "x" in output
        code, output = valkey_cli(valkey_container, "RPOP", "test:poplist")
        assert code == 0 and "z" in output

    def test_llen(self, valkey_container):
        valkey_cli(valkey_container, "DEL", "test:lenlist")
        valkey_cli(valkey_container, "RPUSH", "test:lenlist", "1", "2", "3")
        code, output = valkey_cli(valkey_container, "LLEN", "test:lenlist")
        assert code == 0 and "3" in output


class TestValkeyHashOps:
    def test_hset_hget(self, valkey_container):
        valkey_cli(valkey_container, "DEL", "test:hash")
        valkey_cli(valkey_container, "HSET", "test:hash", "field1", "value1", "field2", "value2")
        code, output = valkey_cli(valkey_container, "HGET", "test:hash", "field1")
        assert code == 0 and "value1" in output

    def test_hgetall(self, valkey_container):
        valkey_cli(valkey_container, "DEL", "test:hash2")
        valkey_cli(valkey_container, "HSET", "test:hash2", "field1", "value1")
        code, output = valkey_cli(valkey_container, "HGETALL", "test:hash2")
        assert code == 0 and "field1" in output and "value1" in output

    def test_hdel(self, valkey_container):
        valkey_cli(valkey_container, "DEL", "test:hash3")
        valkey_cli(valkey_container, "HSET", "test:hash3", "field1", "value1")
        code, output = valkey_cli(valkey_container, "HDEL", "test:hash3", "field1")
        assert code == 0 and "1" in output


class TestValkeySetOps:
    def test_sadd_smembers(self, valkey_container):
        valkey_cli(valkey_container, "DEL", "test:set")
        valkey_cli(valkey_container, "SADD", "test:set", "a", "b", "c")
        code, output = valkey_cli(valkey_container, "SMEMBERS", "test:set")
        assert code == 0 and "a" in output

    def test_scard(self, valkey_container):
        valkey_cli(valkey_container, "DEL", "test:set2")
        valkey_cli(valkey_container, "SADD", "test:set2", "a", "b", "c")
        code, output = valkey_cli(valkey_container, "SCARD", "test:set2")
        assert code == 0 and "3" in output

    def test_sismember(self, valkey_container):
        valkey_cli(valkey_container, "DEL", "test:set3")
        valkey_cli(valkey_container, "SADD", "test:set3", "a")
        code, output = valkey_cli(valkey_container, "SISMEMBER", "test:set3", "a")
        assert code == 0 and "1" in output


class TestValkeySortedSetOps:
    def test_zadd_zrange_zscore(self, valkey_container):
        valkey_cli(valkey_container, "DEL", "test:zset")
        valkey_cli(valkey_container, "ZADD", "test:zset", "1", "one", "2", "two", "3", "three")
        code, output = valkey_cli(valkey_container, "ZRANGE", "test:zset", "0", "-1")
        assert code == 0 and output.strip().splitlines()[0] == "one"
        code, output = valkey_cli(valkey_container, "ZSCORE", "test:zset", "two")
        assert code == 0 and "2" in output


class TestValkeyServerInfo:
    def test_info_valkey_version(self, valkey_container):
        code, output = valkey_cli(valkey_container, "INFO", "server")
        assert code == 0 and "valkey_version" in output

    def test_version_matches_tag(self, valkey_container, valkey_image):
        """The reported valkey_version must equal the version in the image tag."""
        expected = image_version(valkey_image)
        assert expected, f"cannot parse version from tag {valkey_image}"
        code, output = valkey_cli(valkey_container, "INFO", "server")
        assert code == 0
        versions = [
            line.split(":", 1)[1].strip()
            for line in output.splitlines()
            if line.startswith("valkey_version:")
        ]
        assert versions and versions[0] == expected

    def test_ping(self, valkey_container):
        code, output = valkey_cli(valkey_container, "PING")
        assert code == 0 and "PONG" in output

    def test_dbsize(self, valkey_container):
        code, output = valkey_cli(valkey_container, "DBSIZE")
        assert code == 0

    def test_server_runs_nonroot(self, valkey_container):
        """PID 1 (valkey-server) must not run as root on either variant.

        Hardened: USER valkey (uid 10001). Vanilla: root entrypoint drops to
        uid 999 via setpriv. Read /proc/1/status (exec user differs per image,
        so `id -u` would not test the server process).
        """
        code, output = valkey_cli(valkey_container, "PING")  # ensure server is up
        assert code == 0
        exit_code, output = valkey_container.exec_run(
            ["sh", "-c", "grep '^Uid:' /proc/1/status"]
        )
        assert exit_code == 0
        real_uid = output.decode().split()[1]
        assert real_uid != "0", f"valkey-server runs as root: {output!r}"


class TestValkeyPersistence:
    def test_aof_persistence(self, docker_client, valkey_image):
        """Insert data with AOF, restart container, verify data."""
        name = f"sc-valkey-test-aof-{uuid.uuid4().hex[:8]}"
        vol_name = f"{name}-vol"
        container = None

        try:
            docker_client.volumes.create(name=vol_name)

            # Phase 1: start with AOF. Flag-style command works identically on
            # both variants (entrypoint prepends valkey-server for -* args).
            container = docker_client.containers.run(
                valkey_image,
                detach=True,
                name=name,
                ports={"6379/tcp": None},
                volumes={vol_name: {"bind": "/data", "mode": "rw"}},
                command=["--appendonly", "yes"],
                remove=False,
            )
            assert wait_for_ready(container, valkey_ready, timeout=30)

            valkey_cli(container, "SET", "persist_key", "persist_val")
            valkey_cli(container, "BGREWRITEAOF")
            time.sleep(2)

            # Phase 2: restart
            container.stop(timeout=10)
            container.remove()

            container = docker_client.containers.run(
                valkey_image,
                detach=True,
                name=f"{name}-2",
                ports={"6379/tcp": None},
                volumes={vol_name: {"bind": "/data", "mode": "rw"}},
                command=["--appendonly", "yes"],
                remove=False,
            )
            assert wait_for_ready(container, valkey_ready, timeout=30)

            code, output = valkey_cli(container, "GET", "persist_key")
            assert code == 0 and "persist_val" in output
        finally:
            cleanup_container(container)
            try:
                docker_client.volumes.get(vol_name).remove(force=True)
            except Exception:
                pass


class TestValkeyCustomConfig:
    def test_custom_config_applied(self, docker_client, valkey_image):
        """Mount a custom valkey.conf and verify settings apply."""
        name = f"sc-valkey-test-conf-{uuid.uuid4().hex[:8]}"
        container = None

        custom_conf = "maxmemory 64mb\nmaxmemory-policy allkeys-lru\ndatabases 8\n"

        try:
            with tempfile.NamedTemporaryFile(mode="w", suffix=".conf", delete=False) as f:
                f.write(custom_conf)
                conf_path = f.name
            os.chmod(conf_path, 0o644)  # container user must be able to read it

            # A *.conf first arg works identically on both variants (entrypoint
            # prepends valkey-server for conf-file args).
            container = docker_client.containers.run(
                valkey_image,
                detach=True,
                name=name,
                ports={"6379/tcp": None},
                volumes={conf_path: {"bind": "/etc/valkey.conf", "mode": "ro"}},
                command=["/etc/valkey.conf"],
                remove=False,
            )
            assert wait_for_ready(container, valkey_ready, timeout=30)

            code, output = valkey_cli(container, "CONFIG", "GET", "maxmemory")
            assert code == 0 and "67108864" in output

            code, output = valkey_cli(container, "CONFIG", "GET", "databases")
            assert code == 0 and "8" in output
        finally:
            cleanup_container(container)
            Path(conf_path).unlink(missing_ok=True)
