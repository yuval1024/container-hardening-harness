"""
Deep functional tests for the etcd image.

All tests run against BOTH the hardened source build and the official vanilla
image (gcr.io/etcd-development/etcd) — vanilla is ground truth. The single
hardened-only test (non-root uid) is a sanctioned exception documented in
../TESTING.md "Known deltas" (#1): the official image runs as USER 0 on
distroless/static, which has no tools to even inspect /proc from an exec.

etcd is v3-API only (>= 3.5): the v2 HTTP API is gone; etcdctl defaults to
API v3, so no ETCDCTL_API env is set anywhere.
"""

import base64
import threading
import time

import pytest
from conftest import (
    etcdctl,
    etcdctl_json,
    http_json,
    http_post_json,
    is_vanilla,
    run_etcd,
    wait_healthy,
)
from test_helpers import cleanup_container, image_version


def b64(s: str) -> str:
    return base64.b64encode(s.encode()).decode()


def current_revision(container) -> int:
    """Cluster-wide current revision (header is returned even for a miss)."""
    rc, out = etcdctl_json(container, "get", "__no_such_key__")
    assert rc == 0
    return int(out["header"]["revision"])


# ---------------------------------------------------------------------------
# Startup, health and version identity
# ---------------------------------------------------------------------------

def test_single_node_starts_healthy(etcd_container):
    """Single node with --listen/--advertise-client-urls serves /health."""
    _, port = etcd_container
    status, body = http_json(port, "/health")
    assert status == 200
    assert body.get("health") == "true"


def test_version_endpoint_matches_tag(etcd_container, etcd_image):
    """GET /version reports the server version of the image tag under test."""
    _, port = etcd_container
    status, body = http_json(port, "/version")
    assert status == 200
    assert body.get("etcdserver") == image_version(etcd_image)
    assert "etcdcluster" in body


def test_binary_versions_match_tag(etcd_container, etcd_image):
    """etcd --version and etcdctl version report the tag's version."""
    container, _ = etcd_container
    expected = image_version(etcd_image)
    rc, out = container.exec_run(["etcd", "--version"])
    assert rc == 0
    assert f"etcd Version: {expected}" in out.decode()
    rc, text = etcdctl(container, "version")
    assert rc == 0
    assert f"etcdctl version: {expected}" in text


# ---------------------------------------------------------------------------
# Core KV operations (etcdctl ships in the image)
# ---------------------------------------------------------------------------

def test_put_get_roundtrip(etcd_container):
    container, _ = etcd_container
    rc, text = etcdctl(container, "put", "roundtrip", "hello-etcd")
    assert rc == 0 and "OK" in text
    rc, text = etcdctl(container, "get", "roundtrip")
    assert rc == 0
    assert text.splitlines() == ["roundtrip", "hello-etcd"]


def test_delete_key(etcd_container):
    container, _ = etcd_container
    assert etcdctl(container, "put", "delme", "x")[0] == 0
    rc, text = etcdctl(container, "del", "delme")
    assert rc == 0 and text.strip() == "1"  # one key deleted
    rc, text = etcdctl(container, "get", "delme")
    assert rc == 0 and text.strip() == ""  # miss: empty output


def test_prefix_range_query(etcd_container):
    container, _ = etcd_container
    for i in range(3):
        assert etcdctl(container, "put", f"pfx/k{i}", f"v{i}")[0] == 0
    rc, out = etcdctl_json(container, "get", "--prefix", "pfx/")
    assert rc == 0
    kvs = out.get("kvs", [])
    assert len(kvs) == 3
    keys = sorted(base64.b64decode(kv["key"]).decode() for kv in kvs)
    assert keys == ["pfx/k0", "pfx/k1", "pfx/k2"]


