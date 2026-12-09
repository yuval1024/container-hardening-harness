"""
Deep functional tests for Apache ZooKeeper (hardened AND vanilla — vanilla is
ground truth).

Run:
    python3 -m pytest test_zookeeper_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/zookeeper:3.9.5-hardened
    python3 -m pytest test_zookeeper_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/zookeeper:3.9.5-vanilla

Ground-truth notes (probed on the official zookeeper:3.9.5 before writing
these tests):
  - PID 1 is java: the official entrypoint gosu-drops to uid 1000 and
    zkServer.sh start-foreground execs the JVM; SIGTERM stops it in ~1s with
    exit code 143 (JVM default SIGTERM exit; no shutdown-hook remap).
  - `srvr`/`stat` print "Zookeeper version: 3.9.5-<git sha>, built on ..." —
    the official -bin tarball embeds the release commit. Our source-tarball
    build has no .git, so version assertions match the "3.9.5" prefix only.
  - zkCli.sh exits 0 on success, 1 on errors (e.g. get of a missing node).
"""

import os
import tempfile
import time

from conftest import (
    admin_get,
    cleanup_zk,
    four_letter,
    run_zookeeper,
    wait_zk_ready,
    wait_zk_ready_admin,
    zkcli,
)
from test_helpers import image_version


class TestStartupAndConfig:
    def test_default_entrypoint_generates_config(self, docker_client,
                                                 zookeeper_image):
        # No whitelist env: readiness via the AdminServer (default-enabled).
        container, _, admin_port = run_zookeeper(docker_client, zookeeper_image)
        try:
            assert wait_zk_ready_admin(admin_port), \
                "AdminServer ruok not answering within 60s"
            rc, out = container.exec_run(["cat", "/conf/zoo.cfg"])
            assert rc == 0
            cfg = out.decode()
            assert "dataDir=/data" in cfg
            assert "dataLogDir=/datalog" in cfg
            assert "standaloneEnabled=true" in cfg
        finally:
            cleanup_zk(container)

    def test_mounted_zoo_cfg(self, docker_client, zookeeper_image):
        # Entrypoint skips config generation when /conf/zoo.cfg exists.
        with tempfile.NamedTemporaryFile("w", suffix=".cfg", delete=False) as f:
            f.write(
                "dataDir=/data\n"
                "dataLogDir=/datalog\n"
                "tickTime=2000\n"
                "clientPort=2181\n"
                "4lw.commands.whitelist=*\n"
            )
            cfg_path = f.name
        os.chmod(cfg_path, 0o644)  # NamedTemporaryFile is 0600; the container uid must read it
        container = None
        try:
            container, client_port, _ = run_zookeeper(
                docker_client, zookeeper_image,
                volumes={cfg_path: {"bind": "/conf/zoo.cfg", "mode": "ro"}},
            )
            assert wait_zk_ready(client_port), \
                "server with mounted zoo.cfg did not answer ruok"
            assert "Mode: standalone" in four_letter(client_port, "srvr")
        finally:
            cleanup_zk(container)
            os.unlink(cfg_path)

    def test_env_overrides_generated_config(self, docker_client,
                                            zookeeper_image):
        container, client_port, _ = run_zookeeper(
            docker_client, zookeeper_image,
            environment={"ZOO_TICK_TIME": "2500",
                         "ZOO_4LW_COMMANDS_WHITELIST": "*"},
        )
        try:
            assert wait_zk_ready(client_port)
            assert "tickTime=2500" in four_letter(client_port, "conf")
        finally:
            cleanup_zk(container)

    def test_myid_written(self, zookeeper_container):
        container, _, _ = zookeeper_container
        rc, out = container.exec_run(["cat", "/data/myid"])
        assert rc == 0
        assert out.decode().strip() == "1"


class TestFourLetterAndAdmin:
    def test_ruok(self, zookeeper_container):
        _, client_port, _ = zookeeper_container
        assert four_letter(client_port, "ruok") == "imok"

    def test_srvr_mode_standalone(self, zookeeper_container):
        _, client_port, _ = zookeeper_container
        assert "Mode: standalone" in four_letter(client_port, "srvr")

    def test_stat_version_matches_tag(self, zookeeper_container,
                                      zookeeper_image):
        _, client_port, _ = zookeeper_container
        expected = image_version(zookeeper_image)
        # Official stamp: "3.9.5-<git sha>, built on ..."; source-tarball
        # builds have no git sha — assert the version prefix only.
        assert f"Zookeeper version: {expected}" in four_letter(client_port, "stat")

    def test_mntr_metrics(self, zookeeper_container):
        _, client_port, _ = zookeeper_container
        out = four_letter(client_port, "mntr")
        assert "zk_version" in out
        assert "standalone" in out  # zk_server_state

    def test_adminserver_stat(self, zookeeper_container, zookeeper_image):
        _, _, admin_port = zookeeper_container
        data = admin_get(admin_port, "stat")
        assert data.get("error") is None
        assert data["version"].startswith(image_version(zookeeper_image))


