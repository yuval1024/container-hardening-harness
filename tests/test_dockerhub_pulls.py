"""``tools/dockerhub_pulls.py``: snapshot mode and API mode with a mocked opener.

No test here opens a network connection: the autouse fixture replaces ``urlopen`` with
a function that fails the test.
"""

from __future__ import annotations

import csv
import io
import json
import urllib.error

import dockerhub_pulls
import pytest
from helpers import REPO_ROOT

SNAPSHOT = REPO_ROOT / "data" / "dockerhub-pulls-2026-01.csv"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("test tried to open a network connection")

    monkeypatch.setattr(dockerhub_pulls.urllib.request, "urlopen", refuse)


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeHub:
    """Stands in for ``urllib.request.urlopen``; replays queued answers per URL."""

    def __init__(self, answers: dict[str, list]):
        self.answers = answers
        self.requests: list = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        repository = request.full_url.split("/v2/repositories/")[1].rstrip("/")
        answer = self.answers[repository].pop(0)
        if isinstance(answer, Exception):
            raise answer
        return FakeResponse(json.dumps(answer).encode())


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://hub.docker.com/", code, "error", {}, io.BytesIO(b""))


# ---------------------------------------------------------------------------
# Reference handling
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ref, expected", [
    ("nginx", "library/nginx"),
    ("nginx:1.28.3", "library/nginx"),
    ("library/nginx", "library/nginx"),
    ("prom/prometheus:v3.13.0", "prom/prometheus"),
    ("docker.io/prom/node-exporter", "prom/node-exporter"),
    ("docker.io/nginx", "library/nginx"),
    ("valkey/valkey@sha256:" + "a" * 64, "valkey/valkey"),
    ("gcr.io/etcd-development/etcd:v3.6.13", None),
    ("localhost:5000/demo:1", None),
    ("a/b/c", None),
    ("bad name", None),
])
def test_normalise(ref, expected):
    assert dockerhub_pulls.normalise(ref) == expected


def test_catalog_refs_reads_the_generated_catalog(tmp_path):
    catalog_file = tmp_path / "catalog.yaml"
    catalog_file.write_text(
        "images:\n"
        "  - name: demo\n"
        "    versions:\n"
        "      - branch: \"1.2\"\n"
        "        upstream_image: prom/demo:v1.2.3\n"
        "      - branch: \"1.1\"\n"
        "        upstream_image: \"1demo:1.1.0\"\n"
        "      - branch: \"1.0\"\n"
        "        upstream_image: null\n")
    assert dockerhub_pulls.catalog_refs(catalog_file) == ["prom/demo:v1.2.3", "1demo:1.1.0"]


def test_catalog_refs_of_the_repository_catalog_are_all_resolvable_or_foreign():
    refs = dockerhub_pulls.catalog_refs(REPO_ROOT / "catalog.yaml")
    assert refs
    for ref in refs:
        repository = dockerhub_pulls.normalise(ref)
        assert repository is not None or "." in ref.split("/")[0], ref


# ---------------------------------------------------------------------------
# Snapshot mode
# ---------------------------------------------------------------------------

def test_snapshot_file_is_a_ranked_top_1000():
    with SNAPSHOT.open(newline="") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == ["rank", "repository", "pull_count"]
    body = rows[1:]
    assert len(body) == 1000
    assert [int(r[0]) for r in body] == list(range(1, 1001))
    pulls = [int(r[2]) for r in body]
    assert pulls == sorted(pulls, reverse=True)
    assert len({r[1] for r in body}) == 1000
    assert all(r[1].count("/") == 1 for r in body)


def test_snapshot_mode_answers_offline(capsys):
    code = dockerhub_pulls.main(["--snapshot", str(SNAPSHOT), "nginx", "prom/prometheus",
                                 "coredns/coredns:1.14.4", "nginx:1.28.3"])
    assert code == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split() == ["repository", "rank", "pull_count"]
    assert lines[1].split() == ["library/nginx", "3", "12756770091"]
    assert lines[2].split() == ["prom/prometheus", "-", "not", "in", "snapshot"]
    assert lines[3].split() == ["coredns/coredns", "122", "326608685"]
    assert len(lines) == 4  # the duplicate nginx reference is listed once


def test_snapshot_mode_with_catalog_skips_other_registries(capsys):
    code = dockerhub_pulls.main(["--snapshot", str(SNAPSHOT), "--catalog"])
    assert code == 0
    captured = capsys.readouterr()
    assert captured.out.splitlines()[0].split() == ["repository", "rank", "pull_count"]
    for line in captured.err.splitlines():
        assert line.startswith("skipped ") and line.endswith("not a Docker Hub repository")


def test_no_repository_is_a_usage_error():
    with pytest.raises(SystemExit):
        dockerhub_pulls.main([])


