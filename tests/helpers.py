"""Shared helpers for the repository-level test tier.

Test modules import this as ``helpers``. It is deliberately not a ``conftest.py``: a
conftest is for fixtures and hooks, and two conftest modules (this directory's and
``evals/``'s) cannot both be imported by name in one pytest session.

Everything here runs without docker and without network access: the tests read the
working tree, ask git which files belong to the repository, and import the scripts in
``tools/``.
"""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
IMAGES_DIR = REPO_ROOT / "images"
FIXTURES = Path(__file__).resolve().parent / "fixtures"

sys.path.insert(0, str(REPO_ROOT / "tools"))

import catalog  # noqa: E402  (tools/catalog.py)

# ---------------------------------------------------------------------------
# Repository files
# ---------------------------------------------------------------------------

_WALK_SKIP = {".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".venv",
              "venv", ".eggs", "build", "dist", "results"}


def _walk_skipped(parts: tuple[str, ...]) -> bool:
    """True for paths inside caches, virtualenvs and packaging output."""
    return bool(_WALK_SKIP.intersection(parts)) or any(p.endswith(".egg-info") for p in parts)


def list_repo_files(root: Path) -> tuple[str, ...]:
    """Root-relative paths of the files a clone of the repository at ``root`` would contain.

    That is: files tracked by git plus untracked files that are not ignored (they become
    tracked with the next ``git add``), minus files deleted from the working tree. An
    empty directory, or one holding only ignored files, contributes nothing - exactly as
    in a fresh clone.
    """
    try:
        out = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=root, capture_output=True, text=True, check=True).stdout
        names = [n for n in out.split("\0") if n]
    except (OSError, subprocess.CalledProcessError):
        # Not a git checkout (for example an extracted source archive): walk the tree.
        names = [str(p.relative_to(root)) for p in root.rglob("*")
                 if p.is_file() and not _walk_skipped(p.relative_to(root).parts)]
    return tuple(sorted({n for n in names if (root / n).is_file()}))


@lru_cache(maxsize=1)
def repo_files() -> tuple[str, ...]:
    """``list_repo_files`` for this repository, computed once per test session."""
    return list_repo_files(REPO_ROOT)


def files_under(prefix: str, files: tuple[str, ...] | None = None) -> list[str]:
    """Files equal to ``prefix`` or below the directory ``prefix`` (default: this repo's)."""
    prefix = prefix.rstrip("/")
    names = repo_files() if files is None else files
    return [n for n in names if n == prefix or n.startswith(prefix + "/")]


def read_text(rel_path: str) -> str | None:
    """Text of a repository file; None for binary files."""
    data = (REPO_ROOT / rel_path).read_bytes()
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


# ---------------------------------------------------------------------------
# Image directories
# ---------------------------------------------------------------------------

IMAGE_DIRS = catalog.image_dirs(IMAGES_DIR)
VERSION_DIRS = [d for image_dir in IMAGE_DIRS for d in catalog.version_dirs(image_dir)]


def rel(path: Path) -> str:
    return str(path.relative_to(REPO_ROOT))


# ---------------------------------------------------------------------------
# Private strings
#
# This repository is public. These patterns describe text that belongs to a private
# development environment and must never be committed: host paths, personal mail
# addresses and credentials. They are defined once, here, and reused by
# test_no_private_strings.py, test_skills.py and test_catalog_contract.py.
#
# Names that are specific to one organisation (private repository names, host names,
# ticket prefixes) do not belong in a public file. Put them, one regular expression per
# line as ``name<TAB>regex``, in a git-ignored ``.private-patterns`` file at the repository
# root (or point SAFECONTAINERS_PRIVATE_PATTERNS at such a file); they are added to the
# checks below when the file exists.
# ---------------------------------------------------------------------------

_NOT_IN_PATH = r"(?<![\w.\-])"   # "/root/x" but not "docker/root/x"

PRIVATE_PATTERNS: dict[str, re.Pattern[str]] = {
    # Host paths of the development machine.
    "root-path": re.compile(_NOT_IN_PATH + r"/root/[\w.\-]+"),
    "home-path": re.compile(_NOT_IN_PATH + r"/home/[\w.\-]+"),
    # Personal mail addresses.
    "personal-email": re.compile(r"[\w.+\-]*@?gmail\.com\b"),
    # Credentials: a long hex string right after a credential word, and common key shapes.
    "credential": re.compile(
        r"(?i)\b(?:token|secret|api[_\-]?key|apikey|password|passwd|bearer)\b[^\n]{0,24}?"
        r"(?<![0-9a-f])[0-9a-f]{32,64}(?![0-9a-f])"
        r"|\bsk-[A-Za-z0-9_\-]{20,}|\bgh[pousr]_[A-Za-z0-9]{30,}|\bAKIA[0-9A-Z]{16}\b"),
}



