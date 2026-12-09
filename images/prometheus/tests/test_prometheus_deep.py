"""
Prometheus functional tests — run against BOTH the source-built (hardened) and
the vanilla (official prom/prometheus) image via --image; vanilla is ground
truth for expected behavior.

Covers: readiness/health endpoints, buildinfo/version identity, self-scrape
(query API, targets API), recording rules, flag overrides, config reload
(lifecycle endpoint + SIGHUP), TSDB persistence across restart on a named
volume, SIGTERM graceful shutdown with clean restart, invalid-config failure,
non-root process, promtool, default shipped config.
"""

import time
import urllib.error
import urllib.request

from conftest import (
    api_get,
    is_vanilla,
    prometheus,
    query_scalar_values,
    remove_with_volumes,
    rewrite_config,
    start_prometheus,
    wait_for_query,
    wait_ready,
    write_config_dir,
)
from test_helpers import http_get, image_version, run_query


def http_post(port, path, timeout=10):
    """POST with empty body; returns (status, body)."""
    req = urllib.request.Request(
        f"http://localhost:{port}{path}", data=b"", method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace") if e.fp else ""


def wait_for_config_marker(port, marker, timeout=30):
    """Poll /api/v1/status/config until the reload marker value appears."""
    deadline = time.monotonic() + timeout
    yaml_text = ""
    while time.monotonic() < deadline:
        try:
            yaml_text = api_get(port, "/api/v1/status/config")["yaml"]
            if f'sc_reload_marker: "{marker}"' in yaml_text \
                    or f"sc_reload_marker: {marker}" in yaml_text:
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


# ---------------------------------------------------------------------------
# Endpoints + identity (module-scoped main container)
# ---------------------------------------------------------------------------

class TestEndpointsAndIdentity:
    def test_healthy_and_ready_endpoints(self, main_prom):
        _, port, _ = main_prom
        status, body, _ = http_get(port, "/-/healthy")
        assert status == 200 and "Healthy" in body
        status, body, _ = http_get(port, "/-/ready")
        assert status == 200 and "Ready" in body

    def test_buildinfo_version_matches_tag(self, main_prom, prometheus_image):
        _, port, _ = main_prom
        info = api_get(port, "/api/v1/status/buildinfo")
        assert info["version"] == image_version(prometheus_image)
        # Hardened is built from the exact tag commit — same revision as the
        # official binary; both variants must report a full 40-char sha.
        assert len(info["revision"]) == 40

    def test_metrics_endpoint_has_build_info(self, main_prom, prometheus_image):
        _, port, _ = main_prom
        status, body, _ = http_get(port, "/metrics")
        assert status == 200
        ver = image_version(prometheus_image)
        line = next(
            (ln for ln in body.splitlines()
             if ln.startswith("prometheus_build_info{")), None)
        assert line is not None, "prometheus_build_info metric missing"
        assert f'version="{ver}"' in line

    def test_cli_version_flag(self, main_prom, prometheus_image):
        container, _, _ = main_prom
        code, out = run_query(container, ["/bin/prometheus", "--version"])
        assert code == 0
        assert f"version {image_version(prometheus_image)}" in out

    def test_web_ui_served(self, main_prom):
        """The embedded web UI (builtinassets) responds on the root path."""
        _, port, _ = main_prom
        status, body, _ = http_get(port, "/query")
        # 3.x UI: /query is the main page (root 302s to it). Accept either.
        if status != 200:
            status, body, _ = http_get(port, "/")
        assert status == 200
        assert "<html" in body.lower()


# ---------------------------------------------------------------------------
# Scraping + PromQL (module-scoped main container; 1s scrape interval)
# ---------------------------------------------------------------------------

class TestScrapeAndQuery:
    def test_query_api_scalar(self, main_prom):
        _, port, _ = main_prom
        data = api_get(port, "/api/v1/query?query=1%2B1")
        assert data["resultType"] == "scalar"
        assert float(data["result"][1]) == 2.0

    def test_self_scrape_up(self, main_prom):
        _, port, _ = main_prom
        values = wait_for_query(
            port, 'up{job="prometheus"}',
            lambda vals: vals and vals[0] == 1.0, timeout=30)
        assert values and values[0] == 1.0, f"up != 1 after 30s: {values}"

    def test_targets_api_shows_self_target_up(self, main_prom):
        _, port, _ = main_prom
        deadline = time.monotonic() + 30
        target = None
        while time.monotonic() < deadline:
            targets = api_get(port, "/api/v1/targets")["activeTargets"]
            target = next(
                (t for t in targets
                 if t["labels"].get("job") == "prometheus"), None)
            if target and target["health"] == "up":
                break
            time.sleep(0.5)
        assert target is not None, "self target not in activeTargets"
        assert target["health"] == "up"
        assert target["scrapeUrl"].endswith("/metrics")

    def test_recording_rule_evaluates(self, main_prom):
        _, port, _ = main_prom
        # Rule group is loaded ...
        groups = api_get(port, "/api/v1/rules")["groups"]
        names = [g["name"] for g in groups]
        assert "sc_test_rules" in names, f"rule group missing: {names}"
        # ... and the recorded series materializes with the right value.
        values = wait_for_query(
            port, 'job:up:sum{job="prometheus"}',
            lambda vals: vals and vals[0] == 1.0, timeout=30)
        assert values and values[0] == 1.0, \
            f"recording rule did not evaluate: {values}"

    def test_flags_api_shows_override(self, main_prom):
        _, port, _ = main_prom
        flags = api_get(port, "/api/v1/status/flags")
        assert flags["web.max-connections"] == "256"
        assert flags["web.enable-lifecycle"] == "true"

    def test_status_config_shows_mounted_config(self, main_prom):
        _, port, _ = main_prom
        yaml_text = api_get(port, "/api/v1/status/config")["yaml"]
        assert "sc_reload_marker" in yaml_text
        assert "job_name: prometheus" in yaml_text


# ---------------------------------------------------------------------------
# Config reload (own containers — they mutate the mounted config)
# ---------------------------------------------------------------------------

class TestReload:
    def test_reload_via_lifecycle_endpoint(self, docker_client,
                                           prometheus_image, tmp_path):
        cfg = write_config_dir(tmp_path, marker="lifecycle-v1")
        with prometheus(docker_client, prometheus_image, config_dir=cfg,
                        extra_flags=("--web.enable-lifecycle",)) as (c, port):
            assert wait_ready(port)
            assert wait_for_config_marker(port, "lifecycle-v1")
            rewrite_config(cfg, "lifecycle-v2")
            status, body = http_post(port, "/-/reload")
            assert status == 200, f"/-/reload -> {status}: {body}"
            assert wait_for_config_marker(port, "lifecycle-v2"), \
                "config not reloaded via /-/reload"

    def test_reload_via_sighup(self, docker_client, prometheus_image,
                               tmp_path):
        cfg = write_config_dir(tmp_path, marker="sighup-v1")
        with prometheus(docker_client, prometheus_image,
                        config_dir=cfg) as (c, port):
            assert wait_ready(port)
            assert wait_for_config_marker(port, "sighup-v1")
            rewrite_config(cfg, "sighup-v2")
            c.kill(signal="SIGHUP")
            assert wait_for_config_marker(port, "sighup-v2"), \
                "config not reloaded via SIGHUP"
            c.reload()
            assert c.status == "running", "SIGHUP must not kill the server"


# ---------------------------------------------------------------------------
# TSDB lifecycle: persistence, graceful shutdown, crash-free restart
# ---------------------------------------------------------------------------

class TestTsdbLifecycle:
    def test_tsdb_persists_across_restart_with_volume(self, docker_client,
                                                      prometheus_image,
                                                      tmp_path):
        cfg = write_config_dir(tmp_path, marker="persist")
        vol = docker_client.volumes.create(
            name=f"sc-prometheus-test-vol-{time.time_ns()}")
        c1 = c2 = None
        try:
            c1, port1 = start_prometheus(
                docker_client, prometheus_image, config_dir=cfg,
                volume=vol.name)
            assert wait_ready(port1)
            values = wait_for_query(
                port1, 'up{job="prometheus"}',
                lambda vals: vals and vals[0] == 1.0, timeout=30)
            assert values, "no samples before restart"
            t0 = time.time()
            time.sleep(2)  # a couple more scrapes past t0
            remove_with_volumes(c1)  # clean stop (SIGTERM) + remove container
            c1 = None

            c2, port2 = start_prometheus(
                docker_client, prometheus_image, config_dir=cfg,
                volume=vol.name)
            assert wait_ready(port2)
            # Instant query at t0 (pre-restart timestamp): only data persisted
            # in the TSDB (WAL replay) can answer it.
            vals_at_t0 = query_scalar_values(
                port2, 'up{job="prometheus"}', at_time=t0)
            assert vals_at_t0 and vals_at_t0[0] == 1.0, \
                f"pre-restart samples lost: {vals_at_t0}"
        finally:
            remove_with_volumes(c1)
            remove_with_volumes(c2)
            try:
                vol.remove(force=True)
            except Exception:
                pass

    def test_sigterm_graceful_shutdown_clean_restart(self, docker_client,
                                                     prometheus_image,
                                                     tmp_path):
        cfg = write_config_dir(tmp_path, marker="sigterm")
        vol = docker_client.volumes.create(
            name=f"sc-prometheus-test-vol-{time.time_ns()}")
        c1 = c2 = None
        try:
            c1, port1 = start_prometheus(
                docker_client, prometheus_image, config_dir=cfg,
                volume=vol.name)
            assert wait_ready(port1)
            wait_for_query(port1, "up", lambda v: bool(v), timeout=30)

            c1.stop(timeout=30)  # SIGTERM, escalates to SIGKILL only after 30s
            c1.reload()
            assert c1.attrs["State"]["ExitCode"] == 0, \
                f"SIGTERM exit code {c1.attrs['State']['ExitCode']}"
            logs1 = c1.logs().decode(errors="replace")
            assert "See you next time!" in logs1, \
                "clean-shutdown goodbye message missing"
            c1.remove(v=True, force=True)
            c1 = None

            c2, port2 = start_prometheus(
                docker_client, prometheus_image, config_dir=cfg,
                volume=vol.name)
            assert wait_ready(port2)
            logs2 = c2.logs().decode(errors="replace").lower()
            # A clean prior shutdown must not leave crash-recovery traces.
            for marker in ("corrupt", "unclean", "found and deleted"):
                assert marker not in logs2, \
                    f"crash-recovery marker {marker!r} in restart logs"
        finally:
            remove_with_volumes(c1)
            remove_with_volumes(c2)
            try:
                vol.remove(force=True)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Failure modes + process identity + tooling
# ---------------------------------------------------------------------------

class TestProcessAndTooling:
    def test_invalid_config_exits_nonzero(self, docker_client,
                                          prometheus_image, tmp_path):
        cfg = write_config_dir(
            tmp_path, rules=None,
            config_text="global:\n  scrape_interval: not-a-duration\n")
        container, _ = start_prometheus(
            docker_client, prometheus_image, config_dir=cfg)
        try:
            result = container.wait(timeout=30)
            assert result["StatusCode"] != 0, \
                "prometheus started despite invalid config"
            logs = container.logs().decode(errors="replace")
            assert "not-a-duration" in logs or "Error loading config" in logs
        finally:
            remove_with_volumes(container)

    def test_runs_as_nonroot(self, main_prom, prometheus_image, docker_client):
        """PID 1 must be non-root on BOTH variants. Vanilla (busybox) keeps its
        authoritative /proc/1/status grep (uid 65534, nobody). The hardened
        runtime is distroless — no grep/shell — so non-root is asserted via the
        image's declared Config.User AND the host process table (docker top),
        per the distroless-migration test-contract (TESTING.md Known deltas #1)."""
        container, _, _ = main_prom
        if is_vanilla(prometheus_image):
            code, out = run_query(container, ["grep", "Uid:", "/proc/1/status"])
            assert code == 0, f"cannot read /proc/1/status: {out}"
            uid = int(out.split()[1])
            assert uid != 0, "prometheus is running as root"
            assert uid == 65534, f"uid {uid} != expected 65534 (busybox nobody)"
            return
        container.reload()
        assert container.attrs["Config"]["User"] == "10001:10001", \
            f"Config.User = {container.attrs['Config']['User']!r}"
        top = docker_client.api.top(container.id)
        uid_col = top["Titles"].index("UID")
        uids = {row[uid_col] for row in top["Processes"]}
        assert "root" not in uids and "0" not in uids, \
            f"prometheus process running as root: {uids}"

    def test_promtool_check_config(self, main_prom):
        """Both images ship /bin/promtool; it validates the mounted config
        (including the referenced rules.yml)."""
        container, _, _ = main_prom
        code, out = run_query(
            container,
            ["/bin/promtool", "check", "config",
             "/etc/prometheus/prometheus.yml"])
        assert code == 0, f"promtool check config failed: {out}"
        assert "SUCCESS" in out

    def test_default_shipped_config_starts(self, docker_client,
                                           prometheus_image):
        """No mounts, default CMD: the shipped example config (scrapes itself
        at 15s) must start and serve the APIs."""
        with prometheus(docker_client, prometheus_image) as (c, port):
            assert wait_ready(port)
            yaml_text = api_get(port, "/api/v1/status/config")["yaml"]
            assert "prometheus" in yaml_text  # the self-scrape job
            flags = api_get(port, "/api/v1/status/flags")
            assert flags["config.file"] == "/etc/prometheus/prometheus.yml"
            assert flags["storage.tsdb.path"] == "/prometheus"
