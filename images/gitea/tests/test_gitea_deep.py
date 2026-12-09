"""
Deep functional tests for the Gitea image (hardened AND vanilla).

Run:
    python3 -m pytest test_gitea_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/gitea:1.26.4-hardened

Every test runs on both variants; the process-user test asserts the
per-variant expected identity (hardened: gitea PID 1 uid 10001; vanilla ROOT
variant: s6-svscan PID 1 uid 0, gitea uid 1000 — sanctioned delta, see
../TESTING.md "Known deltas").
"""

import time

import docker.errors
import pytest

from conftest import (
    ADMIN_PASS,
    ADMIN_USER,
    api,
    cleanup,
    gitea_cli,
    http_get,
    image_version,
    is_vanilla,
    run_git_helper,
    start_gitea,
)


# ---------------------------------------------------------------------------
# First run / web UI / health / version
# ---------------------------------------------------------------------------

class TestFirstRunAndWeb:
    def test_first_run_env_config_install_locked(self, gitea):
        """INSTALL_LOCK=true + GITEA__ env config boots straight to a working
        instance — no install wizard."""
        _c, port, _n = gitea
        status, body, _ = http_get(port, "/")
        assert status == 200
        # the install wizard form posts db_type; a configured instance must not
        assert 'name="db_type"' not in body

    def test_web_ui_root_200(self, gitea):
        _c, port, _n = gitea
        status, body, headers = http_get(port, "/")
        assert status == 200
        assert "Gitea" in body

    def test_healthz_endpoint(self, gitea):
        _c, port, _n = gitea
        status, body, _ = http_get(port, "/api/healthz")
        assert status == 200
        assert "pass" in body

    def test_api_version_matches_tag(self, gitea, gitea_image):
        _c, port, _n = gitea
        expected = image_version(gitea_image)
        status, body = api(port, "/version")
        assert status == 200
        assert body["version"] == expected

    def test_cli_version_matches_tag(self, gitea, gitea_image):
        container, _p, _n = gitea
        expected = image_version(gitea_image)
        code, out = gitea_cli(container, gitea_image, ["--version"])
        assert code == 0
        assert f"version {expected} " in out.lower()
        # both variants are built with the same TAGS set
        assert "sqlite" in out

    def test_config_env_http_port_override(self, docker_client, gitea_image):
        """GITEA__server__HTTP_PORT env moves the listener (environment-to-ini
        path works identically on both variants)."""
        container = None
        try:
            container, port = start_gitea(
                docker_client, gitea_image,
                environment={"GITEA__server__HTTP_PORT": "3123"},
                http_port=3123,
            )
            status, _, _ = http_get(port, "/api/healthz")
            assert status == 200
        finally:
            cleanup(container)


# ---------------------------------------------------------------------------
# Admin CLI / API / git over http
# ---------------------------------------------------------------------------

class TestGitService:
    def test_admin_user_create_cli(self, gitea, gitea_image, admin):
        """`gitea admin user create` works in-container (admin fixture already
        created one user; create a second here and assert the CLI output)."""
        container, _p, _n = gitea
        code, out = gitea_cli(container, gitea_image, [
            "admin", "user", "create", "--username", "cliuser2",
            "--password", "sc-gitea-Passw0rd2", "--email", "cli2@example.com",
            "--must-change-password=false",
        ])
        assert code == 0, out
        assert "successfully created" in out

    def test_repo_create_via_api(self, gitea, admin, repo):
        """POST /api/v1/user/repos (repo fixture asserted 201) + GET it back."""
        _c, port, _n = gitea
        status, body = api(port, f"/repos/{ADMIN_USER}/{repo}", auth=admin)
        assert status == 200
        assert body["name"] == repo
        assert body["owner"]["login"] == ADMIN_USER

    def test_git_clone_over_http(self, docker_client, gitea, gitea_net, admin,
                                 repo):
        """git clone over http from a helper container on the private network
        (no host ports involved in the git path)."""
        _c, _p, name = gitea
        out = run_git_helper(
            docker_client, gitea_net.name,
            f"git clone http://{ADMIN_USER}:{ADMIN_PASS}@{name}:3000/"
            f"{ADMIN_USER}/{repo}.git /tmp/r && test -f /tmp/r/README.md "
            f"&& echo CLONE_OK",
        )
        assert "CLONE_OK" in out

    def test_git_push_over_http(self, docker_client, gitea, gitea_net, admin,
                                repo):
        """git push over http from the helper container; verify the pushed
        file through the API afterwards."""
        _c, port, name = gitea
        url = (f"http://{ADMIN_USER}:{ADMIN_PASS}@{name}:3000/"
               f"{ADMIN_USER}/{repo}.git")
        out = run_git_helper(
            docker_client, gitea_net.name,
            f"git clone {url} /tmp/r && cd /tmp/r"
            f" && git config user.email push@example.com"
            f" && git config user.name sc-push"
            f" && echo sc-pushed-content > pushed.txt"
            f" && git add pushed.txt && git commit -q -m 'sc push test'"
            f" && git push -q origin HEAD && echo PUSH_OK",
        )
        assert "PUSH_OK" in out
        status, body = api(port, f"/repos/{ADMIN_USER}/{repo}/contents/pushed.txt",
                           auth=(ADMIN_USER, ADMIN_PASS))
        assert status == 200
        import base64
        assert base64.b64decode(body["content"]).decode().strip() == \
            "sc-pushed-content"

    def test_sha256_repo_create_and_clone(self, docker_client, gitea,
                                          gitea_net, admin):
        """SHA-256 object-format repos need git >= 2.42 in the image (gitea
        feature-gates on the git binary). The official image ships a modern
        alpine git; the hardened image ships a pinned from-source git — this
        test proves the capability parity on both variants."""
        _c, port, name = gitea
        status, body = api(port, "/user/repos", method="POST",
                           body={"name": "sha256repo", "auto_init": True,
                                 "object_format_name": "sha256"}, auth=admin)
        assert status == 201, f"sha256 repo create failed ({status}): {body}"
        assert body.get("object_format_name") == "sha256"
        out = run_git_helper(
            docker_client, gitea_net.name,
            f"git clone http://{ADMIN_USER}:{ADMIN_PASS}@{name}:3000/"
            f"{ADMIN_USER}/sha256repo.git /tmp/rs && cd /tmp/rs"
            f" && git rev-parse HEAD | tr -d '\\n' | wc -c",
        )
        # sha256 commit hashes are 64 hex chars (sha1 would be 40)
        assert out.strip().endswith("64"), out

    def test_git_clone_private_repo_bad_credentials_rejected(
            self, docker_client, gitea, gitea_net, admin, repo):
        """The fixture repo is PRIVATE, so wrong credentials must fail the
        clone (a public repo would be anonymously readable)."""
        with pytest.raises(docker.errors.ContainerError):
            run_git_helper(
                docker_client, gitea_net.name,
                "export GIT_TERMINAL_PROMPT=0 && "
                f"git clone http://{ADMIN_USER}:wrong-password@{gitea[2]}:3000/"
                f"{ADMIN_USER}/{repo}.git /tmp/r2",
            )


