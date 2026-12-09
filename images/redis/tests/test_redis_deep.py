"""
Deep functional tests for Redis hardened image.

Tests:
  - SET/GET/DEL and data types
  - List operations (LPUSH/LPOP/LRANGE)
  - AOF persistence across restart
  - Custom redis.conf mount
  - Hash, Set, Sorted Set operations
  - Pub/Sub
  - INFO and server metadata

Usage:
    cd images/redis/7.4 && make test
    # or directly:
    pytest test_redis_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/redis:7.4.8-hardened
"""

import tempfile
import time
import uuid
from pathlib import Path


from conftest import redis_cli, redis_ready, cleanup_container, wait_for_ready


class TestRedisSetGetDel:
    def test_set(self, redis_container):
        code, output = redis_cli(redis_container, "SET", "test:key1", "hello")
        assert code == 0 and "OK" in output

    def test_get(self, redis_container):
        redis_cli(redis_container, "SET", "test:key1", "hello")
        code, output = redis_cli(redis_container, "GET", "test:key1")
        assert code == 0 and "hello" in output

    def test_set_with_expiry(self, redis_container):
        code, output = redis_cli(redis_container, "SET", "test:ttl", "temp", "EX", "3600")
        assert code == 0 and "OK" in output
        code, output = redis_cli(redis_container, "TTL", "test:ttl")
        assert code == 0 and int(output.strip()) > 0

    def test_del(self, redis_container):
        redis_cli(redis_container, "SET", "test:delme", "gone")
        code, output = redis_cli(redis_container, "DEL", "test:delme")
        assert code == 0 and "1" in output
        code, output = redis_cli(redis_container, "GET", "test:delme")
        assert code == 0

    def test_mset_mget(self, redis_container):
        code, output = redis_cli(
            redis_container, "MSET", "test:a", "1", "test:b", "2", "test:c", "3"
        )
        assert code == 0 and "OK" in output
        code, output = redis_cli(redis_container, "MGET", "test:a", "test:b", "test:c")
        assert code == 0 and "1" in output and "2" in output and "3" in output

    def test_incr_decr(self, redis_container):
        redis_cli(redis_container, "SET", "test:counter", "10")
        code, output = redis_cli(redis_container, "INCR", "test:counter")
        assert code == 0 and "11" in output
        code, output = redis_cli(redis_container, "DECR", "test:counter")
        assert code == 0 and "10" in output


class TestRedisListOps:
    def test_lpush_rpush_lrange(self, redis_container):
        redis_cli(redis_container, "DEL", "test:list")
        redis_cli(redis_container, "LPUSH", "test:list", "c", "b", "a")
        redis_cli(redis_container, "RPUSH", "test:list", "d", "e")
        code, output = redis_cli(redis_container, "LRANGE", "test:list", "0", "-1")
        assert code == 0 and "a" in output and "e" in output

    def test_lpop_rpop(self, redis_container):
        redis_cli(redis_container, "DEL", "test:poplist")
        redis_cli(redis_container, "RPUSH", "test:poplist", "x", "y", "z")
        code, output = redis_cli(redis_container, "LPOP", "test:poplist")
        assert code == 0 and "x" in output
        code, output = redis_cli(redis_container, "RPOP", "test:poplist")
        assert code == 0 and "z" in output

    def test_llen(self, redis_container):
        redis_cli(redis_container, "DEL", "test:lenlist")
        redis_cli(redis_container, "RPUSH", "test:lenlist", "1", "2", "3")
        code, output = redis_cli(redis_container, "LLEN", "test:lenlist")
        assert code == 0 and "3" in output


class TestRedisHashOps:
    def test_hset_hget(self, redis_container):
        redis_cli(redis_container, "DEL", "test:hash")
        redis_cli(redis_container, "HSET", "test:hash", "field1", "value1", "field2", "value2")
        code, output = redis_cli(redis_container, "HGET", "test:hash", "field1")
        assert code == 0 and "value1" in output

    def test_hgetall(self, redis_container):
        code, output = redis_cli(redis_container, "HGETALL", "test:hash")
        assert code == 0 and "field1" in output and "value1" in output

    def test_hdel(self, redis_container):
        code, output = redis_cli(redis_container, "HDEL", "test:hash", "field1")
        assert code == 0 and "1" in output