# ---------------------------------------------------------------------------
# API mode (mocked)
# ---------------------------------------------------------------------------

def test_fetch_sends_one_identified_request():
    hub = FakeHub({"library/nginx": [{"name": "nginx", "pull_count": 123}]})
    pulls = dockerhub_pulls.fetch_pull_count("library/nginx", opener=hub, sleep=lambda s: None)
    assert pulls == 123
    assert len(hub.requests) == 1
    request = hub.requests[0]
    assert request.full_url == "https://hub.docker.com/v2/repositories/library/nginx/"
    assert request.get_header("User-agent").startswith("safecontainers-tools")
    assert request.get_method() == "GET"


def test_fetch_retries_once_on_a_server_error():
    pauses: list[float] = []
    hub = FakeHub({"prom/demo": [http_error(503), {"pull_count": 7}]})
    assert dockerhub_pulls.fetch_pull_count("prom/demo", opener=hub, sleep=pauses.append) == 7
    assert len(hub.requests) == 2
    assert pauses == [dockerhub_pulls.RETRY_PAUSE]


def test_fetch_gives_up_after_one_retry():
    hub = FakeHub({"prom/demo": [http_error(429), http_error(429), {"pull_count": 7}]})
    with pytest.raises(dockerhub_pulls.LookupFailed, match="HTTP 429"):
        dockerhub_pulls.fetch_pull_count("prom/demo", opener=hub, sleep=lambda s: None)
    assert len(hub.requests) == 2


def test_fetch_does_not_retry_not_found_or_client_errors():
    hub = FakeHub({"a/missing": [http_error(404)], "a/forbidden": [http_error(403)]})
    with pytest.raises(dockerhub_pulls.LookupFailed, match="not found"):
        dockerhub_pulls.fetch_pull_count("a/missing", opener=hub, sleep=lambda s: None)
    with pytest.raises(dockerhub_pulls.LookupFailed, match="HTTP 403"):
        dockerhub_pulls.fetch_pull_count("a/forbidden", opener=hub, sleep=lambda s: None)
    assert len(hub.requests) == 2


def test_fetch_retries_a_network_error_and_rejects_a_bad_body():
    hub = FakeHub({"a/flaky": [urllib.error.URLError("reset"), {"pull_count": 5}],
                   "a/odd": [{"detail": "no count here"}]})
    assert dockerhub_pulls.fetch_pull_count("a/flaky", opener=hub, sleep=lambda s: None) == 5
    with pytest.raises(dockerhub_pulls.LookupFailed, match="unexpected API response"):
        dockerhub_pulls.fetch_pull_count("a/odd", opener=hub, sleep=lambda s: None)


def test_live_rows_are_sequential_and_rate_limited():
    pauses: list[float] = []
    hub = FakeHub({"library/nginx": [{"pull_count": 10}], "a/missing": [http_error(404)],
                   "library/nats": [{"pull_count": 30}]})
    rows, ok = dockerhub_pulls.live_rows(["library/nginx", "a/missing", "library/nats"],
                                         opener=hub, sleep=pauses.append)
    assert rows == [("library/nginx", "10"), ("a/missing", "error: not found on Docker Hub"),
                    ("library/nats", "30")]
    assert ok is False
    assert pauses == [dockerhub_pulls.MIN_INTERVAL, dockerhub_pulls.MIN_INTERVAL]
    assert dockerhub_pulls.MIN_INTERVAL >= 1.0
    assert [r.full_url.split("/repositories/")[1] for r in hub.requests] == [
        "library/nginx/", "a/missing/", "library/nats/"]


def test_main_live_mode_prints_a_table(monkeypatch, capsys):
    pauses: list[float] = []
    hub = FakeHub({"library/nginx": [{"pull_count": 10}], "prom/prometheus": [{"pull_count": 20}]})
    monkeypatch.setattr(dockerhub_pulls.urllib.request, "urlopen", hub)
    monkeypatch.setattr(dockerhub_pulls.time, "sleep", pauses.append)
    assert dockerhub_pulls.main(["nginx", "prom/prometheus:v3.13.0"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split() for line in lines] == [
        ["repository", "pull_count"], ["library/nginx", "10"], ["prom/prometheus", "20"]]
    assert len(hub.requests) == 2 and pauses == [dockerhub_pulls.MIN_INTERVAL]


def test_main_live_mode_exits_1_when_a_lookup_fails(monkeypatch, capsys):
    hub = FakeHub({"a/missing": [http_error(404)]})
    monkeypatch.setattr(dockerhub_pulls.urllib.request, "urlopen", hub)
    monkeypatch.setattr(dockerhub_pulls.time, "sleep", lambda s: None)
    assert dockerhub_pulls.main(["a/missing"]) == 1
    assert "error: not found on Docker Hub" in capsys.readouterr().out