def test_watch_fires_on_put(etcd_container):
    """A watch started from the next revision receives the PUT event."""
    container, _ = etcd_container
    next_rev = current_revision(container) + 1
    api = container.client.api
    exec_id = api.exec_create(
        container.id, ["etcdctl", "watch", "wkey", f"--rev={next_rev}"]
    )["Id"]
    stream = api.exec_start(exec_id, stream=True)

    chunks: list[bytes] = []

    def reader() -> None:
        try:
            for chunk in stream:
                chunks.append(chunk)
                if b"wval" in b"".join(chunks):
                    return
        except Exception:
            pass

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    assert etcdctl(container, "put", "wkey", "wval")[0] == 0
    t.join(15)
    data = b"".join(chunks)
    assert b"PUT" in data and b"wkey" in data and b"wval" in data, \
        f"watch did not deliver the PUT event; got: {data!r}"


def test_lease_grant_and_ttl_expiry(etcd_container):
    """A key attached to a short lease disappears when the lease expires."""
    container, _ = etcd_container
    rc, text = etcdctl(container, "lease", "grant", "3")
    assert rc == 0 and "granted with TTL(3s)" in text
    lease_id = text.split()[1]
    assert etcdctl(container, "put", "leased", "ephemeral", f"--lease={lease_id}")[0] == 0
    rc, text = etcdctl(container, "get", "leased")
    assert rc == 0 and "ephemeral" in text
    # lease expiry + revocation is asynchronous; poll with a generous deadline
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        rc, text = etcdctl(container, "get", "leased")
        if rc == 0 and text.strip() == "":
            return
        time.sleep(1)
    pytest.fail(f"leased key still present after lease TTL expiry: {text!r}")


# ---------------------------------------------------------------------------
# Cluster / admin surface
# ---------------------------------------------------------------------------

def test_member_list_single_node(etcd_container):
    container, _ = etcd_container
    rc, out = etcdctl_json(container, "member", "list")
    assert rc == 0
    members = out.get("members", [])
    assert len(members) == 1
    assert members[0]["name"] == "s1"
    assert any("2379" in u for u in members[0]["clientURLs"])


def test_endpoint_status_leader_and_dbsize(etcd_container, etcd_image):
    container, _ = etcd_container
    rc, out = etcdctl_json(container, "endpoint", "status")
    assert rc == 0
    status = out[0]["Status"]
    assert status["version"] == image_version(etcd_image)
    assert int(status["dbSize"]) > 0
    # single node: the sole member is the leader
    assert int(status["leader"]) == int(status["header"]["member_id"])


def test_txn_compare_and_swap_success(etcd_container):
    """v3 txn via the gRPC gateway: compare value EQUAL -> success branch."""
    container, port = etcd_container
    assert etcdctl(container, "put", "cas", "aaa")[0] == 0
    status, body = http_post_json(port, "/v3/kv/txn", {
        "compare": [{"key": b64("cas"), "target": "VALUE",
                     "value": b64("aaa"), "result": "EQUAL"}],
        "success": [{"requestPut": {"key": b64("cas"), "value": b64("bbb")}}],
        "failure": [{"requestPut": {"key": b64("cas"), "value": b64("ccc")}}],
    })
    assert status == 200
    assert body.get("succeeded") is True
    rc, text = etcdctl(container, "get", "cas")
    assert rc == 0 and text.splitlines()[1] == "bbb"


def test_txn_compare_and_swap_failure_branch(etcd_container):
    """v3 txn: compare mismatch -> failure branch applies (proto3 omits false)."""
    container, port = etcd_container
    assert etcdctl(container, "put", "cas2", "aaa")[0] == 0
    status, body = http_post_json(port, "/v3/kv/txn", {
        "compare": [{"key": b64("cas2"), "target": "VALUE",
                     "value": b64("zzz"), "result": "EQUAL"}],
        "success": [{"requestPut": {"key": b64("cas2"), "value": b64("bbb")}}],
        "failure": [{"requestPut": {"key": b64("cas2"), "value": b64("ccc")}}],
    })
    assert status == 200
    assert body.get("succeeded", False) is False
    rc, text = etcdctl(container, "get", "cas2")
    assert rc == 0 and text.splitlines()[1] == "ccc"


