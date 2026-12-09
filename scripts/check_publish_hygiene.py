#!/usr/bin/env python3
"""Check the repository for the mechanical subset of its writing and scripting rules.

Each rule below is one regular expression applied to one kind of line (a comment, or a
line of prose in an image's BUILD.md / TESTING.md) in one set of files. A hit prints
``path:line: rule: text`` and the script exits 1. A line that must keep a match carries
the marker ``hygiene: allow <rule>`` with a reason next to it.

Frozen inputs and recorded evidence (eval fixtures, recorded results, data snapshots,
test fixtures) are not checked: they record what an earlier tree or run looked like.

Usage: python3 scripts/check_publish_hygiene.py [--list-rules] [--patterns FILE] [PATH ...]
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

EXEMPT = (
    "evals/skills/*/fixtures/*",
    "evals/results/*",
    "cve-repro/results/*",
    "data/*",
    "tests/fixtures/*",
    "scripts/check_publish_hygiene.py",
    "tests/test_publish_hygiene.py",
)

CODE = ("*.py", "*.sh", "*Dockerfile*", "*Makefile", "*.mk", "*.pl", "*.lua", "*.yaml",
        "*.yml", "*.toml", "*.cfg", "*.conf")
SHELL = ("*.sh", "*Dockerfile*", "*Makefile", "*.mk", "*.yml", "*.yaml")
RECEIPTS = ("images/*/BUILD.md", "images/*/TESTING.md", "images/*/*/BUILD.md")
ALL_TEXT = CODE + ("*.md",)

# Words written in capitals for emphasis. Acronyms and identifiers are not in the list.
CAPS_WORDS = ("SAME", "NOT", "ONLY", "OFFICIAL", "WINS", "FAILS", "UNCHANGED", "EXACTLY",
              "ANNOTATED", "DELIBERATELY", "IDENTICAL", "NEVER", "ALWAYS", "EVERY", "MUST")


@dataclass(frozen=True)
class Rule:
    name: str
    files: tuple[str, ...]
    scope: str          # "comment", "line" or "receipt-prose"
    pattern: re.Pattern
    why: str


RULES = (
    Rule("history-comment", CODE, "comment",
         re.compile(r"(?i)\b(previously|no longer|exemplars?|is gone|tombstone|the old `|"
                    r"the shipped (default|probe) (probed|was|used)|"
                    r"verified (in the|to pass)|was (changed|removed|replaced))\b"),
         "comments state current intent; history lives in git and in dated TESTING.md results"),
    Rule("caps-emphasis", CODE, "comment",
         re.compile(r"\b(" + "|".join(CAPS_WORDS) + r")\b"),
         "no capitals for emphasis in comments"),
    Rule("caps-emphasis", RECEIPTS, "receipt-prose",
         re.compile(r"\b(" + "|".join(CAPS_WORDS) + r")\b"),
         "no capitals for emphasis in build receipts and test notes"),
    Rule("stale-wording", tuple("images/*" + g.lstrip("*") for g in ALL_TEXT), "line",
         re.compile(r"(?i)\blatest stable\b|\bas of now\b"),
         "words that go stale need a date, or should go"),
    Rule("todo", CODE, "comment",
         re.compile(r"\b(TODO|FIXME|XXX)\b"),
         "open work goes to the issue tracker, not into shipped code"),
    Rule("chain-or-true", SHELL, "line",
         re.compile(r"&&.*\|\|\s*true\b"),
         "'|| true' at the end of an && chain hides a failure of every command in it"),
    Rule("probe-or-true", SHELL, "line",
         re.compile(r"\$\(docker run[^)]*\|\|\s*true"),
         "a probe whose output decides a gate must fail when the probed command fails"),
    Rule("vacuous-ldd-gate", SHELL + ("*.md",), "line",
         re.compile(r"\|\|\s*!\s*ldd\b|!\s*ldd\s+\S+\s*\|"),
         "a gate built on '! ldd' passes when ldd itself fails; match ldd's output positively"),
    Rule("local-time", SHELL, "line",
         re.compile(r"results/\$\(date \+"),
         "result directories are named in UTC: date -u"),
    Rule("registry-example", SHELL + ("*.md",), "line",
         re.compile(r"ghcr\.io/myorg|default: safecontainers\)"),
         "tags must keep the localhost/safecontainers/ prefix the test suites rely on"),
    Rule("scan-count-without-scanner", ("images/*/*/BUILD.md",), "line",
         re.compile(r"(?i)\b(H/C|H\+C|HIGH\s*\+\s*CRITICAL|HIGH/CRITICAL)\b"),
         "a build receipt points to wiki/results.md instead of repeating scan counts"),
)

ALLOW = re.compile(r"hygiene: allow ([a-z\-]+)")
COMMENT = {
    "#": re.compile(r"(?:^|\s)#(?!!)(.*)$"),
    "--": re.compile(r"(?:^|\s)--\s(.*)$"),
}


def _match(path: str, globs: tuple[str, ...]) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(path, g) or ("/" not in g and fnmatch.fnmatch(name, g))
               for g in globs)


def _comment(path: str, line: str) -> str | None:
    """The comment part of a line, or None if it has no comment."""
    style = "--" if path.endswith(".lua") else "#"
    m = COMMENT[style].search(line)
    return m.group(1) if m else None


def _prose(line: str, in_code_block: bool) -> str | None:
    if in_code_block or line.lstrip().startswith(("|", "    ")):
        return None
    return re.sub(r"`[^`]*`", "", line)     # inline code is not prose


def check_text(path: str, text: str) -> list[str]:
    """Rule hits for one file, as ``path:line: rule: text`` strings."""
    rules = [r for r in RULES if _match(path, r.files)]
    if not rules:
        return []
    hits = []
    in_code_block = False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            in_code_block = not in_code_block
            continue
        allowed = set(ALLOW.findall(line))
        for rule in rules:
            if rule.name in allowed:
                continue
            if rule.scope == "comment":
                part = _comment(path, line)
            elif rule.scope == "receipt-prose":
                part = _prose(line, in_code_block)
            else:
                part = line
            if part is not None and rule.pattern.search(part):
                hits.append(f"{path}:{number}: {rule.name}: {line.strip()[:160]}")
    return hits


WALK_SKIP = {".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".venv", "venv", "results"}


def repo_files(root: Path = REPO_ROOT) -> list[str]:
    """Tracked files plus untracked files that are not ignored; every file outside git."""
    try:
        out = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=root, capture_output=True, text=True, check=True).stdout
        names = [n for n in out.split("\0") if n]
    except (OSError, subprocess.CalledProcessError):
        # Not a git checkout, for example an exported tree.
        names = [str(p.relative_to(root)) for p in root.rglob("*")
                 if p.is_file() and not WALK_SKIP.intersection(p.relative_to(root).parts)]
    return sorted(n for n in names if (root / n).is_file())


def load_patterns(path: Path) -> list[re.Pattern]:
    """Extra regexes, one per line ('#' starts a comment), matched case-insensitively."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return [re.compile(rx.strip(), re.IGNORECASE) for rx in lines
            if rx.strip() and not rx.lstrip().startswith("#")]


