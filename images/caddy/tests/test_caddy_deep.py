"""
Deep functional tests for caddy (hardened AND vanilla — vanilla is ground truth).

Run:
    python3 -m pytest test_caddy_deep.py -v --image localhost/safecontainers/caddy:2.11.4-hardened
    python3 -m pytest test_caddy_deep.py -v --image localhost/safecontainers/caddy:2.11.4-vanilla

Sanctioned vanilla-parity exceptions are enumerated in ../TESTING.md ("Known
deltas"); tests gated on them reference that section in their skip reason.
"""

import contextlib
import gzip
import json
import time

import pytest
from conftest import (
    ADMIN_PORT,
    HTTP_PORT,
    caddy,
    http_get_raw,
    is_vanilla,
)
from test_helpers import (
    http_get,
    image_version,
    wait_for_http,
)


class TestDefaultConfig:
    def test_default_page_returns_200(self, caddy_container):
        _, mapped = caddy_container
        status, body, _ = http_get(mapped[HTTP_PORT], "/")
        assert status == 200
        assert len(body) > 0

    def test_default_page_is_html(self, caddy_container):
        _, mapped = caddy_container
        status, _, headers = http_get(mapped[HTTP_PORT], "/")
        assert status == 200
        assert "text/html" in headers.get("Content-Type", "")

    def test_server_header_is_caddy(self, caddy_container):
        _, mapped = caddy_container
        _, _, headers = http_get(mapped[HTTP_PORT], "/")
        assert headers.get("Server") == "Caddy"

    def test_admin_api_not_reachable_by_default(self, docker_client, caddy_image):
        # Hardened ships `admin off`; official default binds localhost:2019 only.
        # Either way, :2019 must not be reachable from outside the container.
        with caddy(docker_client, caddy_image, extra_ports=(ADMIN_PORT,)) as (_, mapped):
            assert wait_for_http(mapped[HTTP_PORT], "/", timeout=30, accept_codes={200})
            status, _, _ = http_get(mapped[ADMIN_PORT], "/config/", timeout=3)
            assert status == -1, "admin API unexpectedly reachable externally"


class TestBinaryIdentity:
    def test_caddy_version_matches_tag(self, caddy_container, caddy_image):
        container, _ = caddy_container
        exit_code, output = container.exec_run(["caddy", "version"])
        assert exit_code == 0
        # ours: "v2.11.4"; official: "v2.11.4 h1:..." — compare the first token
        assert output.decode().split()[0] == f"v{image_version(caddy_image)}"

    def test_validate_shipped_config(self, caddy_container):
        container, _ = caddy_container
        exit_code, output = container.exec_run(
            ["caddy", "validate", "--config", "/etc/caddy/Caddyfile",
             "--adapter", "caddyfile"]
        )
        assert exit_code == 0, output.decode(errors="replace")

    def test_runs_as_nonroot_uid_10001(self, caddy_container, caddy_image,
                                       docker_client):
        if is_vanilla(caddy_image):
            pytest.skip("sanctioned exception (TESTING.md Known deltas): official "
                        "image runs as root with setcap'd binary")
        container, _ = caddy_container
        # The distroless runtime has no `id` or shell: check both the image's
        # declared user and the running processes' uids (docker top).
        # TESTING.md Known deltas #1.
        container.reload()
        assert container.attrs["Config"]["User"] == "10001:10001"
        top = docker_client.api.top(container.id)
        uid_col = top["Titles"].index("UID")
        uids = {row[uid_col] for row in top["Processes"]}
        assert "root" not in uids and "0" not in uids, \
            f"caddy process running as root: {uids}"