def test_snapshot_save_and_status(etcd_container):
    """etcdctl snapshot save produces a snapshot etcdutl can validate."""
    container, _ = etcd_container
    path = f"/tmp/sc-test-snap-{time.time_ns()}.db"
    rc, text = etcdctl(container, "snapshot", "save", path)
    assert rc == 0, f"snapshot save failed: {text}"
    rc, out = container.exec_run(["etcdutl", "snapshot", "status", path, "-w", "json"])
    assert rc == 0, f"etcdutl snapshot status failed: {out.decode()}"
    import json
    st = json.loads(out.decode())
    assert int(st["revision"]) >= 1
    assert int(st["totalKey"]) >= 1
    assert int(st["totalSize"]) > 0


# ---------------------------------------------------------------------------
# Lifecycle: persistence, default CMD, graceful shutdown
# ---------------------------------------------------------------------------

def test_persistence_across_restart(docker_client, etcd_image):
    """Data written before a graceful stop survives in a fresh container
    reusing the same data-dir volume."""
    volume = docker_client.volumes.create(name=f"sc-etcd-test-vol-{time.time_ns()}")
    vols = {volume.name: {"bind": "/var/lib/etcd", "mode": "rw"}}
    c1 = c2 = None
    try:
        c1, p1 = run_etcd(docker_client, etcd_image, volumes=vols)
        assert wait_healthy(p1), "first container did not become healthy"
        assert etcdctl(c1, "put", "persist", "survives-restart")[0] == 0
        c1.stop(timeout=10)
        c1.remove()
        c1 = None
        c2, p2 = run_etcd(docker_client, etcd_image, volumes=vols)
        assert wait_healthy(p2), "restarted container did not become healthy"
        rc, text = etcdctl(c2, "get", "persist")
        assert rc == 0
        assert text.splitlines() == ["persist", "survives-restart"]
    finally:
        cleanup_container(c1)
        cleanup_container(c2, volume=volume)


def test_default_cmd_starts(docker_client, etcd_image):
    """The shipped default CMD (bare etcd, localhost listeners, default data
    dir under WORKDIR /var/lib/etcd) starts and serves in-container clients.
    On hardened this also proves uid 10001 can write the default data dir."""
    container, _ = run_etcd(docker_client, etcd_image, command=None)
    try:
        deadline = time.monotonic() + 30
        rc, text = 1, ""
        while time.monotonic() < deadline:
            rc, text = etcdctl(container, "put", "defaultcmd", "up")
            if rc == 0:
                break
            time.sleep(1)
        assert rc == 0, f"etcd (default CMD) never became ready: {text}"
        rc, text = etcdctl(container, "get", "defaultcmd")
        assert rc == 0 and "up" in text
    finally:
        cleanup_container(container)


def test_sigterm_graceful_shutdown(docker_client, etcd_image):
    """SIGTERM (docker stop) shuts etcd down gracefully with exit code 0."""
    container, port = run_etcd(docker_client, etcd_image)
    try:
        assert wait_healthy(port), "etcd did not become healthy"
        container.stop(timeout=10)
        container.reload()
        state = container.attrs["State"]
        assert state["Status"] == "exited"
        assert state["ExitCode"] == 0, \
            f"expected graceful exit 0, got {state['ExitCode']}"
    finally:
        cleanup_container(container)


# ---------------------------------------------------------------------------
# Hardened-only (sanctioned exception — TESTING.md "Known deltas" #1)
# ---------------------------------------------------------------------------

def test_runs_as_nonroot_uid(etcd_container, etcd_image, docker_client):
    """Hardened image runs etcd as uid 10001. Official image runs as USER 0
    (distroless/static) — skip on vanilla. The hardened runtime is ALSO
    distroless now (no grep/shell to read /proc/1/status via exec), so non-root
    is asserted via the image's declared Config.User AND the host process table
    (docker top), per the distroless-migration test-contract (TESTING.md known
    delta #1)."""
    if is_vanilla(etcd_image):
        pytest.skip("official image runs as root by design (TESTING.md known delta #1)")
    container, _ = etcd_container
    container.reload()
    assert container.attrs["Config"]["User"] == "10001:10001", \
        f"Config.User = {container.attrs['Config']['User']!r}"
    top = docker_client.api.top(container.id)
    uid_col = top["Titles"].index("UID")
    uids = {row[uid_col] for row in top["Processes"]}
    assert "root" not in uids and "0" not in uids, \
        f"etcd process running as root: {uids}"
