"""
Deep functional tests for alertmanager (hardened AND vanilla — vanilla is
ground truth).

Run:
    python3 -m pytest test_alertmanager_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/alertmanager:0.33.0-hardened
    python3 -m pytest test_alertmanager_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/alertmanager:0.33.0-vanilla

Sanctioned vanilla-parity deltas are enumerated in ../TESTING.md ("Known
deltas"); user/ownership tests assert per-variant expectations instead of
skipping (delta #1: uid 10001 vs nobody/65534).
"""

import io
import tarfile
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

from conftest import (
    CLUSTER_PORT,
    MINIMAL_CONFIG,
    WEB_PORT,
    alertmanager,
    api_get_json,
    api_request,
    is_vanilla,
    wait_ready,
)
from test_helpers import http_get, image_version, wait_for_tcp


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def post_alert(port: int, alertname: str, extra_labels=None) -> int:
    """POST a single alert to api/v2; returns HTTP status."""
    labels = {"alertname": alertname, "sc_origin": "safecontainers-tests"}
    labels.update(extra_labels or {})
    status, text, _ = api_request(port, "POST", "/api/v2/alerts", body=[{
        "labels": labels,
        "annotations": {"summary": f"functional test alert {alertname}"},
        "startsAt": iso(datetime.now(timezone.utc)),
        "endsAt": iso(datetime.now(timezone.utc) + timedelta(minutes=5)),
    }])
    assert status == 200, f"POST /api/v2/alerts -> {status}: {text}"
    return status


def get_alerts_by_name(port: int, alertname: str):
    """GET api/v2 alerts filtered by alertname."""
    flt = urllib.parse.quote(f'alertname="{alertname}"')
    status, alerts = api_get_json(port, f"/api/v2/alerts?filter={flt}")
    assert status == 200
    return alerts or []


def create_silence(port: int, alertname: str) -> str:
    """Create a silence matching alertname; returns the silence ID."""
    now = datetime.now(timezone.utc)
    status, text, _ = api_request(port, "POST", "/api/v2/silences", body={
        "matchers": [{"name": "alertname", "value": alertname,
                      "isRegex": False, "isEqual": True}],
        "startsAt": iso(now),
        "endsAt": iso(now + timedelta(hours=1)),
        "createdBy": "safecontainers-tests",
        "comment": f"sc functional test silence for {alertname}",
    })
    assert status == 200, f"POST /api/v2/silences -> {status}: {text}"
    import json
    sid = json.loads(text)["silenceID"]
    assert sid
    return sid


class TestStartupAndHealth:
    def test_healthy_endpoint_200(self, am_container):
        _, mapped = am_container
        status, body, _ = http_get(mapped[WEB_PORT], "/-/healthy")
        assert status == 200
        assert "OK" in body

    def test_ready_endpoint_200(self, am_container):
        _, mapped = am_container
        status, body, _ = http_get(mapped[WEB_PORT], "/-/ready")
        assert status == 200
        assert "OK" in body

    def test_starts_with_minimal_mounted_config(self, docker_client, am_image):
        with alertmanager(docker_client, am_image,
                          config_text=MINIMAL_CONFIG) as (_, mapped, _):
            assert wait_ready(mapped[WEB_PORT])
            status, cfg = api_get_json(mapped[WEB_PORT], "/api/v2/status")
            assert status == 200
            assert "sc-minimal-receiver" in cfg["config"]["original"]

    def test_web_ui_serves_index(self, am_container):
        # Exercises the embedded UI assets (compiled Elm; for the hardened
        # image these were built from source in the ui stage).
        _, mapped = am_container
        status, body, headers = http_get(mapped[WEB_PORT], "/")
        assert status == 200
        assert "text/html" in headers.get("Content-Type", "")
        assert "elm" in body.lower() or "alertmanager" in body.lower()


class TestAlertsApi:
    def test_post_alert_and_read_back(self, am_container):
        _, mapped = am_container
        name = f"sc-readback-{time.time_ns()}"
        post_alert(mapped[WEB_PORT], name)
        deadline = time.monotonic() + 15
        found = []
        while time.monotonic() < deadline and not found:
            found = get_alerts_by_name(mapped[WEB_PORT], name)
            if not found:
                time.sleep(0.5)
        assert found, f"alert {name} not returned by GET /api/v2/alerts"
        alert = found[0]
        assert alert["labels"]["alertname"] == name
        assert alert["labels"]["sc_origin"] == "safecontainers-tests"
        assert alert["status"]["state"] in ("active", "unprocessed")

    def test_alert_filter_returns_only_matches(self, am_container):
        _, mapped = am_container
        name_a = f"sc-filter-a-{time.time_ns()}"
        name_b = f"sc-filter-b-{time.time_ns()}"
        post_alert(mapped[WEB_PORT], name_a)
        post_alert(mapped[WEB_PORT], name_b)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if get_alerts_by_name(mapped[WEB_PORT], name_a) \
                    and get_alerts_by_name(mapped[WEB_PORT], name_b):
                break
            time.sleep(0.5)
        only_a = get_alerts_by_name(mapped[WEB_PORT], name_a)
        assert only_a
        assert all(a["labels"]["alertname"] == name_a for a in only_a)