def _local_patterns() -> dict[str, re.Pattern[str]]:
    """Organisation-specific patterns from the optional, git-ignored ``.private-patterns``."""
    path = Path(os.environ.get("SAFECONTAINERS_PRIVATE_PATTERNS", REPO_ROOT / ".private-patterns"))
    found: dict[str, re.Pattern[str]] = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            if line.strip() and not line.startswith("#") and "\t" in line:
                name, regex = line.split("\t", 1)
                found[f"local:{name.strip()}"] = re.compile(regex.strip())
    return found


_LOCAL_PATTERNS = _local_patterns()
PRIVATE_PATTERNS.update(_LOCAL_PATTERNS)

# The subset that test_catalog_contract.py enforces on every file under images/.
PRIVATE_PATH_PATTERNS: dict[str, re.Pattern[str]] = {
    "root-src-path": re.compile(_NOT_IN_PATH + r"/root/src\b"),
    **_LOCAL_PATTERNS,
}

# One sample per pattern; test_no_private_strings.py checks that each is detected.
PRIVATE_SAMPLES: dict[str, str] = {
    "root-path": "cp /root/src/project/file .",
    "home-path": "see /home/someone/notes.txt",
    "personal-email": "someone@gmail.com",
    "credential": "proxy token: 0123456789abcdef0123456789abcdef01234567",
}

# Lines as they could appear in a Dockerfile under images/: host paths are private,
# container-internal paths are not.
HOST_PATH_SAMPLES = (
    "COPY /root/src/project/file /file",
    "COPY /root/work/project/file /file",
    "COPY /root/.ssh/id_ed25519 /key",
    "COPY /root/venvs/project/bin/tool /tool",
)
CONTAINER_PATH_SAMPLES = (
    "RUN --mount=type=cache,target=/root/.cache/go-build go build ./...",
    "ENV GOPATH=/root/go",
    "# mirrors the upstream layout docker/root/usr/bin/entrypoint",
)


@dataclass(frozen=True)
class Allowed:
    """A sanctioned match: where it may appear, which pattern, which text, and why."""

    path_glob: str      # fnmatch pattern on the repo-relative path ("*" also crosses "/")
    pattern: str        # key of PRIVATE_PATTERNS, or "*" for all
    text: str           # regular expression that must fully match the matched text
    why: str            # justification, shown nowhere but required here


ALLOWED: tuple[Allowed, ...] = (
    Allowed("tests/helpers.py", "*", r".*",
            "this file defines the patterns and one sample string per pattern"),
    Allowed("images/*", "root-path", r"/root/(?:\.cache|\.npm|\.m2|\.cargo|\.config|go)",
            "container-internal path: home of the build stage's root user, not a host path"),
    Allowed("images/curl/*", "home-path", r"/home/curl_user",
            "container-internal path: home directory of the image's runtime user"),
    Allowed("images/*", "home-path", r"/home/nonroot",
            "container-internal path: home directory of the distroless nonroot user"),
    Allowed(".claude/skills/*", "home-path", r"/home/(?:curl_user|nonroot)",
            "container-internal path quoted from an image definition"),
)


def _allowed(rel_path: str, name: str, text: str) -> bool:
    return any(fnmatch.fnmatchcase(rel_path, a.path_glob)
               and a.pattern in ("*", name)
               and re.fullmatch(a.text, text)
               for a in ALLOWED)


def private_hits(rel_path: str, text: str,
                 patterns: dict[str, re.Pattern[str]] | None = None,
                 use_allow_list: bool = True) -> list[str]:
    """Return ``path:line: [pattern] matched text`` for every private string in ``text``."""
    hits: list[str] = []
    for name, pattern in (patterns or PRIVATE_PATTERNS).items():
        for match in pattern.finditer(text):
            if use_allow_list and _allowed(rel_path, name, match.group(0)):
                continue
            line = text.count("\n", 0, match.start()) + 1
            hits.append(f"{rel_path}:{line}: [{name}] {match.group(0)}")
    return hits
