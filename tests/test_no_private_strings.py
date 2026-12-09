"""No file of the repository may carry strings from the private development environment.

Scope: every text file that git tracks, plus untracked files that are not ignored.
Patterns and the allow-list (each entry with a written justification) live in
``tests/helpers.py``.
"""

from __future__ import annotations

import re
import subprocess

import pytest
from helpers import (
    ALLOWED,
    CONTAINER_PATH_SAMPLES,
    HOST_PATH_SAMPLES,
    PRIVATE_PATTERNS,
    REPO_ROOT,
    PRIVATE_SAMPLES,
    list_repo_files,
    private_hits,
    read_text,
    repo_files,
)

FILES = list(repo_files())


def test_repository_files_were_found():
    assert "LICENSE" in FILES
    assert len(FILES) > 100


@pytest.mark.parametrize("name", sorted(PRIVATE_SAMPLES))
def test_every_pattern_detects_its_sample(name):
    sample = PRIVATE_SAMPLES[name]
    hits = private_hits("some/file.txt", sample, {name: PRIVATE_PATTERNS[name]})
    assert hits, f"pattern {name!r} does not match its sample {sample!r}"


def test_container_paths_are_told_apart_from_host_paths():
    dockerfile = "images/demo/1.0/image/Dockerfile"
    for line in CONTAINER_PATH_SAMPLES:
        assert private_hits(dockerfile, line) == [], line
    for line in HOST_PATH_SAMPLES:
        assert private_hits(dockerfile, line), line
    # The container-path allowance holds under images/ only.
    assert private_hits("wiki/page.md", CONTAINER_PATH_SAMPLES[0])


def test_allow_list_entries_are_justified_and_valid():
    for entry in ALLOWED:
        assert len(entry.why.split()) >= 5, f"allow-list entry needs a real justification: {entry}"
        assert entry.pattern == "*" or entry.pattern in PRIVATE_PATTERNS, entry
        re.compile(entry.text)


@pytest.mark.parametrize("name", FILES)
def test_file_has_no_private_strings(name):
    text = read_text(name)
    if text is None:
        pytest.skip("binary file")
    hits = private_hits(name, text)
    assert not hits, f"{len(hits)} private string(s):\n" + "\n".join(hits[:40])


PACKAGING_OUTPUT = ("safecontainers.egg-info/PKG-INFO", "build/lib/module.py",
                    "dist/safecontainers-0.0.0.tar.gz", ".eggs/README.txt", "venv/pyvenv.cfg")


def _make_tree(root):
    (root / "LICENSE").write_text("licence\n")
    for rel in PACKAGING_OUTPUT:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("generated file\n")


def test_packaging_output_is_not_scanned_in_a_git_checkout(tmp_path):
    # `pip install -e .` writes safecontainers.egg-info/ next to the sources; it copies
    # README.md and must not be treated as a repository file.
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text((REPO_ROOT / ".gitignore").read_text())
    _make_tree(tmp_path)
    assert list_repo_files(tmp_path) == (".gitignore", "LICENSE")


def test_packaging_output_is_not_scanned_outside_git(tmp_path):
    _make_tree(tmp_path)
    assert list_repo_files(tmp_path) == ("LICENSE",)