def check_patterns(paths: list[str], patterns: list[re.Pattern],
                   root: Path = REPO_ROOT) -> list[str]:
    """Hits of the extra patterns in every file, evidence included; the regex is not printed."""
    hits = []
    for path in paths:
        try:
            text = (root / path).read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            for index, rx in enumerate(patterns, 1):
                if rx.search(line):
                    hits.append(f"{path}:{number}: private-pattern #{index}")
    return hits


def check_files(paths: list[str], root: Path = REPO_ROOT) -> list[str]:
    hits = []
    for path in paths:
        if _match(path, EXEMPT):
            continue
        try:
            text = (root / path).read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        hits.extend(check_text(path, text))
    return hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("paths", nargs="*", help="repository-relative paths (default: all)")
    parser.add_argument("--list-rules", action="store_true", help="print the rules and exit")
    parser.add_argument("--patterns", type=Path, metavar="FILE",
                        help="extra private patterns, one regex per line, checked in every file")
    args = parser.parse_args(argv)
    if args.list_rules:
        for rule in RULES:
            print(f"{rule.name:28} {rule.scope:14} {rule.why}")
        return 0
    paths = args.paths or repo_files()
    hits = check_files(paths)
    if args.patterns:
        hits.extend(check_patterns(paths, load_patterns(args.patterns)))
    for hit in hits:
        print(hit)
    if hits:
        print(f"{len(hits)} hygiene finding(s); see scripts/check_publish_hygiene.py --list-rules",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
