"""
Deep functional tests for traefik (hardened AND vanilla — vanilla is ground truth).

Run:
    python3 -m pytest test_traefik_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/traefik:3.7.6-hardened
    python3 -m pytest test_traefik_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/traefik:3.7.6-vanilla

Routing tests drive a private docker network with traefik/whoami backends —
zero host ports except traefik's randomly mapped entrypoints.

Sanctioned vanilla-parity exceptions are enumerated in ../TESTING.md ("Known
deltas"); tests gated on them reference that section in their skip reason.
"""

import base64
import json

import pytest
from conftest import (
    API_PORT,
    BASICAUTH_PASSWORD,
    BASICAUTH_USER,
    WEB_PORT,
    http_get_raw,
    is_vanilla,
    traefik,
)
from test_helpers import (
    image_version,
    wait_for_http,
)


class TestBinaryIdentity:
    def test_version_matches_tag(self, api_container, traefik_image):
        container, _ = api_container
        exit_code, output = container.exec_run(["traefik", "version"])
        assert exit_code == 0
        version_lines = [ln for ln in output.decode().splitlines()
                         if ln.startswith("Version:")]
        assert version_lines, output.decode()
        assert version_lines[0].split()[-1] == image_version(traefik_image)

    def test_entrypoint_forwards_subcommand(self, docker_client, traefik_image):
        # A valid traefik subcommand passed as the container command runs as
        # `traefik <cmd>` — identical output on hardened and vanilla. On hardened
        # (distroless) ENTRYPOINT is the traefik binary directly (no shell
        # wrapper); traefik's own CLI handles the subcommand (TESTING.md Known
        # deltas #5).
        output = docker_client.containers.run(
            traefik_image, command=["version"], remove=True)
        assert f"Version:      {image_version(traefik_image)}" in output.decode()

    def test_runs_as_nonroot_uid_10001(self, api_container, traefik_image,
                                       docker_client):
        if is_vanilla(traefik_image):
            pytest.skip("sanctioned exception (TESTING.md Known deltas): "
                        "official image runs as root")
        # Hardened runtime is distroless — no `id`/shell to exec. Assert the
        # configured user and verify via the host docker API that no container
        # process runs as root (distroless test adaptation: Config.User + docker top).
        container, _ = api_container
        container.reload()
        assert container.attrs["Config"]["User"] == "10001:10001"
        top = docker_client.api.top(container.id)
        uid_col = top["Titles"].index("UID")
        uids = {proc[uid_col] for proc in top["Processes"]}
        assert uids and "root" not in uids and "0" not in uids, uids


class TestDefaultRun:
    def test_default_entrypoint_serves_404(self, docker_client, traefik_image):
        # With no configuration traefik creates a default entrypoint on :80;
        # unmatched requests get 404.
        with traefik(docker_client, traefik_image) as (_, mapped):
            assert wait_for_http(mapped[WEB_PORT], "/", timeout=30,
                                 accept_codes={404})
            status, _, _ = http_get_raw(mapped[WEB_PORT], "/")
            assert status == 404

    def test_api_not_exposed_by_default(self, docker_client, traefik_image):
        with traefik(docker_client, traefik_image,
                     extra_ports=(API_PORT,)) as (_, mapped):
            assert wait_for_http(mapped[WEB_PORT], "/", timeout=30,
                                 accept_codes={404})
            status, _, _ = http_get_raw(mapped[API_PORT], "/api/version",
                                        timeout=3)
            assert status == -1, "API unexpectedly reachable without --api.insecure"


class TestApiInsecure:
    def test_dashboard_served(self, api_container):
        _, mapped = api_container
        status, body, headers = http_get_raw(mapped[API_PORT], "/dashboard/")
        assert status == 200
        assert b"<!doctype html" in body.lower() or b"<html" in body.lower()

    def test_api_version_endpoint(self, api_container, traefik_image):
        _, mapped = api_container
        status, body, _ = http_get_raw(mapped[API_PORT], "/api/version")
        assert status == 200
        data = json.loads(body)
        assert data["Version"] == image_version(traefik_image)

    def test_api_entrypoints_default(self, api_container):
        _, mapped = api_container
        status, body, _ = http_get_raw(mapped[API_PORT], "/api/entrypoints")
        assert status == 200
        entrypoints = {ep["name"]: ep["address"] for ep in json.loads(body)}
        # default entrypoint http :80 + auto-created traefik :8080 (api.insecure)
        assert entrypoints.get("http") == ":80"
        assert entrypoints.get("traefik") == ":8080"

    def test_ping_endpoint(self, api_container):
        _, mapped = api_container
        status, body, _ = http_get_raw(mapped[API_PORT], "/ping")
        assert status == 200
        assert body.strip() == b"OK"


