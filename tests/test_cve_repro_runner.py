"""The CVE reproduction harness fails closed (no docker, no network).

Two layers are tested:

* ``cve-repro/run.py`` with ``subprocess.run`` replaced: an arm is ``ERROR`` unless the
  case script exits 0 and prints exactly one verdict of the vocabulary, and an ``ERROR``
  arm or a mismatch gives the run a non-zero exit status.
* the ``reproduce.sh`` of the component-absent case (caddy), run for real with a stub
  ``docker`` first on ``PATH``: the filesystem listing has to succeed and show the
  image's own binary before a missing component counts as evidence of absence.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from helpers import REPO_ROOT

CVE_REPRO = REPO_ROOT / "cve-repro"
CASES = CVE_REPRO / "cases"

# The directory name has a hyphen, so the runner is loaded by path.
_spec = importlib.util.spec_from_file_location("cve_repro_run", CVE_REPRO / "run.py")
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)

ABSENT = "NOT_EXPLOITED:component-absent"
FIXED = "NOT_EXPLOITED:fixed-version"


# ---------------------------------------------------------------------------
# run.py: one arm
# ---------------------------------------------------------------------------

def fake_run(monkeypatch, script):
    """Replace ``subprocess.run`` in the runner; ``script(image_ref)`` answers reproduce.sh."""
    def run(cmd, **_kwargs):
        if cmd[0] == "bash":
            result = script(cmd[-1])
            if isinstance(result, BaseException):
                raise result
            stdout, returncode = result
            return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")   # docker inspect
    monkeypatch.setattr(runner.subprocess, "run", run)


def arm_verdict(monkeypatch, stdout: str, returncode: int = 0) -> tuple[str, str]:
    fake_run(monkeypatch, lambda _ref: (stdout, returncode))
    return runner.run_arm(CASES / "any-case", "image:tag")


def test_clean_run_returns_its_single_verdict(monkeypatch):
    verdict, log = arm_verdict(monkeypatch, "evidence\nVERDICT: EXPLOITED\n")
    assert verdict == "EXPLOITED"
    assert "[runner]" not in log


@pytest.mark.parametrize("stdout, returncode, reason", [
    (f"VERDICT: {ABSENT}\n", 1, "exited with status 1"),
    (f"VERDICT: ERROR\nretry\nVERDICT: {ABSENT}\n", 0, "found 2"),
    (f"VERDICT: EXPLOITED\nVERDICT: {FIXED}\n", 0, "found 2"),
    (f"VERDICT: {FIXED}\nVERDICT: {FIXED}\n", 0, "found 2"),
    ("evidence only\n", 0, "found 0"),
    ("", 0, "found 0"),
    (f"    VERDICT: {ABSENT}\n", 0, "found 0"),          # indented: evidence, not a verdict
    ("VERDICT: PROBABLY_FINE\n", 0, "not in the verdict vocabulary"),
    ("VERDICT: not_exploited:fixed-version\n", 0, "not in the verdict vocabulary"),
])
def test_anything_else_is_error(monkeypatch, stdout, returncode, reason):
    verdict, log = arm_verdict(monkeypatch, stdout, returncode)
    assert verdict == "ERROR"
    assert "[runner] ERROR:" in log and reason in log


def test_error_verdict_of_the_script_is_kept(monkeypatch):
    assert arm_verdict(monkeypatch, "could not start\nVERDICT: ERROR\n")[0] == "ERROR"


@pytest.mark.parametrize("output", [b"partial \xff evidence\n", "partial evidence\n", None])
def test_timeout_is_error_and_does_not_raise(monkeypatch, output):
    """``TimeoutExpired`` carries bytes even when the process ran in text mode."""
    timeout = subprocess.TimeoutExpired(["bash", "reproduce.sh"], 600, output=output,
                                        stderr=output)
    fake_run(monkeypatch, lambda _ref: timeout)
    verdict, log = runner.run_arm(CASES / "any-case", "image:tag")
    assert verdict == "ERROR"
    assert "timed out" in log
    if output:
        assert "partial" in log


def test_a_script_that_cannot_be_started_is_error(monkeypatch):
    fake_run(monkeypatch, lambda _ref: OSError("bash: not found"))
    verdict, log = runner.run_arm(CASES / "any-case", "image:tag")
    assert verdict == "ERROR" and "could not start" in log


# ---------------------------------------------------------------------------
# run.py: a whole run and its exit status
# ---------------------------------------------------------------------------

CASE_YAML = """\
cve: CVE-2000-0001
title: "test case"
class: component-absent
component: "a component"
upstream:
  ref: upstream:1