class TestZnodeOps:
    def test_zkcli_create_get(self, zookeeper_container):
        container, _, _ = zookeeper_container
        rc, out = zkcli(container, "create", "/sc-crud", "hello-sc")
        assert rc == 0, out
        assert "Created /sc-crud" in out
        rc, out = zkcli(container, "get", "/sc-crud")
        assert rc == 0
        # Whole-line match: zkCli prints the znode data on its own line amid
        # client log noise (which contains arbitrary substrings, e.g. the TLS
        # protocol list "TLSv1.1" matches a naive "v1" substring check).
        assert "hello-sc" in out.splitlines()

    def test_zkcli_set(self, zookeeper_container):
        container, _, _ = zookeeper_container
        rc, out = zkcli(container, "create", "/sc-set", "v1")
        assert rc == 0, out
        rc, out = zkcli(container, "set", "/sc-set", "v2")
        assert rc == 0, out
        rc, out = zkcli(container, "get", "/sc-set")
        assert rc == 0
        lines = out.splitlines()
        assert "v2" in lines and "v1" not in lines

    def test_zkcli_delete(self, zookeeper_container):
        container, _, _ = zookeeper_container
        rc, out = zkcli(container, "create", "/sc-del", "bye")
        assert rc == 0, out
        rc, out = zkcli(container, "delete", "/sc-del")
        assert rc == 0, out
        rc, _ = zkcli(container, "get", "/sc-del")
        assert rc != 0  # zkCli exits 1 on NoNode (verified on official image)

    def test_ephemeral_gone_after_session_expiry(self, zookeeper_container):
        container, _, _ = zookeeper_container
        # One-shot zkCli exits without an explicit close (verified on the
        # official image), so the ephemeral survives until the negotiated
        # session timeout (30s) expires — poll well past it.
        rc, out = zkcli(container, "create", "-e", "/sc-eph", "temp")
        assert rc == 0, out
        deadline = time.monotonic() + 75
        gone = False
        while time.monotonic() < deadline:
            rc, _ = zkcli(container, "get", "/sc-eph")
            if rc != 0:
                gone = True
                break
            time.sleep(2.0)
        assert gone, "ephemeral node still present 75s after session end"


class TestLifecycle:
    def test_persistence_across_recreate(self, docker_client, zookeeper_image):
        # Snapshot lives in /data, txn log in /datalog — persist both (a fresh
        # /datalog next to an old /data would drop committed txns).
        ts = time.time_ns()
        vol_data = docker_client.volumes.create(name=f"sc-zookeeper-data-{ts}")
        vol_dlog = docker_client.volumes.create(name=f"sc-zookeeper-dlog-{ts}")
        vols = {
            vol_data.name: {"bind": "/data", "mode": "rw"},
            vol_dlog.name: {"bind": "/datalog", "mode": "rw"},
        }
        env = {"ZOO_4LW_COMMANDS_WHITELIST": "*"}
        container = None
        try:
            container, client_port, _ = run_zookeeper(
                docker_client, zookeeper_image, environment=env, volumes=vols)
            assert wait_zk_ready(client_port)
            rc, out = zkcli(container, "create", "/sc-persist", "kept")
            assert rc == 0, out
            cleanup_zk(container)
            container = None

            container, client_port, _ = run_zookeeper(
                docker_client, zookeeper_image, environment=env, volumes=vols)
            assert wait_zk_ready(client_port), "not ready after re-create"
            rc, out = zkcli(container, "get", "/sc-persist")
            assert rc == 0
            assert "kept" in out.splitlines()
        finally:
            cleanup_zk(container, volumes=(vol_data, vol_dlog))

    def test_sigterm_fast_shutdown(self, docker_client, zookeeper_image):
        container, client_port, _ = run_zookeeper(
            docker_client, zookeeper_image,
            environment={"ZOO_4LW_COMMANDS_WHITELIST": "*"},
        )
        try:
            assert wait_zk_ready(client_port)
            t0 = time.monotonic()
            container.stop(timeout=30)  # SIGTERM, SIGKILL only after 30s
            elapsed = time.monotonic() - t0
            state = docker_client.api.inspect_container(container.id)["State"]
            assert state["Running"] is False
            # JVM exits 143 on SIGTERM (verified on the official image);
            # anything else means SIGKILL (137) or a crash.
            assert state["ExitCode"] in (0, 143), \
                f"non-graceful exit: {state['ExitCode']}"
            assert elapsed < 15, f"shutdown took {elapsed:.1f}s (SIGKILL path?)"
        finally:
            cleanup_zk(container)

    def test_server_process_not_root(self, zookeeper_container,
                                     zookeeper_image):
        container, _, _ = zookeeper_container
        # Check PID 1's uid, not the exec uid: the official image starts as
        # root and gosu-drops to zookeeper (1000); ours is USER 10001.
        rc, out = container.exec_run(["grep", "^Uid:", "/proc/1/status"])
        assert rc == 0
        uid = out.decode().split()[1]
        assert uid != "0", "server runs as root"
        expected = "10001" if "-hardened" in zookeeper_image else "1000"
        assert uid == expected, f"pid1 uid {uid}, expected {expected}"