class TestFileProviderRouting:
    def test_host_rule_routes_to_whoami(self, routing_stack):
        _, mapped = routing_stack
        status, body, _ = http_get_raw(mapped[WEB_PORT], "/",
                                       headers={"Host": "whoami.sc.test"})
        assert status == 200
        assert b"Hostname:" in body

    def test_unknown_host_returns_404(self, routing_stack):
        _, mapped = routing_stack
        status, _, _ = http_get_raw(mapped[WEB_PORT], "/",
                                    headers={"Host": "unknown.sc.test"})
        assert status == 404

    def test_stripprefix_middleware(self, routing_stack):
        _, mapped = routing_stack
        # Note: path must avoid whoami's special endpoints (/echo is its
        # websocket handler and answers 400 to a plain GET)
        status, body, _ = http_get_raw(mapped[WEB_PORT], "/svc/probe")
        assert status == 200
        # whoami echoes the request line it received — /svc must be stripped
        assert b"GET /probe HTTP/1.1" in body

    def test_headers_middleware_custom_response_header(self, routing_stack):
        _, mapped = routing_stack
        status, _, headers = http_get_raw(mapped[WEB_PORT], "/hdr")
        assert status == 200
        assert headers.get("x-sc-test") == "enabled"

    def test_basicauth_middleware_rejects_without_credentials(self, routing_stack):
        _, mapped = routing_stack
        status, _, headers = http_get_raw(mapped[WEB_PORT], "/auth")
        assert status == 401
        assert "basic" in headers.get("www-authenticate", "").lower()

    def test_basicauth_middleware_accepts_credentials(self, routing_stack):
        _, mapped = routing_stack
        token = base64.b64encode(
            f"{BASICAUTH_USER}:{BASICAUTH_PASSWORD}".encode()).decode()
        status, body, _ = http_get_raw(
            mapped[WEB_PORT], "/auth",
            headers={"Authorization": f"Basic {token}"})
        assert status == 200
        assert b"Hostname:" in body

    def test_redirectregex_middleware(self, routing_stack):
        _, mapped = routing_stack
        status, _, headers = http_get_raw(mapped[WEB_PORT], "/old/page")
        assert status == 301
        assert "/new/page" in headers.get("location", "")

    def test_load_balancing_round_robin(self, routing_stack):
        _, mapped = routing_stack
        hostnames = set()
        for _ in range(10):
            status, body, _ = http_get_raw(mapped[WEB_PORT], "/",
                                           headers={"Host": "whoami.sc.test"})
            assert status == 200
            for line in body.decode().splitlines():
                if line.startswith("Hostname:"):
                    hostnames.add(line.split(":", 1)[1].strip())
        assert len(hostnames) == 2, f"expected 2 backends, saw {hostnames}"

    def test_api_lists_file_provider_routers(self, routing_stack):
        _, mapped = routing_stack
        status, body, _ = http_get_raw(mapped[API_PORT], "/api/http/routers")
        assert status == 200
        names = {r["name"] for r in json.loads(body)}
        for expected in ("r-host@file", "r-strip@file", "r-auth@file"):
            assert expected in names, f"{expected} missing from {names}"


class TestConfigFile:
    STATIC_CONFIG = (
        "entryPoints:\n"
        "  web:\n"
        '    address: ":80"\n'
        "api:\n"
        "  insecure: true\n"
        "ping: {}\n"
        "log:\n"
        "  level: INFO\n"
    )

    def test_static_config_file_default_location(self, docker_client,
                                                 traefik_image):
        # No command args: traefik must pick up /etc/traefik/traefik.yml —
        # same default config location on hardened and official images.
        with traefik(docker_client, traefik_image,
                     config_files={"/etc/traefik/traefik.yml":
                                   self.STATIC_CONFIG},
                     extra_ports=(API_PORT,)) as (_, mapped):
            assert wait_for_http(mapped[API_PORT], "/ping", timeout=30,
                                 accept_codes={200})
            status, body, _ = http_get_raw(mapped[API_PORT],
                                           "/api/entrypoints")
            assert status == 200
            entrypoints = {ep["name"]: ep["address"] for ep in json.loads(body)}
            assert entrypoints.get("web") == ":80"


class TestLifecycle:
    def test_graceful_stop_sigterm_exit0(self, docker_client, traefik_image):
        with traefik(docker_client, traefik_image) as (container, mapped):
            assert wait_for_http(mapped[WEB_PORT], "/", timeout=30,
                                 accept_codes={404})
            container.stop(timeout=15)
            state = docker_client.api.inspect_container(container.id)["State"]
            assert state["Running"] is False
            assert state["ExitCode"] == 0, f"non-graceful exit: {state['ExitCode']}"

    def test_restart_keeps_serving(self, docker_client, traefik_image):
        with traefik(docker_client, traefik_image) as (container, mapped):
            assert wait_for_http(mapped[WEB_PORT], "/", timeout=30,
                                 accept_codes={404})
            container.restart(timeout=10)
            container.reload()
            ports = container.attrs["NetworkSettings"]["Ports"]
            new_port = int(ports[f"{WEB_PORT}/tcp"][0]["HostPort"])
            assert wait_for_http(new_port, "/", timeout=30,
                                 accept_codes={404}), "not serving after restart"