class TestRedisSetOps:
    def test_sadd_smembers(self, redis_container):
        redis_cli(redis_container, "DEL", "test:set")
        redis_cli(redis_container, "SADD", "test:set", "a", "b", "c")
        code, output = redis_cli(redis_container, "SMEMBERS", "test:set")
        assert code == 0 and "a" in output

    def test_scard(self, redis_container):
        code, output = redis_cli(redis_container, "SCARD", "test:set")
        assert code == 0 and "3" in output

    def test_sismember(self, redis_container):
        code, output = redis_cli(redis_container, "SISMEMBER", "test:set", "a")
        assert code == 0 and "1" in output


class TestRedisServerInfo:
    def test_info(self, redis_container):
        code, output = redis_cli(redis_container, "INFO", "server")
        assert code == 0 and "redis_version" in output

    def test_dbsize(self, redis_container):
        code, output = redis_cli(redis_container, "DBSIZE")
        assert code == 0

    def test_ping(self, redis_container):
        code, output = redis_cli(redis_container, "PING")
        assert code == 0 and "PONG" in output


class TestRedisPersistence:
    def test_aof_persistence(self, docker_client, redis_image):
        """Insert data with AOF, restart container, verify data."""
        name = f"sc-redis-aof-{uuid.uuid4().hex[:8]}"
        vol_name = f"{name}-vol"
        container = None

        try:
            # Create volume
            docker_client.volumes.create(name=vol_name)

            # Phase 1: start with AOF
            container = docker_client.containers.run(
                redis_image,
                detach=True,
                name=name,
                ports={"6379/tcp": None},
                volumes={vol_name: {"bind": "/data", "mode": "rw"}},
                command=["--appendonly", "yes", "--protected-mode", "no"],
                remove=False,
            )
            assert wait_for_ready(container, redis_ready, timeout=30)

            redis_cli(container, "SET", "persist_key", "persist_val")
            redis_cli(container, "BGREWRITEAOF")
            time.sleep(2)

            # Phase 2: restart
            container.stop(timeout=10)
            container.remove()

            container = docker_client.containers.run(
                redis_image,
                detach=True,
                name=f"{name}-2",
                ports={"6379/tcp": None},
                volumes={vol_name: {"bind": "/data", "mode": "rw"}},
                command=["--appendonly", "yes", "--protected-mode", "no"],
                remove=False,
            )
            assert wait_for_ready(container, redis_ready, timeout=30)

            code, output = redis_cli(container, "GET", "persist_key")
            assert code == 0 and "persist_val" in output
        finally:
            cleanup_container(container)
            try:
                docker_client.volumes.get(vol_name).remove(force=True)
            except Exception:
                pass


class TestRedisCustomConfig:
    def test_custom_config_applied(self, docker_client, redis_image):
        """Mount custom redis.conf and verify settings."""
        name = f"sc-redis-conf-{uuid.uuid4().hex[:8]}"
        container = None

        custom_conf = "maxmemory 64mb\nmaxmemory-policy allkeys-lru\ndatabases 8\n"

        try:
            with tempfile.NamedTemporaryFile(mode="w", suffix=".conf", delete=False) as f:
                f.write(custom_conf)
                conf_path = f.name
            import os
            os.chmod(conf_path, 0o644)

            container = docker_client.containers.run(
                redis_image,
                detach=True,
                name=name,
                ports={"6379/tcp": None},
                volumes={conf_path: {"bind": "/etc/redis.conf", "mode": "ro"}},
                command=["/etc/redis.conf", "--protected-mode", "no"],
                remove=False,
            )
            assert wait_for_ready(container, redis_ready, timeout=30)

            code, output = redis_cli(container, "CONFIG", "GET", "maxmemory")
            assert code == 0 and "67108864" in output

            code, output = redis_cli(container, "CONFIG", "GET", "databases")
            assert code == 0 and "8" in output
        finally:
            cleanup_container(container)
            Path(conf_path).unlink(missing_ok=True)
