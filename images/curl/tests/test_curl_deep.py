"""
Functional tests for the SafeContainers curl image (non-daemon CLI tool).

All tests are container-exec based (see conftest.py) and must pass on both
the hardened image and the official curlimages/curl (vanilla is ground truth).
No external network access is assumed: HTTP/TLS/proxy targets are local nginx
containers on a private docker network. The single external-net test is
skipped unless SC_CURL_EXTERNAL_NET=1.
"""

import os
import time

import pytest

from conftest import cleanup_container, image_version


# ---------------------------------------------------------------------------
# Binary identity / image contract
# ---------------------------------------------------------------------------

def test_version_matches_image_tag(curl_stack, curl_image):
    """`curl --version` first line reports exactly the version in the tag."""
    expected = image_version(curl_image)
    assert expected, f"cannot parse version from tag {curl_image}"
    code, out = curl_stack.curl("--version")
    assert code == 0
    first = out.splitlines()[0]
    assert first.startswith(f"curl {expected} "), first


def test_version_reports_core_features(curl_stack):
    """Feature parity core set (present in official curlimages/curl too)."""
    code, out = curl_stack.curl("--version")
    assert code == 0
    for feature in ("SSL", "HTTP2", "libz", "brotli", "zstd", "IPv6", "UnixSockets"):
        assert feature in out, f"feature {feature} missing from: {out}"
    # scp/sftp protocols (libssh2), per official build flags
    assert "sftp" in out, out


def test_runs_as_nonroot(curl_stack):
    """Image user is non-root (hardened: 10001, official: curl_user/100)."""
    code, out = curl_stack.sh("id -u")
    assert code == 0
    assert out.strip() != "0"


def test_no_args_exits_2_with_help_hint(docker_client, curl_image):
    """`docker run <image>` with no args behaves like bare `curl`: exit 2 +
    "try curl --help" hint (parity: official wraps curl via entrypoint.sh)."""
    name = f"sc-curl-test-noargs-{time.time_ns()}"
    container = docker_client.containers.run(curl_image, detach=True, name=name)
    try:
        result = container.wait(timeout=30)
        assert result["StatusCode"] == 2
        logs = container.logs().decode("utf-8", errors="replace")
        assert "--help" in logs
    finally:
        cleanup_container(container)


# ---------------------------------------------------------------------------
# Plain HTTP against the private backend
# ---------------------------------------------------------------------------

def test_http_get(curl_stack):
    code, out = curl_stack.curl("-s", "-m", "10", f"http://{curl_stack.backend}/")
    assert code == 0
    assert "BACKEND-ONE" in out


def test_output_file_write(curl_stack):
    """-o writes the response body to a file (as the non-root image user)."""
    code, _ = curl_stack.curl("-s", "-m", "10", "-o", "/tmp/sc-out.html",
                              f"http://{curl_stack.backend}/")
    assert code == 0
    code, out = curl_stack.sh("cat /tmp/sc-out.html")
    assert code == 0
    assert "BACKEND-ONE" in out


def test_fail_flag_on_404_exit_22(curl_stack):
    code, _ = curl_stack.curl("-s", "-m", "10", "--fail",
                              f"http://{curl_stack.backend}/nope")
    assert code == 22


def test_404_without_fail_exit_0(curl_stack):
    code, out = curl_stack.curl("-s", "-m", "10",
                                f"http://{curl_stack.backend}/nope")
    assert code == 0
    assert "404" in out


def test_bad_host_exit_6(curl_stack):
    code, _ = curl_stack.curl("-s", "-m", "10",
                              "http://sc-curl-no-such-host.invalid/")
    assert code == 6


def test_custom_request_header(curl_stack):
    code, out = curl_stack.curl("-s", "-m", "10", "-H", "X-Test: sc-header-42",
                                f"http://{curl_stack.backend}/echo")
    assert code == 0
    assert "sc-header-42" in out


def test_post_data(curl_stack):
    code, out = curl_stack.curl("-s", "-m", "10", "-d", "key=value",
                                f"http://{curl_stack.backend}/post")
    assert code == 0
    assert out.strip() == "POST"


def test_redirect_not_followed_by_default(curl_stack):
    code, out = curl_stack.curl("-s", "-m", "10", "-o", "/dev/null",
                                "-w", "%{http_code}",
                                f"http://{curl_stack.backend}/redir")
    assert code == 0
    assert out.strip() == "302"


def test_redirect_followed_with_L(curl_stack):
    code, out = curl_stack.curl("-s", "-m", "10", "-L",
                                f"http://{curl_stack.backend}/redir")
    assert code == 0
    assert "landed" in out


# ---------------------------------------------------------------------------
# TLS against the private backend (self-signed cert, SAN = backend name)
# ---------------------------------------------------------------------------

def test_https_untrusted_cert_exit_60(curl_stack):
    """Verification is ON by default and rejects the self-signed cert."""
    code, _ = curl_stack.curl("-s", "-m", "10", f"https://{curl_stack.backend}/")
    assert code == 60


def test_https_insecure_flag(curl_stack):
    code, out = curl_stack.curl("-s", "-m", "10", "-k",
                                f"https://{curl_stack.backend}/")
    assert code == 0
    assert "BACKEND-ONE" in out


def test_https_cacert(curl_stack):
    """--cacert with the test CA verifies the chain properly (no -k)."""
    code, out = curl_stack.curl("-s", "-m", "10", "--cacert", "/certs/ca.crt",
                                f"https://{curl_stack.backend}/")
    assert code == 0
    assert "BACKEND-ONE" in out


# ---------------------------------------------------------------------------
# Proxy environment
# ---------------------------------------------------------------------------

def test_proxy_env_honored(curl_stack):
    """With http_proxy set to the second nginx, the response comes from the
    proxy target (distinct marker), not the backend."""
    code, out = curl_stack.curl(
        "-s", "-m", "10", f"http://{curl_stack.backend}/",
        env={"http_proxy": f"http://{curl_stack.proxy}:80"},
    )
    assert code == 0
    assert "PROXY-TWO" in out
    assert "BACKEND-ONE" not in out


# ---------------------------------------------------------------------------
# External network (skipped by default — no external net assumptions)
# ---------------------------------------------------------------------------

@pytest.mark.skipif(
    os.environ.get("SC_CURL_EXTERNAL_NET") != "1",
    reason="external network test; set SC_CURL_EXTERNAL_NET=1 to enable",
)
def test_external_https_get(curl_stack):
    """HTTPS against the public internet using the image's CA bundle."""
    code, out = curl_stack.curl("-s", "-m", "20", "https://example.com/")
    assert code == 0
    assert "Example Domain" in out