class TestSilences:
    def test_silence_create_and_query(self, am_container):
        _, mapped = am_container
        name = f"sc-silence-{time.time_ns()}"
        sid = create_silence(mapped[WEB_PORT], name)
        status, sil = api_get_json(mapped[WEB_PORT], f"/api/v2/silence/{sid}")
        assert status == 200
        assert sil["id"] == sid
        assert sil["status"]["state"] == "active"
        assert sil["matchers"][0]["value"] == name
        # And it appears in the collection endpoint
        status, all_sil = api_get_json(mapped[WEB_PORT], "/api/v2/silences")
        assert status == 200
        assert any(s["id"] == sid for s in all_sil)

    def test_silenced_alert_is_suppressed(self, am_container):
        _, mapped = am_container
        name = f"sc-suppress-{time.time_ns()}"
        sid = create_silence(mapped[WEB_PORT], name)
        post_alert(mapped[WEB_PORT], name)
        deadline = time.monotonic() + 20
        state, silenced_by = None, []
        while time.monotonic() < deadline:
            found = get_alerts_by_name(mapped[WEB_PORT], name)
            if found:
                state = found[0]["status"]["state"]
                silenced_by = found[0]["status"]["silencedBy"]
                if state == "suppressed":
                    break
            time.sleep(0.5)
        assert state == "suppressed", f"alert state {state}, expected suppressed"
        assert sid in silenced_by

    def test_silence_expire_via_delete(self, am_container):
        _, mapped = am_container
        name = f"sc-expire-{time.time_ns()}"
        sid = create_silence(mapped[WEB_PORT], name)
        status, _, _ = api_request(mapped[WEB_PORT], "DELETE",
                                   f"/api/v2/silence/{sid}")
        assert status == 200
        status, sil = api_get_json(mapped[WEB_PORT], f"/api/v2/silence/{sid}")
        assert status == 200
        assert sil["status"]["state"] == "expired"


class TestConfigAndReload:
    RELOAD_A = "route:\n  receiver: sc-reload-a\nreceivers:\n  - name: sc-reload-a\n"
    RELOAD_B = "route:\n  receiver: sc-reload-b\nreceivers:\n  - name: sc-reload-b\n"

    def test_reload_endpoint_applies_new_config(self, docker_client, am_image):
        # POST /-/reload is always enabled in alertmanager (unlike prometheus,
        # no --web.enable-lifecycle flag exists — httpserver.go registers it
        # unconditionally).
        with alertmanager(docker_client, am_image,
                          config_text=self.RELOAD_A) as (_, mapped, cfg_path):
            assert wait_ready(mapped[WEB_PORT])
            _, cfg = api_get_json(mapped[WEB_PORT], "/api/v2/status")
            assert "sc-reload-a" in cfg["config"]["original"]
            # Rewrite in place (same inode — the bind mount must keep working)
            with open(cfg_path, "w") as f:
                f.write(self.RELOAD_B)
            status, text, _ = api_request(mapped[WEB_PORT], "POST", "/-/reload")
            assert status == 200, f"POST /-/reload -> {status}: {text}"
            _, cfg = api_get_json(mapped[WEB_PORT], "/api/v2/status")
            assert "sc-reload-b" in cfg["config"]["original"]

    def test_bad_config_reload_rejected_keeps_running(self, docker_client, am_image):
        with alertmanager(docker_client, am_image,
                          config_text=self.RELOAD_A) as (_, mapped, cfg_path):
            assert wait_ready(mapped[WEB_PORT])
            with open(cfg_path, "w") as f:
                f.write("route: [this is not : a valid config\n")
            status, _, _ = api_request(mapped[WEB_PORT], "POST", "/-/reload")
            assert status == 500  # http.Error(..., StatusInternalServerError)
            # old config stays active, server keeps serving
            status, _, _ = http_get(mapped[WEB_PORT], "/-/healthy")
            assert status == 200
            _, cfg = api_get_json(mapped[WEB_PORT], "/api/v2/status")
            assert "sc-reload-a" in cfg["config"]["original"]

    def test_amtool_check_config(self, am_container):
        container, _ = am_container
        exit_code, output = container.exec_run(
            ["amtool", "check-config", "/etc/alertmanager/alertmanager.yml"])
        assert exit_code == 0, output.decode(errors="replace")
        assert "SUCCESS" in output.decode(errors="replace")