# ---------------------------------------------------------------------------
# Lifecycle: persistence, SIGTERM, process identity
# ---------------------------------------------------------------------------

class TestLifecycle:
    def test_persistence_across_container_recreate(self, docker_client,
                                                   gitea_image):
        """User+repo survive a full container replacement with a named volume
        on /data (stronger than stop/start of the same container)."""
        ts = time.time_ns()
        vol = docker_client.volumes.create(f"sc-gitea-test-vol-{ts}")
        c1 = c2 = None
        try:
            c1, port1 = start_gitea(
                docker_client, gitea_image,
                name=f"sc-gitea-test-persist1-{ts}",
                volumes={vol.name: {"bind": "/data", "mode": "rw"}},
            )
            code, out = gitea_cli(c1, gitea_image, [
                "admin", "user", "create", "--username", ADMIN_USER,
                "--password", ADMIN_PASS, "--email", "persist@example.com",
                "--admin", "--must-change-password=false",
            ])
            assert code == 0, out
            status, _ = api(port1, "/user/repos", method="POST",
                            body={"name": "persistrepo", "auto_init": True},
                            auth=(ADMIN_USER, ADMIN_PASS))
            assert status == 201
            c1.stop(timeout=30)
            c1.remove(v=False)  # keep the named volume
            c1 = None

            c2, port2 = start_gitea(
                docker_client, gitea_image,
                name=f"sc-gitea-test-persist2-{ts}",
                volumes={vol.name: {"bind": "/data", "mode": "rw"}},
            )
            status, body = api(port2, f"/repos/{ADMIN_USER}/persistrepo",
                               auth=(ADMIN_USER, ADMIN_PASS))
            assert status == 200
            assert body["name"] == "persistrepo"
        finally:
            cleanup(c1)
            cleanup(c2)
            try:
                vol.remove(force=True)
            except Exception:
                pass

    def test_sigterm_graceful_shutdown(self, docker_client, gitea_image):
        """docker stop (SIGTERM) shuts down cleanly with exit code 0 well
        inside the timeout."""
        container = None
        try:
            container, port = start_gitea(docker_client, gitea_image,
                                          name=f"sc-gitea-test-term-{time.time_ns()}")
            t0 = time.monotonic()
            container.stop(timeout=30)
            elapsed = time.monotonic() - t0
            container.reload()
            assert container.attrs["State"]["ExitCode"] == 0
            assert elapsed < 30, f"stop took {elapsed:.1f}s (SIGKILL fallback?)"
        finally:
            cleanup(container)

    def test_server_process_user(self, gitea, gitea_image):
        """Per-variant process identity (sanctioned delta, TESTING.md):
        hardened = gitea PID 1 as uid 10001; vanilla ROOT variant = s6-svscan
        PID 1 as root, gitea server as uid 1000 (git)."""
        container, _p, _n = gitea
        code, out = container.exec_run(
            ["sh", "-c", "cat /proc/1/comm; grep ^Uid: /proc/1/status"])
        assert code == 0
        text = out.decode()
        if is_vanilla(gitea_image):
            assert "s6-svscan" in text
            assert "Uid:\t0" in text
            code, out = container.exec_run(
                ["sh", "-c",
                 "for p in /proc/[0-9]*; do"
                 " [ \"$(cat $p/comm 2>/dev/null)\" = gitea ]"
                 " && grep ^Uid: $p/status; done; true"])
            assert "Uid:\t1000" in out.decode()
        else:
            assert "gitea" in text
            assert "Uid:\t10001" in text
