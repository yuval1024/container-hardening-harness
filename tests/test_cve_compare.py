"""Unit tests for the pure functions of ``tools/cve_compare.py`` (no docker, no Trivy).

Fixtures under ``tests/fixtures/cve_compare/``:

* ``trivy/*.json`` - real ``trivy image --format json`` reports, trimmed to a few findings;
* ``out/<image>/<version>/summary.json`` - real ``summary.json`` files of a run, in the
  layout of the tool's ``--out`` directory: two plain entries (haproxy, coredns), one whose
  upstream Go binary was scanned after extraction (telegraf) and one failed entry
  (blackbox-exporter, kept from a first attempt whose build failed).
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess

import cve_compare
import pytest
from helpers import FIXTURES

TRIVY = FIXTURES / "cve_compare" / "trivy"
OUT = FIXTURES / "cve_compare" / "out"


def report(name: str) -> dict:
    return json.loads((TRIVY / name).read_text())


def summary(image: str, version: str) -> dict:
    return json.loads((OUT / image / version / "summary.json").read_text())


# ---------------------------------------------------------------------------
# Finding extraction and counts
# ---------------------------------------------------------------------------

def test_findings_flatten_one_row_per_vulnerability_and_package():
    rows = cve_compare.findings(report("haproxy-3.2.5.hardened.json"))
    assert len(rows) == 7
    assert set(rows[0]) == {"id", "pkg", "installed", "fixed", "severity", "status", "class",
                            "type", "target"}
    assert {r["class"] for r in rows} == {"os-pkgs"}
    assert {r["type"] for r in rows} == {"debian"}
    critical = [r for r in rows if r["severity"] == "CRITICAL"]
    assert [r["id"] for r in critical] == ["CVE-2023-45853"]
    assert critical[0]["fixed"] == ""  # a missing FixedVersion becomes an empty string


def test_findings_of_an_empty_or_clean_report():
    assert cve_compare.findings({}) == []
    assert cve_compare.findings({"Results": None}) == []
    assert cve_compare.findings({"Results": [{"Target": "x", "Class": "os-pkgs"}]}) == []


def test_summary_counts_os_image():
    rows = cve_compare.findings(report("haproxy-3.2.5.hardened.json"))
    assert cve_compare.summarise_findings(rows) == {
        "all": 7, "high_critical": 4, "critical": 1, "high": 3,
        "os_high_critical": 4, "lang_high_critical": 0,
        "unique_high_critical_ids": 4, "fixable_high_critical": 1,
    }
    vanilla = cve_compare.findings(report("haproxy-3.2.5.vanilla.json"))
    assert cve_compare.summarise_findings(vanilla)["fixable_high_critical"] == 2


def test_summary_splits_os_and_application_findings():
    rows = cve_compare.findings(report("coredns-1.14.4.hardened.json"))
    counts = cve_compare.summarise_findings(rows)
    assert counts["all"] == 2
    assert counts["high_critical"] == 1
    assert counts["os_high_critical"] == 0
    assert counts["lang_high_critical"] == 1


def test_unique_ids_count_a_cve_once_across_packages():
    rows = [
        {"id": "CVE-1", "severity": "HIGH", "class": "os-pkgs", "fixed": "1.1"},
        {"id": "CVE-1", "severity": "HIGH", "class": "os-pkgs", "fixed": ""},
        {"id": "CVE-2", "severity": "CRITICAL", "class": "lang-pkgs", "fixed": ""},
        {"id": "CVE-3", "severity": "LOW", "class": "os-pkgs", "fixed": "2.0"},
    ]
    counts = cve_compare.summarise_findings(rows)
    assert counts["high_critical"] == 3
    assert counts["unique_high_critical_ids"] == 2
    assert counts["fixable_high_critical"] == 1
    assert (counts["os_high_critical"], counts["lang_high_critical"]) == (2, 1)


def test_os_package_count_and_go_binary_targets():
    coredns = report("coredns-1.14.4.hardened.json")
    assert cve_compare.os_package_count(coredns) == 3  # the gobinary packages are not counted
    assert cve_compare.go_binary_targets(coredns) == ["coredns"]
    haproxy = report("haproxy-3.2.5.hardened.json")
    assert cve_compare.os_package_count(haproxy) == 3
    assert cve_compare.go_binary_targets(haproxy) == []


# ---------------------------------------------------------------------------
# Table rendering
# ---------------------------------------------------------------------------

def test_render_table_row_for_an_ok_entry():
    table = cve_compare.render_table([summary("haproxy", "3.2.5")], "0.1.2", "2026-01-01")
    lines = table.splitlines()
    assert lines[0].startswith("Scanner: Trivy 0.1.2; vulnerability DB updated 2026-01-01.")
    assert lines[2].count("|") == lines[3].count("|") == lines[4].count("|") == 9
    assert lines[4] == ("| haproxy | 3.2.5 | `haproxy:3.2.5` | 89 (89 + 0) | 128 (128 + 0) | "
                        "109.3 / 105.8 | yes / yes | yes / no |")
    assert table.endswith("Totals over 1 image versions: hardened 89, upstream 128 "
                          "HIGH+CRITICAL findings.\n")


def test_render_table_includes_the_extracted_binary_in_the_upstream_app_count():
    s = summary("telegraf", "1.39.1")
    assert s["vanilla"]["go_binaries_analysed"] == 0
    assert (s["vanilla"]["high_critical"], s["vanilla_extracted_binary"]["high_critical"]) == (
        144, 38)
    assert cve_compare.effective_vanilla_hc(s) == 182
    table = cve_compare.render_table([s], "v", "d")
    assert table.splitlines()[4] == (
        "| telegraf | 1.39.1 | `telegraf:1.39.1` | 38 (0 + 38) | 182 (144 + 38) * | "
        "313.6 / 537.9 | no / yes | no / yes |")
    assert "Totals over 1 image versions: hardened 38, upstream 182" in table
    # Without an extracted binary the image scan is the whole count, and there is no mark.
    assert cve_compare.effective_vanilla_hc(summary("coredns", "1.14.4")) == 13
    assert " * |" not in cve_compare.render_table([summary("coredns", "1.14.4")], "v", "d")


def test_render_table_failed_entry_and_totals_skip_it():
    failed = summary("blackbox-exporter", "0.28.0")
    assert failed["status"] == "failed"
    table = cve_compare.render_table([failed, summary("coredns", "1.14.4")], "v", "d")
    lines = table.splitlines()
    assert lines[4].startswith("| blackbox-exporter | 0.28.0 | prom/blackbox-exporter:v0.28.0 | "
                               "FAILED: make build failed")
    assert lines[4].count("|") == 9
    assert "Totals over 1 image versions: hardened 13, upstream 13" in table


def test_render_table_with_only_failed_entries_has_no_totals():
    table = cve_compare.render_table([summary("blackbox-exporter", "0.28.0")], "v", "d")
    assert "Totals" not in table


def test_markdown_only_rerenders_from_summaries_without_docker(tmp_path, monkeypatch, capsys):
    out = tmp_path / "out"
    shutil.copytree(OUT, out)
    (out / "results.json").write_text(json.dumps(
        {"trivy_version": "9.9.9", "db_updated": "2026-02-03T04:05:06Z", "results": []}))

    def no_subprocess(*args, **kwargs):
        raise AssertionError(f"--markdown-only must not run a subprocess: {args}")

    monkeypatch.setattr(cve_compare.subprocess, "run", no_subprocess)
    monkeypatch.setattr(cve_compare.subprocess, "Popen", no_subprocess)

    assert cve_compare.main(["--out", str(out), "--markdown-only"]) == 0
    assert "table.md" in capsys.readouterr().out

    results = json.loads((out / "results.json").read_text())
    assert results["trivy_version"] == "9.9.9"
    assert [(r["image"], r["version"]) for r in results["results"]] == [
        ("blackbox-exporter", "0.28.0"), ("coredns", "1.14.4"), ("haproxy", "3.2.5"),
        ("telegraf", "1.39.1")]
    table = (out / "table.md").read_text()
    assert table == cve_compare.render_table(results["results"], "9.9.9", "2026-02-03T04:05:06Z")
    assert "Totals over 3 image versions: hardened 140, upstream 323" in table


def test_markdown_only_requires_an_existing_out_dir(tmp_path):
    with pytest.raises(SystemExit):
        cve_compare.main(["--out", str(tmp_path / "missing"), "--markdown-only"])


def test_merge_results_keeps_this_run_and_adds_earlier_entries():
    fresh = dict(summary("coredns", "1.14.4"), notes=["fresh"])
    merged = cve_compare.merge_results([fresh], cve_compare.load_summaries(OUT))
    assert [s["image"] for s in merged] == ["blackbox-exporter", "coredns", "haproxy", "telegraf"]
    assert merged[1]["notes"] == ["fresh"]


# ---------------------------------------------------------------------------
# Version ordering and Dockerfile.vanilla resolution
# ---------------------------------------------------------------------------

def test_version_key_orders_numerically():
    versions = ["1.6.31", "1.6.9", "1.10.0", "1.6.43"]
    assert sorted(versions, key=cve_compare.version_key) == ["1.6.9", "1.6.31", "1.6.43", "1.10.0"]
    assert cve_compare.version_key("3.13.0") > cve_compare.version_key("3.5.4")
    assert cve_compare.version_key("16.14") < cve_compare.version_key("17.10")


def test_version_key_accepts_text_parts():
    versions = ["3.5.4-LTS", "3.5.4", "3.rc1", "3.5"]
    assert sorted(versions, key=cve_compare.version_key) == ["3.5", "3.5.4", "3.5.4-LTS", "3.rc1"]


def make_branch(tmp_path, dockerfile: str, makefile: str | None = None):
    branch = tmp_path / "demo" / "1.2"
    (branch / "image").mkdir(parents=True)
    (branch / "image" / "Dockerfile.vanilla").write_text(dockerfile)
    if makefile is not None:
        (branch / "Makefile").write_text(makefile)
    return branch


needs_make = pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")


@needs_make
def test_vanilla_base_ref_substitutes_the_version(tmp_path):
    branch = make_branch(tmp_path, "ARG VERSION=1.0.0\nFROM prom/demo:v${VERSION}\nARG VERSION\n",
                         "VERSION ?= 1.2.3\n")
    assert cve_compare.vanilla_base_ref(branch, "1.2.3") == "prom/demo:v1.2.3"


@needs_make
def test_vanilla_base_ref_prefers_vanilla_version_and_other_arg_defaults(tmp_path):
    branch = make_branch(
        tmp_path, "ARG VERSION=1.2.2\nARG FLAVOUR=alpine\nFROM demo:$VERSION-${FLAVOUR}\n",
        "VERSION ?= 1.2.3\nVANILLA_VERSION ?= 1.2.2\n")
    assert cve_compare.vanilla_base_ref(branch, "1.2.3") == "demo:1.2.2-alpine"


@needs_make
def test_vanilla_base_ref_uses_the_last_from(tmp_path):
    branch = make_branch(tmp_path, "FROM busybox:1 AS tools\nFROM demo:${VERSION}\n",
                         "VERSION ?= 4.5.6\n")
    assert cve_compare.vanilla_base_ref(branch, "4.5.6") == "demo:4.5.6"


def test_vanilla_base_ref_without_a_dockerfile(tmp_path):
    assert cve_compare.vanilla_base_ref(tmp_path, "1.0.0") is None


def _ok(image, scanner=None):
    side = {"high_critical": 1, "os_high_critical": 1, "lang_high_critical": 0, "size_mb": 1.0,
            "shells": [], "runs_as_root": False}
    summary = {"image": image, "version": "1.0", "status": "ok", "upstream_ref": image,
               "hardened": dict(side), "vanilla": dict(side)}
    if scanner:
        summary["scanner"] = scanner
    return summary


def test_outputs_record_one_scanner_and_omit_the_unused_footnote(tmp_path):
    scanner = {"trivy_version": "0.77.0", "db_updated": "2026-12-08"}
    assert cve_compare.write_outputs(tmp_path, [_ok("a", scanner), _ok("b", scanner)]) is True
    table = (tmp_path / "table.md").read_text()
    assert "Trivy 0.77.0" in table and "scanned after extraction" not in table


def test_outputs_refuse_to_present_mixed_scanners_as_one(tmp_path, capsys):
    old = {"trivy_version": "0.50.0", "db_updated": "2026-12-08"}
    new = {"trivy_version": "0.77.0", "db_updated": "2026-12-08"}
    assert cve_compare.write_outputs(tmp_path, [_ok("a", old), _ok("b", new)]) is False
    assert "MIXED (0.50.0, 0.77.0)" in (tmp_path / "table.md").read_text()
    assert "not comparable" in capsys.readouterr().err


def test_summaries_without_a_scanner_field_use_the_recorded_fallback(tmp_path):
    fallback = {"trivy_version": "0.50.0", "db_updated": "2026-12-01"}
    assert cve_compare.scanners_of([_ok("a"), _ok("b")], fallback) == [fallback]


def test_markdown_only_rerenders_a_published_results_json(tmp_path):
    scanner = {"trivy_version": "0.77.0", "db_updated": "2026-12-08"}
    data = {"trivy_version": "0.77.0", "db_updated": "2026-12-08",
            "results": [_ok("a", scanner), _ok("b", scanner)]}
    (tmp_path / "results.json").write_text(json.dumps(data))
    assert cve_compare.main(["--markdown-only", "--out", str(tmp_path)]) == 0
    again = json.loads((tmp_path / "results.json").read_text())
    assert len(again["results"]) == 2          # never replaced by an empty list
    assert "| a | 1.0 |" in (tmp_path / "table.md").read_text()


@pytest.mark.parametrize(
    ("user", "root"),
    [("", True), ("0", True), ("root", True), ("0:0", True), ("root:root", True),
     ("0:10001", True), ("root:10001", True), ("10001", False), ("10001:0", False),
     ("app", False), ("app:root", False)],
)
def test_runs_as_root_reads_the_user_part_of_user_colon_group(user, root):
    assert cve_compare.runs_as_root(user) is root


class _FakeExport:
    """A ``docker export`` whose output is not a tar stream and whose exit code is 1."""

    def __init__(self, *_args, **_kwargs):
        self.stdout = io.BytesIO(b"not a tar stream")

    def wait(self):
        return 1


def test_export_listing_removes_the_container_when_the_export_fails(monkeypatch):
    calls = []

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="cid123\n" if cmd[1] == "create" else "")

    monkeypatch.setattr(cve_compare, "run", fake_run)
    monkeypatch.setattr(cve_compare.subprocess, "Popen", _FakeExport)
    with pytest.raises(RuntimeError):
        cve_compare.export_listing("img:1")
    assert calls[-1] == ["docker", "rm", "-f", "cid123"]


def test_export_listing_fails_when_docker_create_returns_no_id(monkeypatch):
    monkeypatch.setattr(cve_compare, "run",
                        lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 1, stdout=""))
    with pytest.raises(RuntimeError, match="docker create failed"):
        cve_compare.export_listing("img:1")
