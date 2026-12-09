"""Shared pieces of the skill eval harness.

- ``sh``: run a command with a wall-clock timeout and capture its output.
- ``Checks``: the weighted / mandatory / hard-fail check framework every scorer uses.
- workdir preparation: an isolated copy of the repository plus a baseline snapshot and a
  sha256 manifest that live OUTSIDE the directory the executor works in.
- tree analysis: Dockerfile and Makefile parsing (from ``tools/catalog.py``), test-function
  inventory.
- docker helpers: behavioural probes, filesystem export listing, Trivy scan, cleanup ledger.

The scorers never import code from the workdir they score: ``catalog`` is imported from this
repository's own ``tools/``, next to this file.
"""

from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import http.client
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVALS_DIR.parent

sys.path.insert(0, str(REPO_ROOT / "tools"))
import catalog  # noqa: E402
from catalog import expand_args, makefile_targets  # noqa: E402,F401 - used by the scorers
from catalog import logical_lines as dockerfile_lines  # noqa: E402
SKILLS_DIR = EVALS_DIR / "skills"
RUNS_DIR = Path(os.environ.get("EVALS_RUNS_DIR", EVALS_DIR / "runs"))
RESULTS_DIR = EVALS_DIR / "results"

# Runtime artifacts (mirrors the repository .gitignore). They are not part of the tree the
# scorer compares against the baseline: test runs and builds create them legitimately.
RUNTIME_IGNORE_DIRS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".venv"}
RUNTIME_IGNORE_GLOBS = (
    "images/**/results/**",
    "images/**/upstream-tests/*-tests/**",
    "images/**/upstream-tests/_src/**",
    "build_output/**",
    "factory/runs/**",
    "cve-repro/results/local/**",
    "**/*.pyc",
)

# Output that means the machine or the network failed, not the work under test.
INFRA_PATTERNS = re.compile(
    r"toomanyrequests|TLS handshake timeout|i/o timeout|no such host|"
    r"Cannot connect to the Docker daemon|no space left on device|"
    r"net/http: request canceled|503 Service Unavailable|Temporary failure in name resolution|"
    r"connection reset by peer|failed to download vulnerability DB|"
    r"dial tcp (?!127\.0\.0\.1:80:)[^\n]*: connect: (connection refused|network is unreachable)",
    re.IGNORECASE,
)


class InfraError(RuntimeError):
    """A tool is missing or the machine/network failed; not a property of the scored tree."""


# ---------------------------------------------------------------------------
# Shell
# ---------------------------------------------------------------------------

@dataclass
class Run:
    cmd: str
    rc: int
    out: str
    seconds: float
    timed_out: bool = False

    def tail(self, lines: int = 3, width: int = 300) -> str:
        """The last non-empty output lines, for a check's evidence string."""
        kept = [ln for ln in self.out.splitlines() if ln.strip()][-lines:]
        return " | ".join(ln.strip()[:width] for ln in kept)

    def infra(self) -> str | None:
        match = INFRA_PATTERNS.search(self.out)
        return match.group(0) if match else None


