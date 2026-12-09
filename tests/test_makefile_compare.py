"""``make compare`` must not hide a scanner failure (checked on the Makefile text, no docker).

The ``compare`` recipe of every version directory scans the hardened and the upstream
image with Trivy. A recipe line such as ``trivy ... 2>/dev/null | tail -5 || true`` stays
green when Trivy is missing or crashes, so the recipe must run the two scans plainly:
findings do not fail the target (Trivy exits 0 unless ``--exit-code`` is set), a scanner
error does. The same holds for the Makefiles of the eval fixtures and for the Makefile
template in the new-image skill, because new version directories are copied from them.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from helpers import REPO_ROOT, VERSION_DIRS, files_under, rel

FORBIDDEN = {
    "|| true": re.compile(r"\|\|\s*true\b"),
    "2>/dev/null": re.compile(r"2>\s*/dev/null"),
    "tail": re.compile(r"\btail\b"),
}

FIXTURE_MAKEFILES = [REPO_ROOT / name for name in files_under("evals/skills")
                     if "/fixtures/" in name and name.endswith("/Makefile")]
SKILL_TEMPLATE = REPO_ROOT / ".claude" / "skills" / "new-image" / "SKILL.md"

MAKEFILES = [d / "Makefile" for d in VERSION_DIRS] + FIXTURE_MAKEFILES + [SKILL_TEMPLATE]


def compare_recipe(text: str) -> list[str]:
    """Recipe lines (leading tab removed) of the ``compare`` rule in a Makefile text."""
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if re.match(r"compare\s*:", line)]
    assert len(starts) == 1, f"expected one compare rule, found {len(starts)}"
    recipe = []
    for line in lines[starts[0] + 1:]:
        if not line.startswith("\t"):
            break
        recipe.append(line[1:])
    return recipe


def problems(recipe: list[str]) -> list[str]:
    found = []
    scans = [line for line in recipe if re.search(r"\btrivy image\b", line)]
    if len(scans) != 2:
        found.append(f"{len(scans)} `trivy image` commands, expected 2")
    if not any("$(TAG)" in line for line in scans):
        found.append("no scan of $(TAG)")
    if not any("$(VANILLA_TAG)" in line for line in scans):
        found.append("no scan of $(VANILLA_TAG)")
    for line in recipe:
        if re.match(r"[@+]*-", line):
            found.append(f"recipe line ignores its exit status: {line}")
        for name, pattern in FORBIDDEN.items():
            if pattern.search(line):
                found.append(f"`{name}` in: {line}")
    return found


def test_makefiles_were_discovered():
    assert len(VERSION_DIRS) >= 40
    assert FIXTURE_MAKEFILES, "no Makefile found under evals/skills/*/fixtures/"
    assert SKILL_TEMPLATE.is_file()


@pytest.mark.parametrize("makefile", MAKEFILES, ids=[rel(p) for p in MAKEFILES])
def test_compare_runs_both_scans_and_cannot_hide_a_scanner_failure(makefile: Path):
    found = problems(compare_recipe(makefile.read_text()))
    assert not found, f"{rel(makefile)} compare recipe: " + "; ".join(found)


@pytest.mark.parametrize("line", [
    "@trivy image --severity HIGH,CRITICAL --quiet $(TAG) 2>/dev/null | tail -5 || true",
    "@trivy image --quiet $(TAG) || true",
    "-@trivy image --quiet $(TAG)",
    "@-trivy image --quiet $(TAG)",
])
def test_the_check_catches_a_hidden_failure(line: str):
    recipe = [line, "@trivy image --severity HIGH,CRITICAL --quiet $(VANILLA_TAG)"]
    assert problems(recipe)


def test_the_check_requires_both_scans():
    assert problems(["@trivy image --severity HIGH,CRITICAL --quiet $(TAG)"])
