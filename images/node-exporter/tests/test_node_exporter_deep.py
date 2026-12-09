"""
Deep functional tests for node_exporter (hardened AND vanilla — vanilla is
ground truth).

Run:
    python3 -m pytest test_node_exporter_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/node-exporter:1.11.1-hardened
    python3 -m pytest test_node_exporter_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/node-exporter:1.11.1-vanilla

All host ports are random (docker-assigned). node_exporter reads the
CONTAINER's /proc and /sys here — deliberately no host mounts (TESTING.md).
Sanctioned vanilla-parity exceptions are enumerated in ../TESTING.md
("Known deltas"); tests gated on them reference that section.
"""


from conftest import (
    METRICS_PORT,
    fetch_metrics,
    is_vanilla,
    metric_lines,
    node_exporter,
    scrape_success_collectors,
    start_node_exporter,
    wait_for_metrics,
)
from test_helpers import cleanup_container, image_version

MP = f"{METRICS_PORT}/tcp"


class TestBinaryIdentity:
    def test_version_flag_matches_tag(self, default_container, node_exporter_image):
        container, _ = default_container
        # exec-form works on both variants (binary at /bin/node_exporter)
        exit_code, output = container.exec_run(["/bin/node_exporter", "--version"])
        assert exit_code == 0
        assert f"version {image_version(node_exporter_image)} " in output.decode()

    def test_build_info_version_matches_tag(self, default_container,
                                            node_exporter_image):
        _, mapped = default_container
        body = fetch_metrics(mapped[MP])
        lines = metric_lines(body, "node_exporter_build_info")
        assert lines, "node_exporter_build_info metric missing"
        assert f'version="{image_version(node_exporter_image)}"' in lines[0]

    def test_runs_as_nonroot(self, default_container, node_exporter_image,
                             docker_client):
        """Server process (PID 1) is non-root on BOTH variants: hardened
        uid 10001, official busybox image runs as nobody (65534).

        The vanilla busybox image ships `grep` + /proc, so its PID-1 uid is
        read directly from /proc/1/status. The hardened runtime is distroless
        (no grep/shell), so per the distroless-migration test-contract
        (TESTING.md Known deltas) non-root is asserted via the image's declared
        user (`Config.User == "10001:10001"`) AND the host process table
        (`docker top`, UID column not root/0)."""
        container, _ = default_container
        if is_vanilla(node_exporter_image):
            exit_code, output = container.exec_run(
                ["grep", "^Uid:", "/proc/1/status"])
            assert exit_code == 0
            uid = int(output.decode().split()[1])
            assert uid != 0, "node_exporter must not run as root"
            assert uid == 65534
            return
        container.reload()
        assert container.attrs["Config"]["User"] == "10001:10001"
        top = docker_client.api.top(container.id)
        uid_col = top["Titles"].index("UID")
        uids = {row[uid_col] for row in top["Processes"]}
        assert "root" not in uids and "0" not in uids, \
            f"node_exporter process running as root: {uids}"


class TestEndpoints:
    def test_metrics_returns_node_metrics(self, default_container):
        _, mapped = default_container
        body = fetch_metrics(mapped[MP])
        # container-view /proc & /sys: cpu + meminfo always present
        assert metric_lines(body, "node_cpu_seconds_total")
        assert metric_lines(body, "node_memory_MemTotal_bytes")
        assert "cpu" in scrape_success_collectors(body)

    def test_landing_page_200(self, default_container):
        _, mapped = default_container
        from test_helpers import http_get
        status, body, _ = http_get(mapped[MP], "/")
        assert status == 200
        assert "Node Exporter" in body

    def test_custom_telemetry_path(self, docker_client, node_exporter_image):
        with node_exporter(
                docker_client, node_exporter_image,
                command=["--web.telemetry-path=/custom-metrics"]) as (_, mapped):
            assert wait_for_metrics(mapped[MP], path="/custom-metrics")
            body = fetch_metrics(mapped[MP], path="/custom-metrics")
            assert metric_lines(body, "node_exporter_build_info")