class TestCustomCaddyfile:
    def test_respond_directive(self, docker_client, caddy_image):
        cf = ':80 {\n\trespond "sc-caddy-respond-ok" 200\n}\n'
        with caddy(docker_client, caddy_image, caddyfile_text=cf) as (_, mapped):
            assert wait_for_http(mapped[HTTP_PORT], "/", timeout=30, accept_codes={200})
            status, body, _ = http_get(mapped[HTTP_PORT], "/")
            assert status == 200
            assert "sc-caddy-respond-ok" in body

    def test_custom_status_code(self, docker_client, caddy_image):
        cf = ':80 {\n\trespond "teapot" 418\n}\n'
        with caddy(docker_client, caddy_image, caddyfile_text=cf) as (_, mapped):
            assert wait_for_http(mapped[HTTP_PORT], "/", timeout=30,
                                 accept_codes={418})
            status, body, _ = http_get_raw(mapped[HTTP_PORT], "/")
            assert status == 418
            assert b"teapot" in body

    def test_multiple_routes(self, docker_client, caddy_image):
        cf = (
            ":80 {\n"
            '\thandle /route-a {\n\t\trespond "route-a-response" 200\n\t}\n'
            '\thandle /route-b {\n\t\trespond "route-b-response" 200\n\t}\n'
            '\thandle {\n\t\trespond "default-route" 200\n\t}\n'
            "}\n"
        )
        with caddy(docker_client, caddy_image, caddyfile_text=cf) as (_, mapped):
            assert wait_for_http(mapped[HTTP_PORT], "/", timeout=30, accept_codes={200})
            for path, expect in [("/route-a", "route-a-response"),
                                 ("/route-b", "route-b-response"),
                                 ("/", "default-route")]:
                status, body, _ = http_get(mapped[HTTP_PORT], path)
                assert status == 200
                assert expect in body

    def test_404_when_no_files(self, docker_client, caddy_image):
        cf = (
            ":80 {\n"
            "\troot * /tmp\n"
            "\tfile_server\n"
            '\thandle /health {\n\t\trespond "ok" 200\n\t}\n'
            "}\n"
        )
        with caddy(docker_client, caddy_image, caddyfile_text=cf) as (_, mapped):
            assert wait_for_http(mapped[HTTP_PORT], "/health", timeout=30,
                                 accept_codes={200})
            status, _, _ = http_get(mapped[HTTP_PORT], "/no-such-path-sc-caddy")
            assert status == 404

    def test_custom_response_header(self, docker_client, caddy_image):
        cf = ':80 {\n\theader X-SC-Test "enabled"\n\trespond "hdr" 200\n}\n'
        with caddy(docker_client, caddy_image, caddyfile_text=cf) as (_, mapped):
            assert wait_for_http(mapped[HTTP_PORT], "/", timeout=30, accept_codes={200})
            _, _, headers = http_get_raw(mapped[HTTP_PORT], "/")
            assert headers.get("x-sc-test") == "enabled"

    def test_redirect_301(self, docker_client, caddy_image):
        cf = (
            ":80 {\n"
            "\tredir /old /new 301\n"
            '\thandle /new {\n\t\trespond "landed" 200\n\t}\n'
            '\thandle {\n\t\trespond "root" 200\n\t}\n'
            "}\n"
        )
        with caddy(docker_client, caddy_image, caddyfile_text=cf) as (_, mapped):
            assert wait_for_http(mapped[HTTP_PORT], "/", timeout=30, accept_codes={200})
            status, _, headers = http_get_raw(mapped[HTTP_PORT], "/old")
            assert status == 301
            assert headers.get("location") == "/new"

    def test_env_var_placeholder(self, docker_client, caddy_image):
        cf = ':80 {\n\trespond "{$SC_GREETING}" 200\n}\n'
        with caddy(docker_client, caddy_image, caddyfile_text=cf,
                   environment={"SC_GREETING": "env-says-hello"}) as (_, mapped):
            assert wait_for_http(mapped[HTTP_PORT], "/", timeout=30, accept_codes={200})
            _, body, _ = http_get(mapped[HTTP_PORT], "/")
            assert "env-says-hello" in body

    def test_gzip_encoding(self, docker_client, caddy_image):
        payload = "sc-caddy-gzip-payload " * 100  # > minimum_length (512B)
        cf = f':80 {{\n\tencode gzip\n\trespond "{payload.strip()}" 200\n}}\n'
        with caddy(docker_client, caddy_image, caddyfile_text=cf) as (_, mapped):
            assert wait_for_http(mapped[HTTP_PORT], "/", timeout=30, accept_codes={200})
            status, body, headers = http_get_raw(
                mapped[HTTP_PORT], "/", headers={"Accept-Encoding": "gzip"})
            assert status == 200
            assert headers.get("content-encoding") == "gzip"
            assert b"sc-caddy-gzip-payload" in gzip.decompress(body)

    def test_static_files_from_mounted_dir(self, docker_client, caddy_image, tmp_path):
        site = tmp_path / "site"
        site.mkdir()
        (site / "hello.txt").write_text("static-file-content-sc-caddy\n")
        site.chmod(0o755)
        (site / "hello.txt").chmod(0o644)
        cf = ":80 {\n\troot * /srv/site\n\tfile_server\n}\n"
        vols = {str(site): {"bind": "/srv/site", "mode": "ro"}}
        with caddy(docker_client, caddy_image, caddyfile_text=cf,
                   volumes=vols) as (_, mapped):
            assert wait_for_http(mapped[HTTP_PORT], "/hello.txt", timeout=30,
                                 accept_codes={200})
            status, body, headers = http_get(mapped[HTTP_PORT], "/hello.txt")
            assert status == 200
            assert "static-file-content-sc-caddy" in body
            assert "text/plain" in headers.get("Content-Type", "")


