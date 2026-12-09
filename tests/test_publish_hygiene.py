"""Tests for scripts/check_publish_hygiene.py, and the repository-wide check itself."""

from __future__ import annotations

import importlib.util
import sys

import pytest
from helpers import REPO_ROOT

_SPEC = importlib.util.spec_from_file_location(
    "check_publish_hygiene", REPO_ROOT / "scripts" / "check_publish_hygiene.py")
hygiene = importlib.util.module_from_spec(_SPEC)
sys.modules["check_publish_hygiene"] = hygiene
_SPEC.loader.exec_module(hygiene)

# (rule, path, text that must be reported, text in the same file that must not be)
CASES = [
    ("history-comment", "images/x/1/image/Dockerfile",
     "# the shipped default probed /-/healthy via bash",
     "# no HEALTHCHECK: the final stage has no shell"),
    ("history-comment", "tools/x.py",
     "x = 1  # set -o pipefail (verified in the caddy exemplars)",
     'print("previously")  # quoted words in code are not comments'),
    ("caps-emphasis", "images/x/1/image/Dockerfile",
     "# the official image does NOT compile from source",
     'RUN echo "NOT FOUND" >&2  # program output is not emphasis'),
    ("caps-emphasis", "images/x/1/BUILD.md",
     "The stamp is IDENTICAL to the official binary's.",
     "The check prints `NOT OK` on a mismatch."),
    ("stale-wording", "images/x/1/Makefile",
     "# Valkey 9.1 (latest stable branch)",
     "# Valkey 9.1"),
    ("todo", "tools/x.py",
     "# TODO: handle the arm64 manifest",
     "# arm64 is not built (see wiki/roadmap.md)"),
    ("chain-or-true", "images/x/upstream-tests/Dockerfile.test",
     "RUN ln -sf /a /b && ln -sf /c /d 2>/dev/null || true",
     '\tdocker rmi -f $(TAG) 2>/dev/null || true'),
    ("vacuous-ldd-gate", "images/x/1/image/Dockerfile",
     '    && (ldd /out/x 2>&1 | grep -qi "not a" || ! ldd /out/x 2>/dev/null) \\',
     '    && ldd /out/x 2>&1 | grep -q "Not a valid dynamic program" \\'),
    ("vacuous-ldd-gate", "images/x/1/image/Dockerfile",
     '    && ! ldd /usr/sbin/nginx | grep -q "not found"',
     '    && case "$libs" in *"not found"*) false ;; esac'),
    ("history-comment", "images/x/tests/test_x.py",
     "        # the distroless replacement for the old `exec_run(['id'])`",
     "        # read the live process uid with `docker top`"),
    ("probe-or-true", "images/x/upstream-tests/run.sh",
     'GOT=$(docker run --rm "$IMG" --version 2>&1 || true)',
     'GOT=$(docker run --rm "$IMG" --version 2>&1) || exit 1'),
    ("local-time", "images/x/upstream-tests/run.sh",
     'RESULTS_DIR="$SCRIPT_DIR/results/$(date +%Y%m%d-%H%M%S)"',
     'RESULTS_DIR="$SCRIPT_DIR/results/$(date -u +%Y%m%d-%H%M%S)"'),
    ("registry-example", "images/x/1/Makefile",
     '\t@echo "  REGISTRY=ghcr.io/myorg  Set registry (default: safecontainers)"',
     '\t@echo "  REGISTRY=localhost/safecontainers/dev  Tag prefix"'),
    ("scan-count-without-scanner", "images/x/1/BUILD.md",
     "- trivy H/C hardened 43 vs vanilla 50",
     "- Scan results: wiki/results.md (Trivy 0.77.0, 2026-12-09)"),
]


@pytest.mark.parametrize("rule,path,bad,good", CASES, ids=[f"{c[0]}:{c[1]}" for c in CASES])
def test_rule_reports_bad_line_and_not_good_line(rule, path, bad, good):
    hits = hygiene.check_text(path, f"{good}\n{bad}\n")
    assert [h for h in hits if f": {rule}: " in h and ":2:" in h], hits
    assert not [h for h in hits if ":1:" in h], hits


def test_every_rule_has_a_case():
    assert {r.name for r in hygiene.RULES} == {c[0] for c in CASES}


def test_allow_marker_suppresses_only_its_rule():
    line = "# NOT emphasis here  hygiene: allow caps-emphasis (quoted upstream text)"
    assert hygiene.check_text("images/x/1/image/Dockerfile", line) == []
    line = "# previously NOT  hygiene: allow caps-emphasis"
    hits = hygiene.check_text("images/x/1/image/Dockerfile", line)
    assert [h for h in hits if ": history-comment: " in h]
    assert not [h for h in hits if ": caps-emphasis: " in h]


def test_fenced_code_in_receipts_is_not_prose():
    text = "Run:\n```\nmake test  # FAILS on purpose here\n```\n"
    assert hygiene.check_text("images/x/1/BUILD.md", text) == []


def test_frozen_inputs_and_evidence_are_exempt(tmp_path):
    path = "evals/skills/demo/fixtures/x/images/x/1/image/Dockerfile"
    (tmp_path / path).parent.mkdir(parents=True)
    (tmp_path / path).write_text("# the official image does NOT compile\n")
    assert hygiene.check_files([path], root=tmp_path) == []


def test_repository_is_clean():
    hits = hygiene.check_files(hygiene.repo_files())
    assert not hits, f"{len(hits)} hygiene finding(s):\n" + "\n".join(hits[:40])


def test_extra_patterns_cover_every_file_and_do_not_print_the_regex(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "x.csv").write_text("a,ACME-internal-42\n")   # an exempt path
    (tmp_path / "README.md").write_text("clean\n")
    patterns = tmp_path / "patterns.txt"
    patterns.write_text("# comment\nacme-internal-[0-9]+\n")
    hits = hygiene.check_patterns(["data/x.csv", "README.md"],
                                  hygiene.load_patterns(patterns), root=tmp_path)
    assert hits == ["data/x.csv:1: private-pattern #1"]


def test_files_are_found_outside_a_git_checkout(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "b.sh").write_text("echo\n")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "c.pyc").write_text("x")
    assert hygiene.repo_files(tmp_path) == ["a/b.sh"]