hardened:
  tag: hardened:1
expect:
  upstream: {upstream}
  hardened: {hardened}
"""


def run_main(monkeypatch, tmp_path, outputs: dict, expect: tuple[str, str] = ("EXPLOITED", ABSENT),
             argv: tuple[str, ...] = ("--all",)) -> tuple[int, dict]:
    """Run ``main()`` on one temporary case; ``outputs`` maps image ref to (stdout, rc)."""
    case_dir = tmp_path / "cases" / "CVE-2000-0001-test"
    case_dir.mkdir(parents=True)
    (case_dir / "case.yaml").write_text(CASE_YAML.format(upstream=expect[0], hardened=expect[1]))
    monkeypatch.setattr(runner, "CASES_DIR", tmp_path / "cases")
    fake_run(monkeypatch, lambda ref: outputs[ref])
    out = tmp_path / "out"
    monkeypatch.setattr(runner.sys, "argv", ["run.py", *argv, "--out", str(out)])
    status = runner.main()
    results = json.loads((out / "results.json").read_text())
    return status, results["cases"][0]


GOOD = {"upstream:1": ("VERDICT: EXPLOITED\n", 0), "hardened:1": (f"VERDICT: {ABSENT}\n", 0)}


def test_run_passes_when_both_arms_match(monkeypatch, tmp_path):
    status, case = run_main(monkeypatch, tmp_path, GOOD)
    assert status == 0 and case["pass"] is True
    assert (tmp_path / "out" / "table.md").is_file()
    assert (tmp_path / "out" / "CVE-2000-0001-test.hardened.log").read_text().startswith("VERDICT")


def test_expectation_mismatch_exits_1(monkeypatch, tmp_path):
    outputs = {**GOOD, "hardened:1": ("VERDICT: EXPLOITED\n", 0)}
    status, case = run_main(monkeypatch, tmp_path, outputs)
    assert status == 1 and case["pass"] is False
    assert case["arms"]["hardened"]["match"] is False
    assert case["arms"]["hardened"]["error"] is False


def test_negative_control_override_exits_1(monkeypatch, tmp_path):
    outputs = {**GOOD, "upstream:9": ("VERDICT: EXPLOITED\n", 0)}
    status, case = run_main(monkeypatch, tmp_path, outputs,
                            argv=("--all", "--hardened", "upstream:9"))
    assert status == 1
    assert case["arms"]["hardened"]["image_ref"] == "upstream:9"


@pytest.mark.parametrize("hardened", [
    (f"VERDICT: {ABSENT}\n", 1),                         # right verdict, failed script
    (f"VERDICT: ERROR\nVERDICT: {ABSENT}\n", 0),         # an error followed by a success line
    ("no verdict\n", 0),
    ("VERDICT: ERROR\n", 0),
    subprocess.TimeoutExpired(["bash"], 600, output=b"late", stderr=b""),
])
def test_an_error_arm_exits_2_and_never_passes(monkeypatch, tmp_path, hardened):
    status, case = run_main(monkeypatch, tmp_path, {**GOOD, "hardened:1": hardened})
    assert status == 2 and case["pass"] is False
    assert case["arms"]["hardened"]["verdict"] == "ERROR"
    assert case["arms"]["upstream"]["match"] is True


def test_error_takes_precedence_over_a_mismatch(monkeypatch, tmp_path):
    outputs = {"upstream:1": (f"VERDICT: {FIXED}\n", 0), "hardened:1": ("VERDICT: ERROR\n", 0)}
    assert run_main(monkeypatch, tmp_path, outputs)[0] == 2


def test_a_case_cannot_expect_error(monkeypatch, tmp_path):
    outputs = {**GOOD, "hardened:1": ("VERDICT: ERROR\n", 0)}
    status, case = run_main(monkeypatch, tmp_path, outputs, expect=("EXPLOITED", "ERROR"))
    assert status == 2 and case["pass"] is False


def test_no_matching_case_exits_2(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "CASES_DIR", tmp_path / "cases")
    monkeypatch.setattr(runner.sys, "argv", ["run.py", "--case", "nothing"])
    assert runner.main() == 2


SHIPPED = sorted(d for d in CASES.iterdir() if (d / "case.yaml").is_file())


@pytest.mark.parametrize("case_dir", SHIPPED, ids=[d.name for d in SHIPPED])
def test_shipped_cases_expect_verdicts_a_case_may_expect(case_dir):
    case = runner.load_case_yaml(case_dir / "case.yaml")
    assert (case_dir / "reproduce.sh").is_file()
    assert case["upstream"]["ref"] and case["hardened"]["tag"]
    assert case["expect"]["upstream"] in runner.EXPECTABLE
    assert case["expect"]["hardened"] in runner.EXPECTABLE


# ---------------------------------------------------------------------------
# reproduce.sh with a stub docker: an absence verdict needs a successful listing
# ---------------------------------------------------------------------------

STUB_DOCKER = """\
#!/bin/sh
# Stub docker for the tests; the STUB_* environment variables set its behaviour.
case "$1" in
  create) exit "${STUB_CREATE_RC:-0}" ;;
  export) if [ -n "${STUB_ROOTFS:-}" ]; then tar -c -C "$STUB_ROOTFS" .; fi
          exit "${STUB_EXPORT_RC:-0}" ;;
  run)    if [ -n "${STUB_RUN_OUT:-}" ]; then echo "$STUB_RUN_OUT"; fi
          exit "${STUB_RUN_RC:-0}" ;;
  rm)     exit 0 ;;
  *)      echo "stub docker: unexpected command: $*" >&2; exit 64 ;;
