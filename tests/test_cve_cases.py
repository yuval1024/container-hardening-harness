"""The fixed versions of each CVE case agree across its files (no docker, no network).

``fixed_in`` in ``case.yaml`` is the list of releases that the advisory names as fixed,
or ``none`` when the advisory names no fixed release. The case README's "Affected" row
must name every one of them. Any other line of the README or the exploit file that talks
about the fix may name no other version, except the versions recorded for the two arms.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest
from helpers import REPO_ROOT

CASES = REPO_ROOT / "cve-repro" / "cases"
CASE_DIRS = sorted(d for d in CASES.iterdir() if (d / "case.yaml").is_file())

# The directory name has a hyphen, so the runner is loaded by path.
_spec = importlib.util.spec_from_file_location("cve_repro_run_cases",
                                               REPO_ROOT / "cve-repro" / "run.py")
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)

# x.y.z with an optional Debian revision such as "-7+deb12u2" (a revision starts with a digit,
# so the "-hardened" of a tag is not part of the version).
VERSION = re.compile(r"\b\d+\.\d+\.\d+(?:-\d[0-9A-Za-z.+~]*[0-9A-Za-z])?")


def load(case_dir: Path) -> dict:
    return runner.load_case_yaml(case_dir / "case.yaml")


def affected_row(case_dir: Path) -> str:
    rows = [line for line in (case_dir / "README.md").read_text(encoding="utf-8").splitlines()
            if line.startswith("| Affected |")]
    assert len(rows) == 1, \
        f"{case_dir.name}/README.md: expected one '| Affected |' row, found {len(rows)}"
    return rows[0]


def arm_versions(case: dict) -> set[str]:
    """Versions recorded for the two arms (tags, package versions); a fix line may name them."""
    values = [v for arm in ("upstream", "hardened") for v in case.get(arm, {}).values()]
    return {m for v in values for m in VERSION.findall(v)}


def test_there_are_cases():
    assert CASE_DIRS


@pytest.mark.parametrize("case_dir", CASE_DIRS, ids=lambda d: d.name)
def test_case_yaml_has_fixed_in(case_dir):
    fixed_in = load(case_dir).get("fixed_in")
    assert fixed_in is not None, f"{case_dir.name}/case.yaml has no fixed_in"
    if isinstance(fixed_in, str):
        assert fixed_in == "none", f"{case_dir.name}: fixed_in is a list of versions or 'none'"
    else:
        assert isinstance(fixed_in, list) and fixed_in, f"{case_dir.name}: fixed_in is empty"
        for version in fixed_in:
            assert VERSION.fullmatch(version), f"{case_dir.name}: '{version}' is not a version"


@pytest.mark.parametrize("case_dir", CASE_DIRS, ids=lambda d: d.name)
def test_affected_row_names_every_fixed_version(case_dir):
    fixed_in = load(case_dir)["fixed_in"]
    row = affected_row(case_dir)
    if fixed_in == "none":
        assert "fixed" not in row.lower(), \
            f"{case_dir.name}: fixed_in is none, but the Affected row names a fix"
        return
    missing = [v for v in fixed_in if v not in row]
    assert not missing, f"{case_dir.name}: the Affected row does not name {missing}"


@pytest.mark.parametrize("case_dir", CASE_DIRS, ids=lambda d: d.name)
def test_fix_lines_name_no_other_version(case_dir):
    case = load(case_dir)
    fixed_in = case["fixed_in"] if isinstance(case["fixed_in"], list) else []
    allowed = set(fixed_in) | arm_versions(case)
    files = [case_dir / "README.md", *sorted(case_dir.glob("exploit.*"))]
    wrong = []
    for path in files:
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "fix" not in line.lower() or line.startswith("| Affected |"):
                continue
            wrong += [f"{path.name}:{n}: {v}" for v in VERSION.findall(line) if v not in allowed]
    assert not wrong, f"{case_dir.name}: a fix line names a version not in fixed_in: {wrong}"


def test_cases_on_one_advisory_release_agree():
    """Both Redis CVEs were fixed in the October 2024 security release (6.2.16 / 7.2.6 / 7.4.1)."""
    a = load(CASES / "CVE-2024-31228-redis")["fixed_in"]
    b = load(CASES / "CVE-2024-31449-redis")["fixed_in"]
    assert a == b


def test_runner_reads_fixed_in():
    """run.py's own parser reads fixed_in as a list or a scalar; the other keys are unchanged."""
    case = load(CASES / "CVE-2024-31228-redis")
    assert case["fixed_in"] == ["6.2.16", "7.2.6", "7.4.1"]
    assert case["upstream"]["ref"] == "redis:7.4.0"
    assert case["expect"] == {"upstream": "EXPLOITED", "hardened": "NOT_EXPLOITED:fixed-version"}
    assert load(CASES / "CVE-2026-38752-caddy")["fixed_in"] == "none"
