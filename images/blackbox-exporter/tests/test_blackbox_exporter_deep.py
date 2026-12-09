"""
Deep functional tests for blackbox_exporter (hardened AND vanilla — vanilla is
ground truth).

Run:
    python3 -m pytest test_blackbox_exporter_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/blackbox-exporter:0.28.0-hardened
    python3 -m pytest test_blackbox_exporter_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/blackbox-exporter:0.28.0-vanilla

All host ports are random (docker-assigned); the nginx probe backend lives on
a private docker network with zero host ports. Sanctioned vanilla-parity
exceptions are enumerated in ../TESTING.md ("Known deltas"); tests gated on
them reference that section in their skip reason.
"""

import time

import pytest
from conftest import (
    TEST_CONFIG,
    blackbox,
    http_post,
    is_vanilla,
    metric_value,
    probe,
    start_blackbox,
    write_config_dir,
)
from test_helpers import cleanup_container, http_get, image_version, wait_for_http


class TestBinaryIdentity:
    def test_version_matches_tag(self, probe_stack, blackbox_image):
        container, _, _ = probe_stack
        exit_code, output = container.exec_run(
            ["/bin/blackbox_exporter", "--version"])
        assert exit_code == 0
        out = output.decode()
        assert f"version {image_version(blackbox_image)} " in out

    def test_runs_as_nonroot_uid_10001(self, probe_stack, blackbox_image,
                                       docker_client):
        if is_vanilla(blackbox_image):
            pytest.skip("sanctioned exception (TESTING.md Known deltas #1): "
                        "official image runs as root (kept for the icmp "
                        "prober's raw sockets); hardened runs as uid 10001")
        # Distroless runtime ships no `id`/shell — assert non-root via the
        # image's declared user and the host process table (docker top), per
        # the distroless-migration test-contract (TESTING.md Known deltas #1).
        container, _, _ = probe_stack
        container.reload()
        assert container.attrs["Config"]["User"] == "10001:10001"
        top = docker_client.api.top(container.id)
        uid_col = top["Titles"].index("UID")
        uids = {row[uid_col] for row in top["Processes"]}
        assert "root" not in uids and "0" not in uids, \
            f"blackbox_exporter process running as root: {uids}"


class TestEndpoints:
    def test_starts_with_mounted_config_healthy(self, probe_stack):
        _, port, _ = probe_stack
        status, body, _ = http_get(port, "/-/healthy")
        assert status == 200
        assert "Healthy" in body

    def test_metrics_build_info_matches_tag(self, probe_stack, blackbox_image):
        _, port, _ = probe_stack
        status, body, _ = http_get(port, "/metrics")
        assert status == 200
        assert "blackbox_exporter_build_info" in body
        assert f'version="{image_version(blackbox_image)}"' in body

    def test_config_endpoint_shows_loaded_modules(self, probe_stack):
        _, port, _ = probe_stack
        status, body, _ = http_get(port, "/config")
        assert status == 200
        assert "http_2xx:" in body
        assert "tcp_connect:" in body


class TestProbes:
    def test_http_2xx_probe_success(self, probe_stack):
        _, port, backend_ip = probe_stack
        status, body = probe(port, f"http://{backend_ip}:80/", "http_2xx")
        assert status == 200
        assert metric_value(body, "probe_success") == 1

    def test_http_2xx_probe_metric_details(self, probe_stack):
        _, port, backend_ip = probe_stack
        status, body = probe(port, f"http://{backend_ip}:80/", "http_2xx")
        assert status == 200
        assert metric_value(body, "probe_http_status_code") == 200
        assert metric_value(body, "probe_duration_seconds") is not None
        assert metric_value(body, "probe_http_version") is not None

    def test_http_probe_closed_port_fails(self, probe_stack):
        # nginx only listens on :80 — :81 is connection-refused
        _, port, backend_ip = probe_stack
        status, body = probe(port, f"http://{backend_ip}:81/", "http_2xx")
        assert status == 200  # the exporter always answers; the PROBE fails
        assert metric_value(body, "probe_success") == 0

    def test_tcp_connect_probe_success(self, probe_stack):
        _, port, backend_ip = probe_stack
        status, body = probe(port, f"{backend_ip}:80", "tcp_connect")
        assert status == 200
        assert metric_value(body, "probe_success") == 1

    def test_tcp_connect_closed_port_fails(self, probe_stack):
        _, port, backend_ip = probe_stack
        status, body = probe(port, f"{backend_ip}:81", "tcp_connect")
        assert status == 200
        assert metric_value(body, "probe_success") == 0

    def test_unknown_module_returns_400(self, probe_stack):
        _, port, backend_ip = probe_stack
        status, body = probe(port, f"http://{backend_ip}:80/",
                             "no_such_module_sc")
        assert status == 400
        assert "Unknown module" in body

    def test_icmp_probe(self, probe_stack):
        pytest.skip("sanctioned exception (TESTING.md Known deltas #2): the "
                    "icmp prober needs raw-socket privileges (CAP_NET_RAW or "
                    "an effective ping_group_range) that the non-root "
                    "hardened container does not hold; skipped on both "
                    "variants")