esac
"""

CADDY = CASES / "CVE-2026-38752-caddy" / "reproduce.sh"

needs_shell = pytest.mark.skipif(shutil.which("bash") is None or shutil.which("tar") is None,
                                 reason="bash and tar are needed")


def rootfs(tmp_path: Path, *files: str) -> Path:
    """A directory tree to be served by the stub ``docker export``."""
    root = tmp_path / "rootfs"
    (root / "etc").mkdir(parents=True)
    for name in files:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("x")
    return root


def reproduce(script: Path, tmp_path: Path, **stub: object) -> list[str]:
    """Run a reproduce.sh against the stub docker; return the values of its VERDICT lines."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(STUB_DOCKER)
    docker.chmod(0o755)
    env = {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
           **{f"STUB_{key.upper()}": str(value) for key, value in stub.items()}}
    proc = subprocess.run(["bash", str(script), "stub/image:1"], env=env, capture_output=True,
                          text=True, timeout=60, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return runner.verdict_lines(proc.stdout)


@needs_shell
def test_caddy_failed_export_is_error_not_absent(tmp_path):
    """The archive lists no busybox, but ``docker export`` failed: no conclusion."""
    root = rootfs(tmp_path, "usr/bin/caddy")
    assert reproduce(CADDY, tmp_path, rootfs=root, export_rc=1) == ["ERROR"]


@needs_shell
def test_caddy_listing_without_busybox_is_component_absent(tmp_path):
    root = rootfs(tmp_path, "usr/bin/caddy")
    assert reproduce(CADDY, tmp_path, rootfs=root) == [ABSENT]


@needs_shell
def test_caddy_busybox_present_and_awk_crash_is_exploited(tmp_path):
    root = rootfs(tmp_path, "usr/bin/caddy", "bin/busybox")
    assert reproduce(CADDY, tmp_path, rootfs=root, run_rc=139) == ["EXPLOITED"]


@needs_shell
def test_caddy_busybox_present_and_recursion_limit_is_fixed_version(tmp_path):
    root = rootfs(tmp_path, "usr/bin/caddy", "bin/busybox")
    out = "awk: /cve/exploit.awk:12: Recursion limit exceeded"
    assert reproduce(CADDY, tmp_path, rootfs=root, run_rc=1, run_out=out) == [FIXED]


@needs_shell
@pytest.mark.parametrize("files, stub", [
    (["usr/bin/caddy"], {"create_rc": 1}),                   # no container to export
    (None, {}),                                              # export prints nothing
    ([], {}),                                                # a listing without any file
    (["usr/bin/other"], {}),                                 # not a caddy image
    (["usr/bin/caddy", "bin/busybox"], {"run_rc": 125}),     # docker run itself failed
    (["usr/bin/caddy", "bin/busybox"], {"run_rc": 0}),       # no crash, no recursion limit
    (["usr/bin/caddy", "bin/busybox"], {"run_rc": 127, "run_out": "recursion"}),
], ids=["create-fails", "empty-export", "no-files", "no-caddy-binary", "run-125",
        "run-0-without-evidence", "run-127"])
def test_caddy_missing_evidence_is_error(tmp_path, files, stub):
    if files is not None:
        stub = {**stub, "rootfs": rootfs(tmp_path, *files)}
    assert reproduce(CADDY, tmp_path, **stub) == ["ERROR"]