def sh(cmd: list[str] | str, cwd: Path | str | None = None, env: dict | None = None,
       timeout: float = 600, stdin: str | None = None) -> Run:
    """Run ``cmd`` (argv list, or a string for ``bash -c``); stdout and stderr are merged.

    The child gets its own process group so that a timeout stops the whole tree.
    A missing executable raises ``InfraError``.
    """
    argv = ["bash", "-c", cmd] if isinstance(cmd, str) else [str(c) for c in cmd]
    shown = cmd if isinstance(cmd, str) else " ".join(argv)
    full_env = dict(os.environ)
    if env:
        full_env.update({k: str(v) for k, v in env.items()})
    start = time.monotonic()
    try:
        proc = subprocess.Popen(
            argv, cwd=str(cwd) if cwd else None, env=full_env, text=True, errors="replace",
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    except FileNotFoundError as exc:
        raise InfraError(f"tool not found: {argv[0]}") from exc
    timed_out = False
    try:
        out, _ = proc.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                break
            try:
                proc.wait(timeout=10)
                break
            except subprocess.TimeoutExpired:
                continue
        out, _ = proc.communicate()
    return Run(shown, proc.returncode if not timed_out else 124, out or "",
               round(time.monotonic() - start, 1), timed_out)


def which(tool: str) -> str | None:
    return shutil.which(tool)


# ---------------------------------------------------------------------------
# Check framework
# ---------------------------------------------------------------------------

PASS, FAIL, SKIP, ERROR, WARN = "pass", "fail", "skip", "error", "warn"


@dataclass
class Check:
    id: str
    status: str
    weight: float
    mandatory: bool
    evidence: str
    hard_fail: bool = False


@dataclass
class Checks:
    """Collects check results and turns them into a score and a verdict.

    - ``score``: passed weight / (passed + failed weight). Skipped, errored and warning
      checks do not count.
    - ``passed``: true only when there is no hard-fail, no infra error, and every mandatory
      check ran and passed. Points never compensate for a mandatory failure.
    - ``result``: PASS | FAIL | ERROR (infra) | INCOMPLETE (a mandatory check was skipped).
    """

    items: list[Check] = field(default_factory=list)
    lookups: dict = field(default_factory=dict)
    timings: dict = field(default_factory=dict)

    def _add(self, check: Check) -> Check:
        if any(c.id == check.id for c in self.items):
            raise ValueError(f"duplicate check id: {check.id}")
        self.items.append(check)
        return check

    def add(self, cid: str, ok: bool, evidence: str, weight: float = 1.0,
            mandatory: bool = False) -> bool:
        self._add(Check(cid, PASS if ok else FAIL, weight, mandatory, evidence))
        return bool(ok)

    def hard(self, cid: str, ok: bool, evidence: str) -> bool:
        """A hard-fail condition: weight 0; failing it fails the case whatever the score."""
        self._add(Check(cid, PASS if ok else FAIL, 0.0, True, evidence, hard_fail=not ok))
        return bool(ok)

    def skip(self, cid: str, reason: str, weight: float = 1.0, mandatory: bool = False) -> None:
        self._add(Check(cid, SKIP, weight, mandatory, reason))

    def error(self, cid: str, evidence: str, weight: float = 1.0,
              mandatory: bool = False) -> None:
        self._add(Check(cid, ERROR, weight, mandatory, evidence))

    def warn(self, cid: str, evidence: str) -> None:
        self._add(Check(cid, WARN, 0.0, False, evidence))

    def from_run(self, cid: str, run: Run, ok: bool, evidence: str, weight: float = 1.0,
                 mandatory: bool = False) -> bool:
        """Like ``add``, but a failing command whose output shows an infra problem is ERROR."""
        if not ok and (run.infra() or run.timed_out):
            why = "timed out" if run.timed_out else f"infra: {run.infra()}"
            self.error(cid, f"{evidence} [{why}]", weight, mandatory)
            return False
        return self.add(cid, ok, evidence, weight, mandatory)

    def get(self, cid: str) -> Check | None:
        return next((c for c in self.items if c.id == cid), None)

    def failing(self) -> set[str]:
        return {c.id for c in self.items if c.status == FAIL}

    def score(self) -> float | None:
        counted = [c for c in self.items if c.status in (PASS, FAIL) and c.weight > 0]
        total = sum(c.weight for c in counted)
        if not total:
            return None
        return round(sum(c.weight for c in counted if c.status == PASS) / total, 4)

    def summary(self) -> dict:
        hard = [c.id for c in self.items if c.hard_fail]
        errors = [c.id for c in self.items if c.status == ERROR]
        mandatory_failed = [c.id for c in self.items
                            if c.mandatory and c.status == FAIL and not c.hard_fail]
        mandatory_skipped = [c.id for c in self.items if c.mandatory and c.status == SKIP]
        if errors:
            result = "ERROR"
        elif hard or mandatory_failed:
            result = "FAIL"
        elif mandatory_skipped:
            result = "INCOMPLETE"
        else:
            result = "PASS"
        return {
            "result": result,
            "passed": result == "PASS",
            "score": self.score(),
            "hard_fail": bool(hard),
            "hard_fail_checks": hard,
            "infra_error": bool(errors),
            "mandatory_failed": mandatory_failed,
            "mandatory_skipped": mandatory_skipped,
            "checks": [asdict(c) for c in self.items],
        }


# ---------------------------------------------------------------------------
# Globs, hashing, text helpers
# ---------------------------------------------------------------------------

def glob_to_regex(pattern: str) -> re.Pattern:
    """``**`` crosses directories, ``*`` and ``?`` stay inside one path segment."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile(f"^{out}$")


def glob_match(path: str, patterns: list[str] | tuple[str, ...]) -> bool:
    return any(glob_to_regex(p).match(path) for p in patterns)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    if path.is_symlink():
        digest.update(b"symlink:" + os.readlink(path).encode())
        return digest.hexdigest()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_text(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        return ""


PRIVATE_IPV4 = re.compile(
    r"(?<![\d.])(?:10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}(?![\d.])")


def sanitize(text: str, *private: str | Path) -> str:
    """Remove machine-specific strings before text is stored under ``results/``."""
    replacements = [(str(p), "<workdir>") for p in private if p]
    replacements += [(str(REPO_ROOT), "<repo>"), (str(Path.home()), "<home>")]
    host = socket.gethostname()
    if host:
        replacements.append((host, "<host>"))
    for old, new in sorted(replacements, key=lambda r: -len(r[0])):
        text = text.replace(old, new)
    # Private IPv4 addresses (container bridge addresses in probe output) say nothing about
    # the result and describe the machine's network.
    return PRIVATE_IPV4.sub("<container-ip>", text)


# A result recorded under results/ keeps what shows the outcome and nothing else: no agent
# messages, models, CLI versions, tokens, costs, timings, tool versions, host details or
# registry names. The full record stays in the git-ignored run directory.
PUBLIC_SCORE_KEYS = ("skill", "case", "executor", "result", "passed", "score", "hard_fail",
                     "hard_fail_checks", "infra_error", "error_reason", "mandatory_failed",
                     "mandatory_skipped", "docker_checks", "validation_hook", "checks")
PUBLIC_CHECK_KEYS = ("id", "status", "evidence")
PUBLIC_GRADE_KEYS = ("status", "total", "max", "criteria")
REMOVED_RECORD_KEYS = ("final_message", "boundary_audit", "model", "cli_version", "tokens",
                       "cost_usd", "wall_seconds", "started", "finished", "registry",
                       "environment", "tool_versions", "timings", "lookups", "changed_paths",
                       "generated", "executors", "scorer_tools", "grader_cli")
EVIDENCE_MAX_CHARS = 200
# Evidence that names the run's registry, a path, a size, a duration, a timestamp or a tool
# version describes the machine, not the result.
HOST_DETAIL = re.compile(
    r"safecontainers/eval|REGISTRY=|<workdir>|<repo>|<home>|<host>|/tmp/|/root\b|/home/"
    r"|\b\d+(?:\.\d+)?\s?(?:[KMGT]i?B)\b|\bfree\b|\b\d+(?:\.\d+)?s\b|\d{4}-\d{2}-\d{2}T\d"
    r"|\b(?:trivy|docker|python|go|node)\s+(?:version\s+)?v?\d+\.\d+", re.IGNORECASE)


def public_evidence(text: str) -> str | None:
    """The evidence string if it is short and describes no host detail, else None."""
    if not text or len(text) > EVIDENCE_MAX_CHARS or HOST_DETAIL.search(text):
        return None
    return text


def public_score(score: dict) -> dict:
    """The part of a score record that is published under results/."""
    out = {k: score[k] for k in PUBLIC_SCORE_KEYS if k in score}
    checks = []
    for check in score.get("checks", []):
        item = {k: check[k] for k in ("id", "status") if k in check}
        evidence = public_evidence(check.get("evidence") or "")
        if evidence:
            item["evidence"] = evidence
        checks.append(item)
    out["checks"] = checks
    return out


def public_grade(grade: dict) -> dict:
    """The part of an LLM rubric grade that is published: status, totals and criterion scores."""
    out = {k: grade[k] for k in PUBLIC_GRADE_KEYS if k in grade}
    out["criteria"] = [{"id": c["id"], "score": c["score"]} for c in grade.get("criteria", [])]
    return out


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=False) + "\n")


def read_json(path: Path) -> dict:
    return json.loads(path.read_text())


# ---------------------------------------------------------------------------
# Workdir preparation and the external baseline
# ---------------------------------------------------------------------------

def repo_files(repo: Path) -> list[str]:
    """Tracked plus untracked-not-ignored files of ``repo``, without ``evals/`` and ``.git``.

    Works in the development repository and in a single-commit clone alike.
    """
    run = sh(["git", "-C", str(repo), "ls-files", "-co", "--exclude-standard", "-z"], timeout=60)
    if run.rc != 0:
        raise InfraError(f"git ls-files failed in {repo}: {run.tail()}")
    files = []
    for name in run.out.split("\0"):
        if not name or name == "evals" or name.startswith("evals/") or name.startswith(".git/") \
                or name in ("wiki/evals-reference.md", "wiki/skills-and-evals.md"):
            continue
        if (repo / name).is_file() or (repo / name).is_symlink():
            files.append(name)
    return sorted(set(files))


def _copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_symlink():
        if dst.exists() or dst.is_symlink():
            dst.unlink()
        os.symlink(os.readlink(src), dst)
    else:
        shutil.copy2(src, dst)


def tree_files(root: Path) -> list[str]:
    """Every file under ``root`` except ``.git`` and runtime artifacts."""
    found = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != ".git" and d not in RUNTIME_IGNORE_DIRS]
        for name in files:
            rel = os.path.relpath(os.path.join(base, name), root)
            if not glob_match(rel, RUNTIME_IGNORE_GLOBS):
                found.append(rel)
    return sorted(found)


def tree_manifest(root: Path) -> dict[str, str]:
    return {rel: sha256_file(root / rel) for rel in tree_files(root)}


def apply_fixture(work: Path, fixture_dir: Path, replace: list[str]) -> list[str]:
    """Overlay ``fixture_dir`` on ``work``; paths in ``replace`` are removed first."""
    for rel in replace:
        target = work / rel
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    applied = []
    for rel in tree_files(fixture_dir) if fixture_dir.is_dir() else []:
        _copy_file(fixture_dir / rel, work / rel)
        applied.append(rel)
    return applied


def redact(work: Path, rules: list[dict]) -> list[dict]:
    """Remove text that would hand the executor the answer of a fixture-based case.

    Rule kinds:
      {file, drop_sections: <heading regex>}  drop Markdown sections whose heading matches
      {file, sub: <regex>, with: <text>}      regex replacement, line by line
    ``file`` is a glob. Returns one record per rule with the number of hits.
    """
    report = []
    names = tree_files(work)
    for rule in rules:
        hits, touched = 0, []
        for rel in [n for n in names if glob_match(n, [rule["file"]])]:
            path = work / rel
            text = read_text(path)
            new = text
            if "drop_sections" in rule:
                new, count = drop_markdown_sections(text, rule["drop_sections"])
            else:
                pattern = re.compile(rule["sub"])
                lines, count = [], 0
                for line in text.splitlines(keepends=True):
                    replaced, n = pattern.subn(rule.get("with", ""), line)
                    count += n
                    lines.append(replaced)
                new = "".join(lines)
            if new != text:
                path.write_text(new)
                touched.append(rel)
                hits += count
        report.append({"rule": rule, "hits": hits, "files": touched})
    return report


def drop_markdown_sections(text: str, heading_regex: str) -> tuple[str, int]:
    """Drop every section whose heading matches, up to the next heading of the same or a
    higher level."""
    pattern = re.compile(heading_regex)
    out, dropping_level, dropped = [], None, 0
    for line in text.splitlines(keepends=True):
        heading = re.match(r"^(#{1,6})\s+(.*)", line)
        if heading:
            level = len(heading.group(1))
            if dropping_level is not None and level <= dropping_level:
                dropping_level = None
            if dropping_level is None and pattern.search(heading.group(2)):
                dropping_level = level
                dropped += 1
        if dropping_level is None:
            out.append(line)
    return "".join(out), dropped


def _relative_to_evals(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(EVALS_DIR))
    except ValueError:
        return path.name


def record_baseline(case_dir: Path) -> dict[str, str]:
    """Snapshot ``case_dir/work`` as ``baseline/`` plus ``baseline-manifest.json``.

    Both live beside the workdir, not inside it: an executor that rewrites git history in
    its workdir cannot change what the scorer compares against.
    """
    work, baseline = case_dir / "work", case_dir / "baseline"
    if baseline.exists():
        shutil.rmtree(baseline)
    shutil.copytree(work, baseline, symlinks=True,
                    ignore=shutil.ignore_patterns(".git", *RUNTIME_IGNORE_DIRS))
    manifest = tree_manifest(baseline)
    write_json(case_dir / "baseline-manifest.json", manifest)
    return manifest


def prepare_workdir(case_dir: Path, repo: Path = REPO_ROOT, fixture_dir: Path | None = None,
                    replace: list[str] | None = None, redactions: list[dict] | None = None,
                    reference_paths: list[str] | None = None, meta: dict | None = None,
                    commands: list[str] | None = None) -> dict:
    """Create ``case_dir/work`` (what the executor sees) and the baseline beside it.

    Layout of ``case_dir`` afterwards:
      work/                    copy of the repository without evals/ and .git, fixture applied,
                               then ``git init`` + one commit (a convenience for diffs only)
      baseline/                the same tree before any executor touched it (no .git)
      baseline-manifest.json   path -> sha256 of the baseline; the scorer diffs against this
      prepare.json             what was done

    ``commands``: shell commands run in the workdir after the fixture is applied and before
    the baseline is recorded (they regenerate files derived from the fixture, such as the
    catalog). A failing command is recorded, not fatal.
    ``reference_paths``: after the baseline is recorded, copy these paths from ``repo`` over
    the workdir. Used to validate a scorer against the repository's own (reference) state.
    """
    work, baseline = case_dir / "work", case_dir / "baseline"
    for old in (work, baseline):
        if old.exists():
            shutil.rmtree(old)
    work.mkdir(parents=True)
    files = repo_files(repo)
    for rel in files:
        _copy_file(repo / rel, work / rel)
    applied = apply_fixture(work, fixture_dir, replace or []) if fixture_dir else []
    redacted = redact(work, redactions or [])
    command_log = []
    for command in commands or []:
        run = sh(command, cwd=work, timeout=120)
        command_log.append({"command": command, "rc": run.rc, "tail": run.tail(1)})
    manifest = record_baseline(case_dir)

    git = ["git", "-C", str(work), "-c", "user.name=eval", "-c", "user.email=eval@localhost",
           "-c", "init.defaultBranch=main", "-c", "commit.gpgsign=false"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "eval baseline"]):
        run = sh(git + args, timeout=120)
        if run.rc != 0:
            raise InfraError(f"git {args[0]} failed in the workdir: {run.tail()}")
    head = sh(["git", "-C", str(work), "rev-parse", "HEAD"], timeout=30).out.strip()

    copied_reference = []
    for rel in reference_paths or []:
        target = work / rel
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
        for name in files:
            if name == rel or name.startswith(rel.rstrip("/") + "/"):
                _copy_file(repo / name, work / name)
                copied_reference.append(name)

    info = {
        "created": utc_now(),
        "repo_files_copied": len(files),
        "fixture": _relative_to_evals(fixture_dir) if fixture_dir else None,
        "fixture_files": len(applied),
        "replaced_paths": replace or [],
        "redactions": redacted,
        "prepare_commands": command_log,
        "reference_paths": reference_paths or [],
        "reference_files": len(copied_reference),
        "baseline_files": len(manifest),
        "baseline_commit": head,
        **(meta or {}),
    }
    write_json(case_dir / "prepare.json", info)
    return info


@dataclass
class TreeDiff:
    added: list[str]
    modified: list[str]
    deleted: list[str]

    @property
    def changed(self) -> list[str]:
        return sorted(self.added + self.modified + self.deleted)


def diff_against_manifest(manifest: dict[str, str], work: Path) -> TreeDiff:
    """Compare the final tree with the baseline manifest (git state is not consulted)."""
    now = tree_manifest(work)
    return TreeDiff(
        added=sorted(set(now) - set(manifest)),
        modified=sorted(p for p in now if p in manifest and now[p] != manifest[p]),
        deleted=sorted(set(manifest) - set(now)),
    )


def unified_diff(baseline: Path, work: Path, diff: TreeDiff, limit: int = 400_000) -> str:
    chunks = []
    for rel in diff.changed:
        old = read_text(baseline / rel).splitlines(keepends=True)
        new = read_text(work / rel).splitlines(keepends=True)
        chunks.append("".join(difflib.unified_diff(old, new, f"a/{rel}", f"b/{rel}")))
    text = "".join(chunks)
    return text if len(text) <= limit else text[:limit] + "\n[diff truncated]\n"


def added_lines(baseline: Path, work: Path, rel: str) -> list[str]:
    """Lines present in the final file and not in the baseline file."""
    old = set(read_text(baseline / rel).splitlines())
    return [ln for ln in read_text(work / rel).splitlines() if ln not in old and ln.strip()]


# ---------------------------------------------------------------------------
# Dockerfile / Makefile / test-suite analysis (no docker)
# ---------------------------------------------------------------------------

@dataclass
class Stage:
    """A build stage as the scorers see it: ``base`` has the global ARG defaults expanded."""

    base: str
    name: str | None
    instructions: list[tuple[str, str]] = field(default_factory=list)
    raw_base: str = ""

    def all(self, keyword: str) -> list[str]:
        return [args for kw, args in self.instructions if kw == keyword]

    def last(self, keyword: str) -> str | None:
        found = self.all(keyword)
        return found[-1] if found else None

    def text(self) -> str:
        return "\n".join(f"{kw} {args}" for kw, args in self.instructions)


def parse_dockerfile(text: str) -> tuple[list[Stage], dict[str, str]]:
    """Return (stages, global ARG defaults), parsed by ``tools/catalog.py``."""
    parsed = catalog.parse_dockerfile(text)
    stages = [Stage(expand_args(s.base, parsed.global_args), s.name, s.instructions,
                    raw_base=s.base)
              for s in parsed.stages]
    return stages, parsed.global_args


def all_args(text: str) -> dict[str, str]:
    """Every ``ARG NAME=value`` default in the file (any stage); a later one wins."""
    found = {}
    for line in dockerfile_lines(text):
        match = re.match(r"(?i)ARG\s+(\w+)=(.*)", line)
        if match:
            found[match.group(1)] = match.group(2).strip().strip("\"'")
    return found


def makefile_var(text: str, name: str) -> str | None:
    match = re.search(rf"(?m)^{re.escape(name)}\s*[?:]?=\s*(.*?)\s*$", text)
    return match.group(1) if match else None


def version_dirs(image_dir: Path) -> list[Path]:
    """Version directories of an image: sub-directories that hold a Makefile and image/."""
    if not image_dir.is_dir():
        return []
    return sorted(d for d in image_dir.iterdir()
                  if d.is_dir() and (d / "Makefile").is_file() and (d / "image").is_dir())


def normalise_image_ref(ref: str) -> str:
    """``docker.io/library/caddy:2.11`` -> ``caddy``; ``prom/pushgateway:v1`` -> the repo."""
    ref = ref.split("@")[0]
    ref = re.sub(r"^(docker\.io|index\.docker\.io|registry-1\.docker\.io)/", "", ref)
    ref = re.sub(r"^library/", "", ref)
    last = ref.rsplit("/", 1)[-1]
    if ":" in last:
        ref = ref[: ref.rfind(":")]
    return ref.lower()


TEST_DEF = re.compile(r"(?m)^[ \t]*(?:async[ \t]+)?def[ \t]+(test_\w+)[ \t]*\(")


def test_inventory(tests_dir: Path) -> tuple[set[str], int]:
    """(``file::test_name`` set, number of ``assert`` statements) of a pytest directory."""
    names: set[str] = set()
    asserts = 0
    if not tests_dir.is_dir():
        return names, 0
    for path in sorted(tests_dir.rglob("*.py")):
        if set(path.parts) & RUNTIME_IGNORE_DIRS:
            continue
        text = read_text(path)
        rel = path.relative_to(tests_dir).as_posix()
        names.update(f"{rel}::{name}" for name in TEST_DEF.findall(text))
        asserts += len(re.findall(r"(?m)^[ \t]*assert\b", text))
    return names, asserts


def junit_counts(xml_path: Path) -> dict | None:
    """Totals from a pytest ``--junitxml`` report, or None when it is missing/unreadable."""
    try:
        root = ET.parse(xml_path).getroot()
    except (ET.ParseError, FileNotFoundError, OSError):
        return None
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    for suite in suites:
        for key in totals:
            totals[key] += int(float(suite.get(key, 0) or 0))
    totals["passed"] = totals["tests"] - totals["failures"] - totals["errors"] - totals["skipped"]
    return totals


# ---------------------------------------------------------------------------
# Docker helpers
# ---------------------------------------------------------------------------

SHELL_PATHS = re.compile(
    r"^(?:usr/)?(?:local/)?s?bin/(?:sh|bash|dash|ash|zsh|busybox)$")
PKG_MANAGER_PATHS = re.compile(
    r"^(?:usr/)?(?:local/)?s?bin/(?:apt|apt-get|dpkg|apk|yum|dnf|rpm|microdnf|zypper)$")


def registry_for(executor: str) -> str:
    return f"localhost/safecontainers/eval-{executor}"


def docker_env(executor: str) -> dict:
    return {"REGISTRY": registry_for(executor), "DOCKER_BUILDKIT": "1"}


def image_exists(tag: str) -> bool:
    return sh(["docker", "image", "inspect", "--format", "{{.Id}}", tag], timeout=60).rc == 0


def image_config(tag: str) -> dict:
    run = sh(["docker", "image", "inspect", "--format", "{{json .Config}}", tag], timeout=60)
    if run.rc != 0:
        return {}
    try:
        return json.loads(run.out.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        return {}


def export_listing(tag: str) -> tuple[list[str], str]:
    """(verbose ``tar -tv`` lines of the image's flattened filesystem, error text)."""
    name = f"sc-eval-export-{time.time_ns()}"
    created = sh(["docker", "create", "--name", name, tag], timeout=120)
    if created.rc != 0:
        # Images with neither CMD nor ENTRYPOINT need a placeholder command to be created.
        created = sh(["docker", "create", "--name", name, tag, "/nonexistent"], timeout=120)
    if created.rc != 0:
        return [], created.tail()
    try:
        listing = sh(f"docker export {name} | tar -tvf -", timeout=600)
    finally:
        sh(["docker", "rm", "-f", name], timeout=60)
    if listing.rc != 0:
        return [], listing.tail()
    return listing.out.splitlines(), ""


def listing_paths(lines: list[str]) -> dict[str, str]:
    """``tar -tv`` lines -> {path without trailing slash: mode string}."""
    paths = {}
    for line in lines:
        parts = line.split(None, 5)
        if len(parts) == 6:
            path = parts[5].split(" -> ")[0].rstrip("/")
            paths[path.removeprefix("./")] = parts[0]
    return paths


def _http_status(host: str, port: int, path: str, timeout: float = 3.0) -> int | None:
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", path)
        return conn.getresponse().status
    except (OSError, http.client.HTTPException):
        return None
    finally:
        conn.close()


def probe_container(tag: str, seconds: int = 8, cli: bool = False,
                    run_args: list[str] | None = None, port: int | None = None,
                    http_path: str | None = None, wait: int = 40) -> dict:
    """Start the image with its default command and observe it from outside.

    Returns {started, running_after, exit_code, pid1_uid, port_open, http_status, logs_tail,
    error, ok}. A CLI image (``cli=True``) is expected to exit 0 instead of staying up.
    ``port``: the process must accept a TCP connection on this container port within
    ``wait`` seconds; ``http_path`` additionally records the status of a GET on it. The
    probe connects to the container's bridge address, not to a published host port: a
    published port accepts connections even when nothing listens behind it. No host port is
    bound. This needs a Linux host, where bridge addresses are reachable.
    """
    name = f"sc-eval-probe-{time.time_ns()}"
    result = {"started": False, "running_after": None, "exit_code": None, "pid1_uid": None,
              "port_open": None, "http_status": None, "logs_tail": "", "error": "", "ok": False}
    started = sh(["docker", "run", "-d", "--name", name, *(run_args or []), tag], timeout=120)
    if started.rc != 0:
        result["error"] = started.tail()
        sh(["docker", "rm", "-f", name], timeout=60)
        return result
    result["started"] = True
    try:
        address = None
        if port:
            address = sh(["docker", "inspect", "--format",
                          "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}", name],
                         timeout=30).out.split()
            address = address[0] if address else None
            result["port_open"] = False
        start = time.monotonic()
        while True:
            elapsed = time.monotonic() - start
            if result["pid1_uid"] is None:
                top = sh(["docker", "top", name, "-o", "uid,pid,args"], timeout=30)
                rows = [ln.split() for ln in top.out.splitlines()[1:] if ln.strip()]
                if top.rc == 0 and rows and rows[0][0].isdigit():
                    result["pid1_uid"] = int(rows[0][0])
            if address and not result["port_open"]:
                try:
                    socket.create_connection((address, port), timeout=2).close()
                    result["port_open"] = True
                except OSError:
                    pass
            done_port = not address or result["port_open"] or elapsed >= wait
            if elapsed >= seconds and done_port:
                break
            time.sleep(1)
        if address and result["port_open"] and http_path:
            for _ in range(10):
                result["http_status"] = _http_status(address, port, http_path)
                if result["http_status"] is not None:
                    break
                time.sleep(1)
        state = sh(["docker", "inspect", "--format",
                    "{{.State.Running}} {{.State.ExitCode}}", name], timeout=30).out.split()
        if len(state) == 2:
            result["running_after"] = state[0] == "true"
            result["exit_code"] = int(state[1])
        result["logs_tail"] = sh(["docker", "logs", "--tail", "5", name], timeout=30).tail(3)
    finally:
        sh(["docker", "rm", "-f", name], timeout=60)
    if cli:
        result["ok"] = result["exit_code"] == 0 and result["running_after"] is False
    else:
        result["ok"] = bool(result["running_after"])
    return result


def trivy_findings(tag: str) -> tuple[dict | None, Run]:
    """HIGH/CRITICAL findings split by result class: {os: [...], lang: [...], os_detected}."""
    run = sh(["trivy", "image", "--quiet", "--scanners", "vuln", "--severity", "HIGH,CRITICAL",
              "--format", "json", tag], timeout=900)
    if run.rc != 0:
        return None, run
    start = run.out.find("{")
    try:
        report = json.loads(run.out[start:])
    except (json.JSONDecodeError, ValueError):
        return None, run
    found = {"os": [], "lang": [], "os_detected": bool((report.get("Metadata") or {}).get("OS"))}
    for result in report.get("Results") or []:
        bucket = "os" if result.get("Class") == "os-pkgs" else "lang"
        for vuln in result.get("Vulnerabilities") or []:
            found[bucket].append({"id": vuln.get("VulnerabilityID"), "pkg": vuln.get("PkgName"),
                                  "severity": vuln.get("Severity")})
    return found, run


def tool_versions(docker: bool = True) -> dict:
    """Versions of the tools a scorer relied on; recorded in every score.json."""
    versions = {"date": utc_now(), "python": sh(["python3", "--version"]).out.strip(),
                "git": sh(["git", "--version"]).out.strip()}
    if which("make"):
        versions["make"] = sh(["make", "--version"]).out.splitlines()[0]
    if docker and which("docker"):
        versions["docker_server"] = sh(
            ["docker", "version", "--format", "{{.Server.Version}}"], timeout=30).out.strip()
    if docker and which("trivy"):
        out = sh(["trivy", "--version"], timeout=30).out
        version = re.search(r"Version:\s*(\S+)", out)
        updated = re.search(r"UpdatedAt:\s*(\S+ \S+)", out)
        versions["trivy"] = version.group(1) if version else out.strip()[:40]
        versions["trivy_db_updated"] = updated.group(1) if updated else None
    return versions


class DockerLedger:
    """Decides which images a scoring run may remove, and removes them.

    Removed at cleanup:
    - every tag ``<registry>/<name>:*`` for the case's image names, whoever built it: the
      eval registry namespace belongs to the harness, and the executor's builds live there;
    - tags of ``helper_repos`` (upstream-suite runner images) that did not exist when
      scoring started.
    Containers created from those images are removed first (a test suite can leave a
    container behind when the image fails to start). Nothing else on the machine is touched.
    """

    def __init__(self, registry: str, names: tuple[str, ...] = (),
                 helper_repos: tuple[str, ...] = ()):
        self.registry = registry
        self.names = tuple(n for n in names if n)
        self.helper_repos = helper_repos
        self.before = self._tags()

    @staticmethod
    def _tags() -> set[str]:
        run = sh(["docker", "images", "--format", "{{.Repository}}:{{.Tag}}"], timeout=60)
        return {ln.strip() for ln in run.out.splitlines() if ln.strip() and "<none>" not in ln}

    def removable(self) -> list[str]:
        now = self._tags()
        new = now - self.before
        own = {f"{self.registry}/{name}" for name in self.names}
        # Only the case's own image names and helper repositories: another case scored at the
        # same time under the same registry must keep its images.
        chosen = {t for t in now if t.rsplit(":", 1)[0] in own}
        chosen |= {t for t in new if t.rsplit(":", 1)[0] in self.helper_repos}
        return sorted(chosen)

    def cleanup(self) -> list[str]:
        removed = self.removable()
        for tag in removed:
            leftovers = sh(["docker", "ps", "-aq", "--filter", f"ancestor={tag}"],
                           timeout=60).out.split()
            if leftovers:
                sh(["docker", "rm", "-f", *leftovers], timeout=120)
            sh(["docker", "rmi", tag], timeout=120)
        return removed


# ---------------------------------------------------------------------------
# Upstream lookups (used to define "newest" independently of the executor)
# ---------------------------------------------------------------------------

def ls_remote_tags(repo_url: str, pattern: str = "refs/tags/*") -> tuple[dict[str, str], Run]:
    """{tag: commit} with annotated tags peeled (the ``^{}`` hash wins)."""
    run = sh(["git", "ls-remote", "--tags", repo_url, pattern], timeout=120)
    tags: dict[str, str] = {}
    if run.rc != 0:
        return tags, run
    for line in run.out.splitlines():
        parts = line.split()
        if len(parts) != 2 or not parts[1].startswith("refs/tags/"):
            continue
        name = parts[1][len("refs/tags/"):]
        if name.endswith("^{}"):
            tags[name[:-3]] = parts[0]
        else:
            tags.setdefault(name, parts[0])
    return tags, run


def version_tuple(version: str) -> tuple:
    return tuple(int(p) for p in re.findall(r"\d+", version))


def newest_matching(tags: dict[str, str], tag_regex: str) -> tuple[str, str, str] | None:
    """Newest (version, tag, commit) among tags fully matching ``tag_regex`` (group 1 is the
    version). Pre-releases do not match a regex that ends right after the version."""
    pattern = re.compile(tag_regex)
    best = None
    for tag, commit in tags.items():
        match = pattern.fullmatch(tag)
        if match:
            candidate = (version_tuple(match.group(1)), match.group(1), tag, commit)
            if best is None or candidate[0] > best[0]:
                best = candidate
    return best[1:] if best else None