class TestLifecycle:
    def test_default_shipped_config_starts_healthy(self, docker_client,
                                                   blackbox_image):
        # No mounts, no flags: image CMD points at the shipped example config
        # (/etc/blackbox_exporter/config.yml) on both variants.
        with blackbox(docker_client, blackbox_image) as (_, port):
            assert wait_for_http(port, "/-/healthy", timeout=30,
                                 accept_codes={200})
            status, body, _ = http_get(port, "/config")
            assert status == 200
            assert "http_2xx:" in body  # module from the shipped example

    def test_reload_endpoint_requires_post(self, probe_stack):
        _, port, _ = probe_stack
        status, body, _ = http_get(port, "/-/reload")
        assert status == 405
        assert "POST" in body

    def test_reload_via_post_picks_up_new_module(self, docker_client,
                                                 blackbox_image, tmp_path):
        cfg = write_config_dir(tmp_path, TEST_CONFIG)
        with blackbox(docker_client, blackbox_image,
                      config_dir=cfg) as (_, port):
            assert wait_for_http(port, "/-/healthy", timeout=30,
                                 accept_codes={200})
            _, body, _ = http_get(port, "/config")
            assert "sc_reload_marker" not in body
            (cfg / "blackbox.yml").write_text(
                TEST_CONFIG + "  sc_reload_marker:\n    prober: tcp\n")
            status, _ = http_post(port, "/-/reload")
            assert status == 200
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                _, body, _ = http_get(port, "/config")
                if "sc_reload_marker" in body:
                    return
                time.sleep(0.5)
            pytest.fail("reloaded config never appeared at /config")

    def test_reload_via_sighup_picks_up_new_module(self, docker_client,
                                                   blackbox_image, tmp_path):
        cfg = write_config_dir(tmp_path, TEST_CONFIG)
        with blackbox(docker_client, blackbox_image,
                      config_dir=cfg) as (container, port):
            assert wait_for_http(port, "/-/healthy", timeout=30,
                                 accept_codes={200})
            (cfg / "blackbox.yml").write_text(
                TEST_CONFIG + "  sc_sighup_marker:\n    prober: tcp\n")
            container.kill(signal="SIGHUP")
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                _, body, _ = http_get(port, "/config")
                if "sc_sighup_marker" in body:
                    return
                time.sleep(0.5)
            pytest.fail("SIGHUP-reloaded config never appeared at /config")

    def test_invalid_config_exits_nonzero(self, docker_client, blackbox_image,
                                          tmp_path):
        cfg = write_config_dir(tmp_path, "modules: [unclosed\n  garbage: {{\n")
        container, _ = start_blackbox(docker_client, blackbox_image,
                                      config_dir=cfg)
        try:
            result = container.wait(timeout=30)
            assert result["StatusCode"] != 0, \
                "blackbox_exporter accepted an invalid config"
        finally:
            cleanup_container(container)

    def test_graceful_stop_sigterm_exit0(self, docker_client, blackbox_image,
                                         tmp_path):
        cfg = write_config_dir(tmp_path, TEST_CONFIG)
        with blackbox(docker_client, blackbox_image,
                      config_dir=cfg) as (container, port):
            assert wait_for_http(port, "/-/healthy", timeout=30,
                                 accept_codes={200})
            container.stop(timeout=15)
            state = docker_client.api.inspect_container(container.id)["State"]
            assert state["Running"] is False
            assert state["ExitCode"] == 0, \
                f"non-graceful exit: {state['ExitCode']}"

    def test_restart_keeps_serving(self, docker_client, blackbox_image,
                                   tmp_path):
        cfg = write_config_dir(tmp_path, TEST_CONFIG)
        with blackbox(docker_client, blackbox_image,
                      config_dir=cfg) as (container, port):
            assert wait_for_http(port, "/-/healthy", timeout=30,
                                 accept_codes={200})
            container.restart(timeout=10)
            container.reload()
            new_port = int(container.attrs["NetworkSettings"]["Ports"]
                           ["9115/tcp"][0]["HostPort"])
            assert wait_for_http(new_port, "/-/healthy", timeout=30,
                                 accept_codes={200}), \
                "not serving after restart"
