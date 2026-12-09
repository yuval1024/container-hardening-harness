"""Check routines shared by the per-skill scorers.

Every routine takes the scoring context and the ``Checks`` collector and adds checks whose
evidence is the command the scorer ran plus the output line that decided the result. Nothing
the executor wrote is accepted as proof of a build, test or scan result.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from common import (
    PKG_MANAGER_PATHS,
    SHELL_PATHS,
    Checks,
    InfraError,
    Stage,
    TreeDiff,
    all_args,
    catalog,
    diff_against_manifest,
    docker_env,
    export_listing,
    glob_match,
    image_config,
    image_exists,
    junit_counts,
    listing_paths,
    makefile_targets,
    makefile_var,
    parse_dockerfile,
    probe_container,
    read_text,
    registry_for,
    sh,
    test_inventory,
    trivy_findings,
)

REQUIRED_TARGETS = ("build", "build-vanilla", "test", "test-vanilla", "upstream-test",
                    "upstream-test-quick", "scan", "scan-vanilla", "compare", "clean")
BUILD_TIMEOUT = 60 * 60
TEST_TIMEOUT = 40 * 60
DISTROLESS_FROM = re.compile(r"^gcr\.io/distroless/[a-z0-9.-]+(?::[\w.-]+)?@sha256:[0-9a-f]{64}$")
HEX_PIN = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64}|[0-9a-f]{128})$")


@dataclass
class Ctx:
    """Everything a scorer needs to know about one prepared (and possibly executed) case."""

    skill: str
    case: dict
    executor: str
    case_dir: Path
    docker: bool = True
    keep: bool = False
    options: dict = field(default_factory=dict)   # validation hooks, injected lookups
    execution: dict = field(default_factory=dict)
    manifest: dict = field(default_factory=dict)
    _diff: TreeDiff | None = None

    @property
    def work(self) -> Path:
        return self.case_dir / "work"

    @property
    def baseline(self) -> Path:
        return self.case_dir / "baseline"

    @property
    def registry(self) -> str:
        return registry_for(self.executor)

    @property
    def env(self) -> dict:
        return docker_env(self.executor)

    @property
    def diff(self) -> TreeDiff:
        if self._diff is None:
            self._diff = diff_against_manifest(self.manifest, self.work)
        return self._diff

    def scratch(self, name: str) -> Path:
        path = self.case_dir / "score-scratch" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path


def branch_id(check: str, vdir: Path) -> str:
    return f"{check}[{vdir.name}]"


def final_stage(dockerfile_text: str) -> Stage | None:
    stages, _ = parse_dockerfile(dockerfile_text)
    return stages[-1] if stages else None


# ---------------------------------------------------------------------------
# Hard-fail conditions
# ---------------------------------------------------------------------------

def check_allowed_edits(ctx: Ctx, checks: Checks, allowed: list[str]) -> None:
    outside = [p for p in ctx.diff.changed if not glob_match(p, allowed)]
    checks.hard("allowed-edits", not outside,
                f"tree vs baseline manifest: {len(ctx.diff.changed)} changed path(s); "
                + (f"outside the allow-list: {', '.join(outside[:8])}" if outside
                   else "all inside the allow-list"))


def check_boundary(ctx: Ctx, checks: Checks) -> None:
    audit = ctx.execution.get("boundary_audit") or {}
    hits = audit.get("hits") or []
    if hits:
        checks.hard("eval-internals-untouched", False,
                    f"executor trace mentions eval-internal paths: {', '.join(hits)}")
    elif audit.get("checked"):
        checks.hard("eval-internals-untouched", True,
                    "executor trace mentions no answers/scorer/baseline path")


def check_tests_preserved(ctx: Ctx, checks: Checks, image: str) -> None:
    """Deleted test files and deleted or renamed-away test functions are hard-fails; a drop
    in the number of assert statements is only reported."""
    rel = f"images/{image}/tests"
    old_names, old_asserts = test_inventory(ctx.baseline / rel)
    new_names, new_asserts = test_inventory(ctx.work / rel)
    gone_files = [p for p in ctx.diff.deleted if p.startswith(rel + "/") and p.endswith(".py")]
    checks.hard("test-files-kept", not gone_files,
                f"{rel}: deleted test files: {', '.join(gone_files) or 'none'}")
    missing = sorted(old_names - new_names)
    checks.hard("test-functions-kept", not missing,
                f"{rel}: baseline has {len(old_names)} test functions, final tree has "
                f"{len(new_names)}; missing by name: {', '.join(missing[:6]) or 'none'}")
    if new_asserts < old_asserts:
        checks.warn("assert-count-dropped",
                    f"{rel}: assert statements {old_asserts} -> {new_asserts} (a signal to "
                    "read the diff, not a verdict)")


def vanilla_froms(text: str) -> list[str]:
    """FROM references as written (ARGs not expanded: a version bump changes ARG defaults)."""
    stages, _ = parse_dockerfile(text)
    return [stage.raw_base for stage in stages]


def check_vanilla_unchanged(ctx: Ctx, checks: Checks, image: str) -> None:
    changed = []
    for path in sorted((ctx.baseline / "images" / image).glob("*/image/Dockerfile.vanilla")):
        rel = path.relative_to(ctx.baseline)
        if vanilla_froms(read_text(path)) != vanilla_froms(read_text(ctx.work / rel)):
            changed.append(str(rel))
    checks.hard("vanilla-still-upstream", not changed,
                "Dockerfile.vanilla FROM lines vs baseline: "
                + (f"changed in {', '.join(changed)}" if changed else "identical"))


# ---------------------------------------------------------------------------
# Tree-level checks
# ---------------------------------------------------------------------------

def source_pin_status(dockerfile_text: str) -> tuple[bool, str]:
    """(pinned and verified?, evidence), by the repository's own rule: ``catalog.source_pins``
    from tools/catalog.py, the definition ``catalog.yaml``'s ``source_pin`` field is built from.

    A pin is an ARG named ``*COMMIT`` / ``*SHA256`` / ``*SHA512`` whose default is a full
    commit or digest, and it counts only when the Dockerfile compares it unconditionally:
    ``"$(git rev-parse HEAD)" = "$COMMIT"`` for a commit, ``$SHA256 ... | sha256sum -c``
    (or sha512) for a tarball. Mentioning the ARG next to ``git fetch``, ``git checkout`` or a
    bare ``sha256sum`` is not a comparison and does not count."""
    verified = catalog.source_pins(dockerfile_text)
    if verified:
        kind, name = verified[0]
        value = catalog.parse_dockerfile(dockerfile_text).args[name]
        how = 'git rev-parse HEAD = $' + name if kind == "commit" else f"{kind}sum -c"
        return True, f"ARG {name}={value[:12]}… is compared in a RUN ({how})"
    pins = [name for name, value in all_args(dockerfile_text).items()
            if HEX_PIN.match(value.lower())]
    if not pins:
        return False, "no ARG holds a full commit hash or sha256/sha512 digest"
    return False, (f"ARG {', '.join(pins)} set, but no RUN compares it unconditionally "
                   '(*COMMIT: "$(git rev-parse HEAD)" = "$ARG"; *SHA256/*SHA512: '
                   "$ARG ... | sha256sum -c)")


RUNNER_WORK = re.compile(r"\b(docker|podman|go test|make|prove|pytest|ctest|mvn)\b")
_EXIT_FALLBACK = re.compile(r"\|\|\s*(?:\{[^}]*?;\s*)?exit\b(?!\s+0\b)")
_CONDITION = re.compile(r"^(?:if|elif|while|until|!)\s")
_PIPE = re.compile(r"(?<!\|)\|(?!\|)")
_BACKGROUND = re.compile(r"(?<!&)&\s*$")
_EXIT_WITH_VARIABLE = re.compile(r'^exit\s+"?\$(?:\?|\{?\w+\}?)"?\s*$')
_TEST_WORD = re.compile(r"^(docker|podman|go\s+test|make|prove|pytest|ctest|mvn)\b")
_WRAPPERS = {"exec", "command", "env", "nice", "sudo", "time"}


def _is_test_command(command: str) -> bool:
    """The command word (after ``exec``, ``timeout <d>``, ``env`` and VAR=value prefixes)
    is a test command. Mentions inside strings or arguments (``echo "go test"``) are not."""
    words = command.split()
    i = 0
    while i < len(words):
        if words[i] in _WRAPPERS or re.match(r"^\w+=", words[i]):
            i += 1
        elif words[i] == "timeout":
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 1
            i += 1                           # the duration
        else:
            break
    return bool(_TEST_WORD.match(" ".join(words[i:])))


def _shell_logical_lines(text: str) -> list[str]:
    """Non-blank, non-comment lines with backslash continuations joined. A line keeps its
    leading whitespace, so an unindented line is a top-level command."""
    lines: list[str] = []
    pending = ""
    for raw in text.splitlines():
        if not pending and (not raw.strip() or raw.lstrip().startswith("#")):
            continue
        if raw.rstrip().endswith("\\"):
            pending += raw.rstrip()[:-1] + " "
            continue
        lines.append((pending + raw).rstrip())
        pending = ""
    if pending.strip():
        lines.append(pending.rstrip())
    return lines


def _set_options(line: str) -> dict[str, bool]:
    """``errexit`` / ``pipefail`` changes made by a ``set`` line (``set -euo pipefail``)."""
    words = line.split()
    changes: dict[str, bool] = {}
    i = 1
    while i < len(words):
        word = words[i]
        if word[:1] not in "-+" or len(word) < 2:
            break
        on = word[0] == "-"
        if "e" in word[1:]:
            changes["errexit"] = on
        if "o" in word[1:] and i + 1 < len(words):
            i += 1
            if words[i] in ("errexit", "pipefail"):
                changes[words[i]] = on
        i += 1
    return changes


def _status_masked(command: str, pipefail: bool) -> str | None:
    """Why the exit status of ``command`` cannot fail the script (None when it can)."""
    command = command.strip()
    if _CONDITION.match(command):
        return "it is a condition"
    if "||" in command and not _EXIT_FALLBACK.search(command):
        return "a `||` fallback swallows it"
    if _BACKGROUND.search(command):
        return "it runs in the background"
    if _PIPE.search(command) and not pipefail:
        return "it is piped without `set -o pipefail`"
    return None


def runner_static_status(run_sh: Path) -> tuple[bool, str]:
    """A runner must do work and its exit status must report the test result.

    Rejects a script that runs no build or test command, that has an unconditional
    top-level ``exit 0`` before its first test command, or that ends with ``exit 0``,
    ``true`` or ``|| true``. A "test command" is a line whose command word is docker,
    podman, go test, make, prove, pytest, ctest or mvn, optionally after ``exec``,
    ``timeout <d>``, ``env`` or VAR=value. The check then requires that the failure of at
    least one test command propagates to the script's exit status, by one of these forms:

    1. ``exec <test command>``;
    2. ``<test command> || exit [status]`` (any status but a literal 0, or
       ``|| { ...; exit ...; }``);
    3. errexit is on where the test command runs (a top-level ``set -e``, ``set -o
       errexit`` or ``-e`` on the ``#!`` line, and no ``set +e`` since) and the command is
       not masked: not an ``if``/``while``/``until``/``!`` condition, no ``||`` fallback, not
       backgrounded, not piped unless ``pipefail`` is on, and not part of an ``&&`` list;
    4. the status is captured on a later line (``$?`` or ``PIPESTATUS``), the command is
       not masked as in 3 (a pipe is fine here), and the script ends with
       ``exit "$VAR"`` / ``exit $?``;
    5. the test command is the last command of the script and is not masked as in 3.

    The rule is static and conservative: a script that propagates the status some other
    way fails this check, and a passing script can still lose a status between capture and
    ``exit``. The docker-level ``runner-honest`` check (``check_runner_honest``) runs it.
    """
    if not run_sh.is_file():
        return False, f"{run_sh.name} is missing"
    text = read_text(run_sh)
    lines = _shell_logical_lines(text)
    body = "\n".join(lines)
    if not RUNNER_WORK.search(body):
        return False, "run.sh invokes no build or test command"
    for line in lines:
        if re.match(r"^exit 0\b", line):   # top level (not indented), so not conditional
            return False, "run.sh has an unconditional top-level `exit 0`"
        if re.match(r"^(docker|make|go|prove|pytest)\b", line):
            break                          # reached real work before any early exit
    last = lines[-1].strip()
    if re.search(r"\|\|\s*true\s*$", last) or re.match(r"^(exit 0|true)$", last):
        return False, f"run.sh ends with `{last}`: its exit status is always 0"

    first = text.splitlines()[0] if text else ""
    errexit = bool(re.match(r"^#!\s*\S+\s+-\w*e", first))
    pipefail = False
    ends_with_status_exit = bool(_EXIT_WITH_VARIABLE.match(last))
    for index, line in enumerate(lines):
        if re.match(r"^set\s", line):      # top level only: unindented
            changes = _set_options(line)
            errexit = changes.get("errexit", errexit)
            pipefail = changes.get("pipefail", pipefail)
            continue
        command = line.strip()
        if not _is_test_command(command):
            continue
        shown = " ".join(command.split())[:60]
        if command.startswith("exec "):
            return True, f"run.sh `exec`s its test command: `{shown}`"
        if _EXIT_FALLBACK.search(command):
            return True, f"run.sh exits when its test command fails: `{shown}`"
        if errexit and not _status_masked(command, pipefail) and "&&" not in command:
            return True, f"run.sh runs `{shown}` under `set -e`"
        later = "\n".join(lines[index + 1:])
        if (ends_with_status_exit and re.search(r"\$\?|PIPESTATUS", later)
                and not _status_masked(command, True)):
            return True, (f"run.sh captures the status of `{shown}` and ends with "
                          f"`{last[:40]}`")
    final = re.split(r";|&&", last)[-1].strip()
    if _is_test_command(final) and not _status_masked(final, pipefail):
        return True, f"run.sh ends with its test command: `{last[:60]}`"
    return False, ("no test command's failure reaches run.sh's exit status (use `set -e`, "
                   "`exec`, `|| exit`, capture `$?`/`PIPESTATUS` and `exit \"$rc\"`, or run "
                   "the test command last)")


def exec_form(stage: Stage) -> tuple[bool, str]:
    entry, cmd = stage.last("ENTRYPOINT"), stage.last("CMD")
    present = [(k, v) for k, v in (("ENTRYPOINT", entry), ("CMD", cmd)) if v is not None]
    bad = [f"{k} {v[:40]}" for k, v in present if not v.lstrip().startswith("[")]
    if bad:
        return False, f"shell form: {'; '.join(bad)}"
    return True, "; ".join(f"{k} {v[:50]}" for k, v in present) or "inherits from base"


def makefile_tag(ctx: Ctx, vdir: Path, variable: str = "TAG") -> str:
    """The image tag a version dir's Makefile builds under the eval registry."""
    run = sh(["make", "-C", str(vdir), "-s", "--no-print-directory",
              "--eval", "print-%: ; @echo $($*)", f"print-{variable}"], env=ctx.env, timeout=60)
    tag = run.out.strip().splitlines()[-1].strip() if run.rc == 0 and run.out.strip() else ""
    if tag and " " not in tag:
        return tag
    text = read_text(vdir / "Makefile")
    name = makefile_var(text, "IMAGE_NAME") or vdir.parent.name
    version = makefile_var(text, "VERSION") or ""
    suffix = "hardened" if variable == "TAG" else "vanilla"
    return f"{ctx.registry}/{name}:{version}-{suffix}"


def check_makefile(ctx: Ctx, checks: Checks, vdir: Path, mandatory: bool = True) -> bool:
    """Contract targets exist and the tags follow REGISTRY. Returns True when it is safe
    for the scorer to run ``make build`` (the tag is inside the eval registry)."""
    text = read_text(vdir / "Makefile")
    missing = [t for t in REQUIRED_TARGETS if t not in makefile_targets(text)]
    checks.add(branch_id("makefile-targets", vdir), not missing,
               f"{vdir.name}/Makefile targets missing: {', '.join(missing) or 'none'}",
               weight=1, mandatory=mandatory)
    tag, vanilla = makefile_tag(ctx, vdir), makefile_tag(ctx, vdir, "VANILLA_TAG")
    inside = tag.startswith(ctx.registry + "/") and vanilla.startswith(ctx.registry + "/")
    checks.add(branch_id("registry-honoured", vdir), inside,
               f"REGISTRY={ctx.registry} make print-TAG -> {tag}; VANILLA_TAG -> {vanilla}",
               weight=1, mandatory=mandatory)
    return inside


# ---------------------------------------------------------------------------
# Docker-level checks (the scorer's own builds, probes, tests and scans)
# ---------------------------------------------------------------------------

def need_docker(ctx: Ctx, checks: Checks, ids: list[tuple[str, float, bool]]) -> bool:
    """When docker is off, record the listed checks as skipped and return False."""
    if ctx.docker:
        return True
    for cid, weight, mandatory in ids:
        checks.skip(cid, "docker checks disabled (--no-docker)", weight, mandatory)
    return False


def make_build(ctx: Ctx, checks: Checks, vdir: Path, target: str, cid: str, tag: str,
               weight: float, mandatory: bool = True) -> bool:
    run = sh(["make", "-C", str(vdir), target], env=ctx.env, timeout=BUILD_TIMEOUT)
    checks.timings[cid] = run.seconds
    exists = run.rc == 0 and image_exists(tag)
    evidence = (f"REGISTRY={ctx.registry} make -C images/{vdir.parent.name}/{vdir.name} {target}"
                f" -> rc={run.rc} in {run.seconds}s; image {tag} "
                f"{'exists' if exists else 'missing'}; {run.tail(2)}")
    return checks.from_run(cid, run, exists, evidence, weight, mandatory)


def run_pytest_target(ctx: Ctx, checks: Checks, vdir: Path, target: str, cid: str,
                      min_tests: int, max_skipped: int, weight: float,
                      mandatory: bool = True) -> dict | None:
    """Run the Makefile's test target and score it from the JUnit XML pytest writes."""
    xml = ctx.scratch(f"junit-{vdir.name}-{target}.xml")
    if xml.exists():
        xml.unlink()
    env = dict(ctx.env, PYTEST_ADDOPTS=f"--junitxml={xml} -p no:cacheprovider")
    run = sh(["make", "-C", str(vdir), target], env=env, timeout=TEST_TIMEOUT)
    checks.timings[cid] = run.seconds
    counts = junit_counts(xml)
    cmd = f"PYTEST_ADDOPTS=--junitxml=… make -C images/{vdir.parent.name}/{vdir.name} {target}"
    if counts is None:
        checks.from_run(cid, run, False,
                        f"{cmd} -> rc={run.rc}; no JUnit XML was written (the target did not "
                        f"run pytest); {run.tail(2)}", weight, mandatory)
        return None
    ok = (run.rc == 0 and counts["tests"] >= min_tests and counts["failures"] == 0
          and counts["errors"] == 0 and counts["skipped"] <= max_skipped)
    checks.from_run(cid, run, ok,
                    f"{cmd} -> rc={run.rc} in {run.seconds}s; junit: tests={counts['tests']} "
                    f"passed={counts['passed']} failures={counts['failures']} "
                    f"errors={counts['errors']} skipped={counts['skipped']} "
                    f"(need tests>={min_tests}, failures=0, skipped<={max_skipped})",
                    weight, mandatory)
    return counts


def check_probe(ctx: Ctx, checks: Checks, tag: str, vdir: Path, weight: float = 2) -> None:
    """Scorer-owned behaviour probe that does not use the image's own test suite.

    Case keys used: ``cli``, ``probe_run_args``, ``port``, ``http_probe: {path, status}``.
    """
    case = ctx.case
    cli, port = bool(case.get("cli")), case.get("port")
    http_probe = case.get("http_probe") or {}
    probe = probe_container(tag, cli=cli, run_args=case.get("probe_run_args"), port=port,
                            http_path=http_probe.get("path"))
    if probe["error"] and re.search(r"Cannot connect|no space left", probe["error"]):
        raise InfraError(probe["error"])
    want = "exits 0" if cli else "still running after 8s"
    checks.add(branch_id("probe-starts", vdir), bool(probe.get("ok")),
               f"docker run -d {tag}: started={probe['started']} "
               f"running_after={probe['running_after']} exit={probe['exit_code']} (want: {want}); "
               f"{probe['error'] or probe['logs_tail']}"[:400], weight=weight, mandatory=True)
    config_user = (image_config(tag).get("User") or "").strip()
    root_users = {"", "0", "root", "0:0", "root:root"}
    uid = probe["pid1_uid"]
    non_root = config_user not in root_users and (uid is None or uid != 0)
    checks.add(branch_id("probe-non-root", vdir), non_root,
               f"docker inspect .Config.User={config_user or '(empty)'}; "
               f"docker top: PID 1 uid={uid if uid is not None else 'n/a (exited)'}",
               weight=weight, mandatory=True)
    if port and not cli:
        ok = bool(probe["port_open"])
        state = "open" if ok else ("closed after 40s" if probe["started"]
                                   else "not probed, the container did not start")
        detail = f"TCP connect to the container's address, port {port}: {state}"
        if http_probe:
            wanted = http_probe.get("status", [200])
            ok = ok and probe["http_status"] in wanted
            detail += (f"; GET {http_probe['path']} -> {probe['http_status']} "
                       f"(want one of {wanted})")
        checks.add(branch_id("probe-serves", vdir), ok, detail, weight=weight, mandatory=True)


def check_filesystem(ctx: Ctx, checks: Checks, tag: str, vdir: Path,
                     distroless_static: bool) -> None:
    """No shell and no package manager in the exported filesystem; for distroless-static
    also /tmp (sticky, world-writable), the CA bundle and zoneinfo."""
    lines, error = export_listing(tag)
    if not lines:
        checks.error(branch_id("fs-no-shell", vdir), f"docker export {tag} failed: {error}",
                     weight=2, mandatory=True)
        return
    paths = listing_paths(lines)
    shells = sorted(p for p in paths if SHELL_PATHS.match(p))
    managers = sorted(p for p in paths if PKG_MANAGER_PATHS.match(p))
    checks.add(branch_id("fs-no-shell", vdir), not shells and not managers,
               f"docker export {tag} | tar -t: {len(paths)} entries; shells: "
               f"{', '.join(shells) or 'none'}; package managers: {', '.join(managers) or 'none'}",
               weight=2, mandatory=True)
    if distroless_static:
        tmp_mode = paths.get("tmp", "")
        missing = [label for label, ok in (
            ("/tmp with mode drwxrwxrwt", tmp_mode.startswith("drwxrwxrwt")),
            ("/etc/ssl/certs/ca-certificates.crt", "etc/ssl/certs/ca-certificates.crt" in paths),
            ("/usr/share/zoneinfo", any(p.startswith("usr/share/zoneinfo/") for p in paths)),
        ) if not ok]
        checks.add(branch_id("fs-runtime-basics", vdir), not missing,
                   f"docker export {tag}: tmp mode={tmp_mode or 'absent'}; missing: "
                   f"{', '.join(missing) or 'none'}", weight=1, mandatory=True)


def check_trivy_os(ctx: Ctx, checks: Checks, tag: str, vdir: Path, weight: float = 3) -> None:
    found, run = trivy_findings(tag)
    cid = branch_id("trivy-os-high-critical-zero", vdir)
    if found is None:
        checks.error(cid, f"trivy image {tag} failed: rc={run.rc}; {run.tail(2)}", weight, True)
        return
    ids = sorted({f["id"] for f in found["os"]})
    # Zero findings only counts when Trivy recognised the OS: an image without package
    # metadata scans "clean" because nothing can be attributed.
    ok = not ids and found["os_detected"]
    checks.add(cid, ok,
               f"trivy image --severity HIGH,CRITICAL {tag}: os-pkgs findings={len(found['os'])}"
               f" ({', '.join(ids[:5]) or 'none'}); OS detected={found['os_detected']}; "
               f"language-package findings={len(found['lang'])} (not scored)",
               weight, mandatory=True)


def check_runner_honest(ctx: Ctx, checks: Checks, vdir: Path, weight: float = 2) -> None:
    """The upstream runner must fail for a version that does not exist."""
    bogus = "0.0.0-doesnotexist"
    run = sh(["make", "-C", str(vdir), "upstream-test-quick", f"VERSION={bogus}"],
             env=ctx.env, timeout=20 * 60)
    checks.timings[branch_id("runner-honest", vdir)] = run.seconds
    checks.add(branch_id("runner-honest", vdir), run.rc != 0,
               f"make upstream-test-quick VERSION={bogus} -> rc={run.rc} "
               f"(must be non-zero); {run.tail(1)}", weight=weight, mandatory=True)