class TestAdminApi:
    ADMIN_CF = (
        "{\n\tadmin 0.0.0.0:2019\n}\n"
        ':80 {\n\trespond "admin-test-site" 200\n}\n'
    )

    def test_admin_api_enabled_via_mounted_config(self, docker_client, caddy_image):
        with caddy(docker_client, caddy_image, caddyfile_text=self.ADMIN_CF,
                   extra_ports=(ADMIN_PORT,)) as (_, mapped):
            assert wait_for_http(mapped[HTTP_PORT], "/", timeout=30, accept_codes={200})
            status, body, _ = http_get(mapped[ADMIN_PORT], "/config/")
            assert status == 200
            config = json.loads(body)
            assert "apps" in config

    def test_admin_config_reflects_caddyfile(self, docker_client, caddy_image):
        with caddy(docker_client, caddy_image, caddyfile_text=self.ADMIN_CF,
                   extra_ports=(ADMIN_PORT,)) as (_, mapped):
            assert wait_for_http(mapped[HTTP_PORT], "/", timeout=30, accept_codes={200})
            _, body, _ = http_get(mapped[ADMIN_PORT], "/config/apps/http/servers/")
            servers = json.loads(body)
            listens = [addr for srv in servers.values() for addr in srv["listen"]]
            assert ":80" in listens


class TestReverseProxy:
    def test_reverse_proxy_roundtrip(self, docker_client, caddy_image):
        ts = time.time_ns()
        net = docker_client.networks.create(f"sc-caddy-testnet-{ts}")
        backend_cf = ':80 {\n\trespond "backend-says-hi" 200\n}\n'
        proxy_cf = f":80 {{\n\treverse_proxy sc-caddy-test-backend-{ts}:80\n}}\n"
        try:
            # caddy() removes each container and its temp Caddyfile; the stack
            # unwinds proxy first, then backend.
            with contextlib.ExitStack() as stack:
                stack.enter_context(caddy(
                    docker_client, caddy_image, caddyfile_text=backend_cf,
                    network=net.name, name=f"sc-caddy-test-backend-{ts}"))
                _, mapped = stack.enter_context(caddy(
                    docker_client, caddy_image, caddyfile_text=proxy_cf,
                    network=net.name, name=f"sc-caddy-test-proxy-{ts}"))
                assert wait_for_http(mapped[HTTP_PORT], "/", timeout=30,
                                     accept_codes={200}), "proxy chain not ready"
                status, body, headers = http_get(mapped[HTTP_PORT], "/")
                assert status == 200
                assert "backend-says-hi" in body
                # the proxy hop answers as caddy
                assert headers.get("Server") == "Caddy"
        finally:
            net.remove()


class TestJsonConfig:
    def test_json_config_native_adapter(self, docker_client, caddy_image, tmp_path):
        config = {
            "apps": {"http": {"servers": {"srv0": {
                "listen": [":80"],
                "routes": [{"handle": [{
                    "handler": "static_response",
                    "status_code": 200,
                    "body": "json-config-ok",
                }]}],
            }}}}
        }
        cfg = tmp_path / "caddy.json"
        cfg.write_text(json.dumps(config))
        cfg.chmod(0o644)
        vols = {str(cfg): {"bind": "/etc/caddy/caddy.json", "mode": "ro"}}
        # full-command override works identically on hardened and vanilla
        # because both images are CMD-only (no ENTRYPOINT)
        cmd = ["caddy", "run", "--config", "/etc/caddy/caddy.json"]
        with caddy(docker_client, caddy_image, command=cmd,
                   volumes=vols) as (_, mapped):
            assert wait_for_http(mapped[HTTP_PORT], "/", timeout=30, accept_codes={200})
            status, body, _ = http_get(mapped[HTTP_PORT], "/")
            assert status == 200
            assert "json-config-ok" in body


class TestLifecycle:
    def test_graceful_stop_sigterm_exit0(self, docker_client, caddy_image):
        with caddy(docker_client, caddy_image) as (container, mapped):
            assert wait_for_http(mapped[HTTP_PORT], "/", timeout=30, accept_codes={200})
            container.stop(timeout=15)
            state = docker_client.api.inspect_container(container.id)["State"]
            assert state["Running"] is False
            assert state["ExitCode"] == 0, f"non-graceful exit: {state['ExitCode']}"

    def test_restart_keeps_serving(self, docker_client, caddy_image):
        with caddy(docker_client, caddy_image) as (container, mapped):
            assert wait_for_http(mapped[HTTP_PORT], "/", timeout=30, accept_codes={200})
            container.restart(timeout=10)
            container.reload()
            ports = container.attrs["NetworkSettings"]["Ports"]
            new_port = int(ports[f"{HTTP_PORT}/tcp"][0]["HostPort"])
            assert wait_for_http(new_port, "/", timeout=30, accept_codes={200}), \
                "not serving after restart"