class TestStatusAndCluster:
    def test_version_in_status(self, am_container, am_image):
        _, mapped = am_container
        status, data = api_get_json(mapped[WEB_PORT], "/api/v2/status")
        assert status == 200
        assert data["versionInfo"]["version"] == image_version(am_image)

    def test_cluster_port_listening_and_ready(self, docker_client, am_image):
        # Default CMD leaves HA clustering on (cluster.listen-address defaults
        # to 0.0.0.0:9094) — mirror of the official image behavior.
        with alertmanager(docker_client, am_image,
                          extra_ports=(CLUSTER_PORT,)) as (_, mapped, _):
            assert wait_ready(mapped[WEB_PORT])
            assert wait_for_tcp(mapped[CLUSTER_PORT], timeout=15), \
                "cluster port 9094 not accepting connections"
            deadline = time.monotonic() + 30
            cluster_status = None
            while time.monotonic() < deadline:
                _, data = api_get_json(mapped[WEB_PORT], "/api/v2/status")
                cluster_status = data["cluster"]["status"]
                if cluster_status == "ready":
                    break
                time.sleep(1)
            assert cluster_status == "ready"

    def test_cluster_disabled_via_flag(self, docker_client, am_image):
        # ENTRYPOINT parity: command= replaces only the CMD flag list on both
        # variants (never repeats the binary name).
        cmd = ["--config.file=/etc/alertmanager/alertmanager.yml",
               "--storage.path=/alertmanager",
               "--cluster.listen-address="]
        with alertmanager(docker_client, am_image, command=cmd) as (_, mapped, _):
            assert wait_ready(mapped[WEB_PORT])
            _, data = api_get_json(mapped[WEB_PORT], "/api/v2/status")
            assert data["cluster"]["status"] == "disabled"


class TestLifecycle:
    def test_graceful_stop_sigterm_exit0(self, docker_client, am_image):
        with alertmanager(docker_client, am_image) as (container, mapped, _):
            assert wait_ready(mapped[WEB_PORT])
            container.stop(timeout=20)
            state = docker_client.api.inspect_container(container.id)["State"]
            assert state["Running"] is False
            assert state["ExitCode"] == 0, f"non-graceful exit: {state['ExitCode']}"

    def test_silence_persists_across_restart(self, docker_client, am_image):
        # SIGTERM snapshots silences to --storage.path (/alertmanager, the
        # image VOLUME) and the restarted process must load them back.
        with alertmanager(docker_client, am_image) as (container, mapped, _):
            assert wait_ready(mapped[WEB_PORT])
            name = f"sc-persist-{time.time_ns()}"
            sid = create_silence(mapped[WEB_PORT], name)
            container.restart(timeout=20)
            container.reload()
            ports = container.attrs["NetworkSettings"]["Ports"]
            new_port = int(ports[f"{WEB_PORT}/tcp"][0]["HostPort"])
            assert wait_ready(new_port), "not ready after restart"
            status, sil = api_get_json(new_port, f"/api/v2/silence/{sid}")
            assert status == 200, f"silence {sid} lost across restart"
            assert sil["status"]["state"] == "active"


class TestUserAndPermissions:
    def test_runs_as_expected_user(self, am_container, am_image, docker_client):
        # Known delta #1 (TESTING.md): hardened runs as uid 10001, the
        # official image as nobody (65534). Asserted per-variant.
        container, _ = am_container
        if is_vanilla(am_image):
            # Official busybox image ships `id`.
            exit_code, output = container.exec_run(["id", "-u"])
            assert exit_code == 0
            assert output.decode().strip() == "65534"
        else:
            # Hardened runtime is distroless — no `id`/shell to exec. Assert the
            # declared user and that no container process runs as root via the
            # host process table (distroless test adaptation:
            # Config.User + docker top), not exec_run(["id","-u"]).
            container.reload()
            assert container.attrs["Config"]["User"] == "10001:10001"
            top = docker_client.api.top(container.id)
            uid_col = top["Titles"].index("UID")
            uids = {row[uid_col] for row in top["Processes"]}
            assert uids and "root" not in uids and "0" not in uids, uids

    def test_data_dir_ownership_and_writability(self, am_container, am_image,
                                                docker_client):
        container, _ = am_container
        if is_vanilla(am_image):
            # Official busybox image ships stat + sh.
            exit_code, output = container.exec_run(["stat", "-c", "%u", "/alertmanager"])
            assert exit_code == 0
            assert output.decode().strip() == "65534"
            exit_code, output = container.exec_run(
                [
                    "sh",
                    "-c",
                    "touch /alertmanager/.sc-write-test && rm /alertmanager/.sc-write-test",
                ]
            )
            assert exit_code == 0, f"data dir not writable: {output.decode(errors='replace')}"
        else:
            # Hardened runtime is distroless — no stat/sh. Ownership is read from
            # the tar header of the docker archive API (no in-container shell);
            # writability is proven functionally by
            # test_silence_persists_across_restart (SIGTERM snapshots silences to
            # /alertmanager and the restart reloads them from the uid-10001 dir).
            bits, _ = docker_client.api.get_archive(container.id, "/alertmanager")
            with tarfile.open(fileobj=io.BytesIO(b"".join(bits))) as tf:
                root = tf.getmembers()[0]
            assert root.name.rstrip("/").endswith("alertmanager")
            assert root.uid == 10001, \
                f"/alertmanager owned by uid {root.uid}, expected 10001"
