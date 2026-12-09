"""
Deep functional tests for memcached (hardened and vanilla — vanilla is ground truth).

Run:
    python3 -m pytest test_memcached_deep.py -v \
        --image localhost/safecontainers/memcached:1.6.43-hardened
    python3 -m pytest test_memcached_deep.py -v \
        --image localhost/safecontainers/memcached:1.6.42-vanilla
"""

import time

from conftest import McClient, run_memcached, _ready_check
from test_helpers import cleanup_container, image_version


class TestCoreOps:
    def test_version_reported(self, mc, memcached_image):
        line = mc.command("version")
        assert line.startswith(b"VERSION ")
        expected = image_version(memcached_image)
        assert expected and line.decode().split()[1] == expected

    def test_set_get(self, mc):
        assert mc.store("set", "k1", b"hello") == b"STORED"
        got = mc.get("k1")
        assert got is not None and got[0] == b"hello"

    def test_get_missing_key(self, mc):
        assert mc.get("does-not-exist") is None

    def test_delete(self, mc):
        mc.store("set", "k-del", b"x")
        assert mc.command("delete k-del") == b"DELETED"
        assert mc.get("k-del") is None
        assert mc.command("delete k-del") == b"NOT_FOUND"

    def test_add_only_when_absent(self, mc):
        mc.command("delete k-add")
        assert mc.store("add", "k-add", b"v1") == b"STORED"
        assert mc.store("add", "k-add", b"v2") == b"NOT_STORED"

    def test_replace_only_when_present(self, mc):
        mc.command("delete k-rep")
        assert mc.store("replace", "k-rep", b"v") == b"NOT_STORED"
        mc.store("set", "k-rep", b"v0")
        assert mc.store("replace", "k-rep", b"v1") == b"STORED"
        assert mc.get("k-rep")[0] == b"v1"

    def test_append_prepend(self, mc):
        mc.store("set", "k-ap", b"mid")
        assert mc.store("append", "k-ap", b"-end") == b"STORED"
        assert mc.store("prepend", "k-ap", b"start-") == b"STORED"
        assert mc.get("k-ap")[0] == b"start-mid-end"

    def test_incr_decr(self, mc):
        mc.store("set", "k-num", b"10")
        assert mc.command("incr k-num 5") == b"15"
        assert mc.command("decr k-num 3") == b"12"
        assert mc.command("decr k-num 100") == b"0"  # clamps at 0

    def test_multi_get(self, mc):
        for i in range(3):
            mc.store("set", f"k-multi-{i}", f"v{i}".encode())
        mc.sock.sendall(b"get k-multi-0 k-multi-1 k-multi-2\r\n")
        seen = {}
        while True:
            line = mc._read_line()
            if line == b"END":
                break
            _, key, _flags, nbytes = line.split()
            val = mc._read_exact(int(nbytes))
            mc._read_exact(2)
            seen[key.decode()] = val
        assert seen == {"k-multi-0": b"v0", "k-multi-1": b"v1", "k-multi-2": b"v2"}

    def test_cas_semantics(self, mc):
        mc.store("set", "k-cas", b"orig")
        _, cas = mc.get("k-cas", verb="gets")
        assert mc.store("cas", "k-cas", b"new", cas=cas) == b"STORED"
        assert mc.store("cas", "k-cas", b"stale", cas=cas) == b"EXISTS"
        assert mc.get("k-cas")[0] == b"new"

    def test_large_value_100kb(self, mc):
        blob = b"x" * (100 * 1024)
        assert mc.store("set", "k-big", blob) == b"STORED"
        assert mc.get("k-big")[0] == blob

    def test_meta_get_set(self, mc):
        # meta protocol (1.6+): ms <key> <datalen>, mg <key> v
        mc.sock.sendall(b"ms k-meta 3\r\nabc\r\n")
        assert mc._read_line().startswith(b"HD")
        mc.sock.sendall(b"mg k-meta v\r\n")
        header = mc._read_line()
        assert header.startswith(b"VA 3")
        assert mc._read_exact(3) == b"abc"


class TestExpiry:
    def test_ttl_expires(self, mc):
        mc.store("set", "k-ttl", b"v", exptime=1)
        assert mc.get("k-ttl") is not None
        time.sleep(2)
        assert mc.get("k-ttl") is None

    def test_touch_extends_ttl(self, mc):
        mc.store("set", "k-touch", b"v", exptime=1)
        assert mc.command("touch k-touch 30") == b"TOUCHED"
        time.sleep(2)
        assert mc.get("k-touch") is not None

    def test_flush_all(self, mc):
        mc.store("set", "k-flush", b"v")
        assert mc.command("flush_all") == b"OK"
        assert mc.get("k-flush") is None


class TestServerBehavior:
    def test_stats_core_fields(self, mc):
        stats = mc.stats()
        assert int(stats["uptime"]) >= 0
        assert "curr_connections" in stats
        assert stats["version"]

    def test_stats_settings_defaults(self, mc):
        settings = mc.stats("settings")
        assert int(settings["maxbytes"]) == 64 * 1024 * 1024  # default -m 64
        assert int(settings["maxconns"]) == 1024

    def test_memory_limit_flag(self, docker_client, memcached_image):
        container, port = run_memcached(docker_client, memcached_image, command=["-m", "128"])
        try:
            assert _ready_check(port)
            c = McClient(port)
            try:
                assert int(c.stats("settings")["maxbytes"]) == 128 * 1024 * 1024
            finally:
                c.close()
        finally:
            cleanup_container(container)

    def test_runs_as_nonroot(self, memcached_container):
        container, _ = memcached_container
        exit_code, out = container.exec_run(["id", "-u"])
        assert exit_code == 0
        assert out.decode().strip() != "0"

    def test_sigterm_graceful_shutdown(self, docker_client, memcached_image):
        container, port = run_memcached(docker_client, memcached_image)
        try:
            assert _ready_check(port)
            container.stop(timeout=10)  # SIGTERM, then SIGKILL after grace
            state = docker_client.api.inspect_container(container.id)["State"]
            assert state["Running"] is False
            assert state["ExitCode"] == 0, f"non-graceful exit: {state['ExitCode']}"
        finally:
            cleanup_container(container)