class TestCollectorFlags:
    def test_disable_defaults_only_cpu(self, docker_client, node_exporter_image):
        """--collector.disable-defaults --collector.cpu -> ONLY the cpu
        collector runs (node_scrape_collector_success lists exactly cpu)."""
        with node_exporter(
                docker_client, node_exporter_image,
                command=["--collector.disable-defaults",
                         "--collector.cpu"]) as (_, mapped):
            assert wait_for_metrics(mapped[MP])
            body = fetch_metrics(mapped[MP])
            assert scrape_success_collectors(body) == {"cpu"}
            assert metric_lines(body, "node_cpu_seconds_total")
            assert not metric_lines(body, "node_memory_MemTotal_bytes")

    def test_disable_single_collector(self, docker_client, node_exporter_image):
        with node_exporter(
                docker_client, node_exporter_image,
                command=["--no-collector.netdev"]) as (_, mapped):
            assert wait_for_metrics(mapped[MP])
            collectors = scrape_success_collectors(fetch_metrics(mapped[MP]))
            assert "netdev" not in collectors
            assert "cpu" in collectors  # defaults otherwise untouched

    def test_textfile_collector_reads_mounted_prom_file(
            self, docker_client, node_exporter_image, tmp_path):
        """textfile collector picks up a mounted .prom file. The mount target
        is the image's shipped textfile-collector skeleton directory
        (/var/lib/node_exporter/textfile_collector, chown 10001 — a
        builder-staged skeleton on the hardened distroless runtime); on vanilla
        the same path is simply created by the bind mount."""
        textfile_dir = "/var/lib/node_exporter/textfile_collector"
        tdir = tmp_path / "textfile"
        tdir.mkdir()
        tdir.chmod(0o755)  # non-root container user must traverse
        prom = tdir / "sc_test.prom"
        prom.write_text(
            "# HELP sc_textfile_test_metric SafeContainers textfile probe\n"
            "# TYPE sc_textfile_test_metric gauge\n"
            'sc_textfile_test_metric{source="sc-test"} 42\n')
        prom.chmod(0o644)
        with node_exporter(
                docker_client, node_exporter_image,
                command=[f"--collector.textfile.directory={textfile_dir}"],
                volumes={str(tdir): {"bind": textfile_dir,
                                     "mode": "ro"}}) as (_, mapped):
            assert wait_for_metrics(mapped[MP])
            body = fetch_metrics(mapped[MP])
            lines = metric_lines(body, "sc_textfile_test_metric")
            assert lines and lines[0].endswith(" 42")
            errors = metric_lines(body, "node_textfile_scrape_error")
            assert errors and errors[0].endswith(" 0")


class TestWebFlags:
    def test_web_listen_address_honored(self, docker_client, node_exporter_image):
        with node_exporter(
                docker_client, node_exporter_image,
                command=["--web.listen-address=:9101"],
                ports=(9101,)) as (_, mapped):
            assert wait_for_metrics(mapped["9101/tcp"]), \
                "metrics not served on the custom listen address"
            body = fetch_metrics(mapped["9101/tcp"])
            assert metric_lines(body, "node_exporter_build_info")


class TestLifecycle:
    def test_graceful_sigterm_stop(self, docker_client, node_exporter_image):
        """docker stop (SIGTERM) terminates promptly — not SIGKILLed.
        Exit code is 2 on BOTH variants (verified against the official image):
        node_exporter installs no SIGTERM handler, and as PID 1 the Go
        runtime cannot re-raise the default-action signal onto init, so
        dieFromSignal falls through to exit(2). See TESTING.md."""
        container, mapped = start_node_exporter(docker_client,
                                                node_exporter_image)
        try:
            assert wait_for_metrics(mapped[MP])
            container.stop(timeout=10)  # SIGKILL after 10s would give 137
            state = docker_client.api.inspect_container(container.id)["State"]
            assert state["Running"] is False
            assert state["ExitCode"] == 2, \
                f"unexpected exit code {state['ExitCode']} (137 = SIGKILL)"
        finally:
            cleanup_container(container)

    def test_invalid_flag_exits_nonzero(self, docker_client, node_exporter_image):
        container, _ = start_node_exporter(
            docker_client, node_exporter_image,
            command=["--no-such-flag-safecontainers"])
        try:
            result = container.wait(timeout=30)
            assert result["StatusCode"] != 0, \
                "node_exporter accepted an unknown flag"
        finally:
            cleanup_container(container)

    def test_restart_keeps_serving(self, docker_client, node_exporter_image):
        with node_exporter(docker_client,
                           node_exporter_image) as (container, mapped):
            assert wait_for_metrics(mapped[MP])
            container.restart(timeout=10)
            container.reload()
            new_port = int(
                container.attrs["NetworkSettings"]["Ports"][MP][0]["HostPort"])
            assert wait_for_metrics(new_port), "not serving after restart"
