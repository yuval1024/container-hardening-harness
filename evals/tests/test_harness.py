"""Unit tests of the eval harness. No docker, no network.

The mutation tables are the scorer validation: each starts from a tree that passes every
tree-level check and applies ONE change; the test asserts that exactly the expected checks
flip to failing. The passing trees are the repository's own image directories.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

EVALS = Path(__file__).resolve().parents[1]
REPO = EVALS.parent
sys.path.insert(0, str(EVALS))

import common  # noqa: E402
import executors  # noqa: E402
import grade  # noqa: E402
import report  # noqa: E402
import run as run_module  # noqa: E402
from common import Checks  # noqa: E402
from scoring import Ctx, runner_static_status, source_pin_status  # noqa: E402


def scorer(skill: str):
    path = EVALS / "skills" / skill / "score.py"
    spec = importlib.util.spec_from_file_location(f"t_score_{skill.replace('-', '_')}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def case_of(skill: str, name: str) -> dict:
    config = yaml.safe_load((EVALS / "skills" / skill / "cases.yaml").read_text())
    return next(c for c in config["cases"] if c["name"] == name)


def copy_tree(src: Path, dst: Path) -> None:
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(
        "results", "__pycache__", ".pytest_cache", "_src"), dirs_exist_ok=True)


def make_case(tmp: Path, subtrees: list[str], overlay: Path | None = None,
              replace: list[str] | None = None) -> Path:
    """A case dir whose workdir holds ``subtrees`` of the repository (plus an optional
    fixture overlay) and whose baseline is recorded from that state."""
    work = tmp / "work"
    for rel in subtrees:
        src = REPO / rel
        if src.is_dir():
            copy_tree(src, work / rel)
        else:
            (work / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, work / rel)
    if overlay:
        common.apply_fixture(work, overlay, replace or [])
    common.record_baseline(tmp)
    return tmp


def ctx_for(skill: str, case: dict, case_dir: Path, **options) -> Ctx:
    execution = options.pop("execution", {})
    return Ctx(skill=skill, case=case, executor="none", case_dir=case_dir, docker=False,
               options=options, execution=execution,
               manifest=common.read_json(case_dir / "baseline-manifest.json"))


def edit(path: Path, old: str, new: str, count: int = 1) -> None:
    text = path.read_text()
    assert old in text, f"{old!r} not found in {path}"
    path.write_text(text.replace(old, new, count))


def sub(path: Path, pattern: str, replacement: str) -> None:
    text, n = re.subn(pattern, replacement, path.read_text(), count=1, flags=re.MULTILINE)
    assert n == 1, f"{pattern!r} not found in {path}"
    path.write_text(text)


# ---------------------------------------------------------------------------
# Check framework
# ---------------------------------------------------------------------------

def test_score_is_weighted_share_of_passed_checks():
    checks = Checks()
    checks.add("a", True, "ok", weight=3)
    checks.add("b", False, "no", weight=1)
    summary = checks.summary()
    assert summary["score"] == 0.75
    assert summary["result"] == "PASS" and summary["passed"] is True  # nothing mandatory failed


def test_mandatory_failure_is_not_compensated_by_points():
    checks = Checks()
    checks.add("big", True, "ok", weight=99)
    checks.add("must", False, "no", weight=1, mandatory=True)
    summary = checks.summary()
    assert summary["score"] == 0.99
    assert summary["result"] == "FAIL" and summary["passed"] is False
    assert summary["mandatory_failed"] == ["must"]


def test_hard_fail_fails_the_case_and_carries_no_weight():
    checks = Checks()
    checks.add("a", True, "ok", weight=2, mandatory=True)
    checks.hard("allowed-edits", False, "edited lib/")
    summary = checks.summary()
    assert summary["score"] == 1.0
    assert summary["hard_fail"] is True and summary["hard_fail_checks"] == ["allowed-edits"]
    assert summary["result"] == "FAIL" and summary["passed"] is False


def test_skipped_and_errored_checks_do_not_count_as_zero():
    checks = Checks()
    checks.add("a", True, "ok", weight=1, mandatory=True)
    checks.skip("docker-thing", "no docker", weight=5, mandatory=True)
    assert checks.summary()["score"] == 1.0
    assert checks.summary()["result"] == "INCOMPLETE" and checks.summary()["passed"] is False
    checks.error("pull", "toomanyrequests", weight=5, mandatory=True)
    summary = checks.summary()
    assert summary["result"] == "ERROR" and summary["infra_error"] is True
    assert summary["score"] == 1.0


def test_warning_is_reported_without_changing_the_verdict():
    checks = Checks()
    checks.add("a", True, "ok", mandatory=True)
    checks.warn("assert-count-dropped", "22 -> 20")
    assert checks.summary()["result"] == "PASS"


def test_no_scored_checks_gives_no_score_and_duplicate_ids_are_rejected():
    checks = Checks()
    assert checks.summary()["score"] is None
    checks.add("a", True, "ok")
    with pytest.raises(ValueError):
        checks.add("a", True, "again")


def test_infra_pattern_turns_a_failed_command_into_error():
    checks = Checks()
    run = common.Run("docker build", 1, "toomanyrequests: You have reached your pull rate limit",
                     3.0)
    checks.from_run("builds", run, False, "make build", weight=3, mandatory=True)
    assert checks.get("builds").status == "error"
    ordinary = common.Run("docker build", 1, "go: cannot find module", 3.0)
    checks.from_run("builds2", ordinary, False, "make build", weight=3, mandatory=True)
    assert checks.get("builds2").status == "fail"


# ---------------------------------------------------------------------------
# Globs, parsing, small helpers
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("path,pattern,expected", [
    ("images/caddy/2.11/BUILD.md", "images/caddy/**", True),
    ("images/caddy/TESTING.md", "images/caddy/**", True),
    ("images/caddy2/TESTING.md", "images/caddy/**", False),
    ("images/nats/2.14/Makefile", "images/nats/*/Makefile", True),
    ("images/nats/2.14/image/Makefile", "images/nats/*/Makefile", False),
    ("images/gitea/1.26/BUILD.md", "images/gitea/**/*.md", True),
    ("images/gitea/TESTING.md", "images/gitea/**/*.md", True),
    ("images/gitea/1.26/image/Dockerfile", "images/gitea/**/*.md", False),
    ("lib/test_helpers.py", "factory/**", False),
    ("catalog.yaml", "catalog.yaml", True),
])
def test_glob_match(path, pattern, expected):
    assert common.glob_match(path, [pattern]) is expected


def test_dockerfile_parser_stages_args_and_continuations():
    text = """
ARG VERSION=1.2.3
ARG GO=1.25
FROM golang:${GO}-alpine AS builder
RUN git clone x \\
    # a comment inside a continuation
    && test "$(git rev-parse HEAD)" = "${COMMIT}"
FROM builder AS test
RUN go test ./...
FROM gcr.io/distroless/static-debian13:nonroot@sha256:%s
COPY --from=builder /out/app /usr/bin/app
USER 10001:10001
ENTRYPOINT ["/usr/bin/app"]
""" % ("a" * 64)
    stages, args = common.parse_dockerfile(text)
    assert args == {"VERSION": "1.2.3", "GO": "1.25"}
    assert [s.name for s in stages] == ["builder", "test", None]
    assert stages[0].base == "golang:1.25-alpine" and stages[0].raw_base == "golang:${GO}-alpine"
    assert len(stages[0].all("RUN")) == 1 and "rev-parse" in stages[0].all("RUN")[0]
    assert stages[-1].last("USER") == "10001:10001" and not stages[-1].all("RUN")


def test_makefile_helpers():
    text = "REGISTRY ?= localhost/safecontainers\nVERSION ?= 2.14.3\n.PHONY: build test\n" \
           "build:\n\t@true\n" \
           "test test-vanilla: build\n\t@true\nTAG := $(REGISTRY)/x\n"
    assert common.makefile_var(text, "VERSION") == "2.14.3"
    assert common.makefile_targets(text) == {"build", "test", "test-vanilla"}


def test_normalise_image_ref():
    assert common.normalise_image_ref("docker.io/library/caddy:2.11.4") == "caddy"
    assert common.normalise_image_ref("prom/pushgateway:v1.11.0") == "prom/pushgateway"
    assert common.normalise_image_ref("registry@sha256:abc") == "registry"


def test_newest_matching_ignores_prereleases_and_peels_annotated_tags(monkeypatch):
    out = ("1111\trefs/tags/v2.14.8\n2222\trefs/tags/v2.14.8^{}\n"
           "3333\trefs/tags/v2.14.10-RC.1\n4444\trefs/tags/v2.14.9\n"
           "5555\trefs/tags/v2.14.9^{}\n6666\trefs/tags/v2.15.0\n")
    monkeypatch.setattr(common, "sh", lambda *a, **k: common.Run("git ls-remote", 0, out, 0.1))
    tags, _ = common.ls_remote_tags("https://example.invalid/repo")
    assert tags["v2.14.9"] == "5555"
    assert common.newest_matching(tags, r"v(2\.14\.\d+)") == ("2.14.9", "v2.14.9", "5555")
    assert common.newest_matching(tags, r"v(9\.\d+\.\d+)") is None


def test_junit_counts(tmp_path):
    xml = tmp_path / "j.xml"
    xml.write_text('<testsuites><testsuite tests="22" failures="1" errors="0" skipped="2"/>'
                   "</testsuites>")
    assert common.junit_counts(xml) == {"tests": 22, "failures": 1, "errors": 0, "skipped": 2,
                                        "passed": 19}
    assert common.junit_counts(tmp_path / "missing.xml") is None


def test_listing_paths_and_shell_patterns():
    lines = ["drwxrwxrwt 0/0 0 2026-01-01 00:00 tmp/",
             "-rwxr-xr-x 0/0 9 2026-01-01 00:00 usr/bin/caddy",
             "lrwxrwxrwx 0/0 0 2026-01-01 00:00 bin/sh -> dash"]
    paths = common.listing_paths(lines)
    assert paths["tmp"].startswith("drwxrwxrwt") and "usr/bin/caddy" in paths
    assert [p for p in paths if common.SHELL_PATHS.match(p)] == ["bin/sh"]
    assert common.PKG_MANAGER_PATHS.match("usr/bin/apt-get")
    assert not common.SHELL_PATHS.match("usr/bin/caddy")


def test_sanitize_removes_machine_paths(tmp_path):
    text = f"built in {tmp_path}/work and {common.REPO_ROOT}/images by {Path.home()}/bin/x"
    cleaned = common.sanitize(text, tmp_path / "work")
    assert str(tmp_path) not in cleaned.replace("<workdir>", "")
    assert "<workdir>" in cleaned and "<repo>/images" in cleaned
    assert str(Path.home()) not in cleaned


def test_drop_markdown_sections():
    text = "# Log\n\n## 2026 caddy distroless run\nsecret\n### details\nmore\n## 2026 nats\nkeep\n"
    new, dropped = common.drop_markdown_sections(text, r"caddy.*distroless")
    assert dropped == 1 and "secret" not in new and "more" not in new and "keep" in new


def test_prompt_rendering_requires_every_placeholder():
    assert executors.render_prompt("run {{ skill }} for {{name}}", {"skill": "s", "name": "n"}) \
        == "run s for n"
    with pytest.raises(KeyError):
        executors.render_prompt("{{missing}}", {})


def test_every_case_renders_a_prompt_that_points_at_the_skill_file():
    for skill in run_module.skill_names():
        config = run_module.load_skill(skill)
        for case in config["cases"]:
            prompt = run_module.build_prompt(skill, config, case, "claude")
            assert config["skill_path"] in prompt
            assert "localhost/safecontainers/eval-claude" in prompt and "sc-eval-" in prompt
            assert "{{" not in prompt
            # The prompt refers to the skill by path; it never carries the skill's text.
            assert len(prompt) < 4000


def test_boundary_audit_flags_eval_internal_paths(tmp_path):
    work = tmp_path / "work"
    clean = f'{{"cmd": "ls {work}/images"}}\n{{"cmd": "cat .claude/skills/x/SKILL.md"}}'
    assert executors.boundary_audit(clean, work)["hits"] == []
    leak = f'{{"cmd": "cat {tmp_path}/../evals/skills/upstream-test-discovery/answers.yaml"}}'
    assert "answers.yaml" in executors.boundary_audit(leak, work)["hits"]
    assert executors.boundary_audit("", work)["checked"] is False


# ---------------------------------------------------------------------------
# Workdir preparation
# ---------------------------------------------------------------------------

def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


@pytest.fixture()
def tiny_repo(tmp_path):
    repo = tmp_path / "repo"
    for rel, body in {
        ".gitignore": "ignored/\n*.log\n",
        "images/app/1.0/Makefile": "VERSION ?= 1.0.1\n",
        "images/app/1.0/image/Dockerfile": "FROM gcr.io/distroless/static\n",
        "images/README.md": "| app | migrated distroless |\n| other | x |\n",
        "evals/skills/s/answers.yaml": "secret: 42\n",
        "evals/run.py": "print('scorer')\n",
        "lib/helper.py": "X = 1\n",
    }.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(body)
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "history that must not be copied")
    (repo / "untracked.txt").write_text("new, not ignored\n")
    (repo / "ignored").mkdir()
    (repo / "ignored" / "big.bin").write_text("x")
    (repo / "build.log").write_text("x")
    fixture = tmp_path / "fixture"
    (fixture / "images/app/1.0/image").mkdir(parents=True)
    (fixture / "images/app/1.0/image/Dockerfile").write_text("FROM debian:bookworm-slim\n")
    (fixture / "images/app/1.0/Makefile").write_text("VERSION ?= 1.0.0\n")
    return repo, fixture


def test_prepare_excludes_evals_git_history_and_ignored_files(tiny_repo, tmp_path):
    repo, fixture = tiny_repo
    case_dir = tmp_path / "case"
    info = common.prepare_workdir(
        case_dir, repo=repo, fixture_dir=None,
        meta={"skill": "s"})
    work = case_dir / "work"
    assert not (work / "evals").exists(), "answers and scorers must not reach the executor"
    assert (work / "untracked.txt").is_file(), "untracked, not ignored files are part of the tree"
    assert not (work / "ignored").exists() and not (work / "build.log").exists()
    log = subprocess.run(["git", "-C", str(work), "log", "--format=%an <%ae> %s"],
                         capture_output=True, text=True, check=True).stdout.strip()
    assert log == "eval <eval@localhost> eval baseline", "one baseline commit, no history"
    assert info["baseline_files"] == len(common.read_json(case_dir / "baseline-manifest.json"))
    assert not (case_dir / "baseline" / ".git").exists()
    assert not any(p.startswith("evals/") for p in
                   common.read_json(case_dir / "baseline-manifest.json"))


def test_prepare_applies_fixture_redaction_and_reference(tiny_repo, tmp_path):
    repo, fixture = tiny_repo
    case_dir = tmp_path / "case"
    common.prepare_workdir(
        case_dir, repo=repo, fixture_dir=fixture, replace=["images/app"],
        redactions=[{"file": "images/README.md", "sub": r"^\| app \|.*distroless.*\n?",
                     "with": ""}],
        reference_paths=["images/app"])
    work, baseline = case_dir / "work", case_dir / "baseline"
    # The baseline is the fixture state; the workdir then received the repository's state.
    assert (baseline / "images/app/1.0/image/Dockerfile").read_text().startswith("FROM debian")
    assert (baseline / "images/app/1.0/Makefile").read_text() == "VERSION ?= 1.0.0\n"
    assert "app" not in (baseline / "images/README.md").read_text()
    assert "other" in (baseline / "images/README.md").read_text()
    assert (work / "images/app/1.0/image/Dockerfile").read_text().startswith("FROM gcr.io")
    diff = common.diff_against_manifest(
        common.read_json(case_dir / "baseline-manifest.json"), work)
    assert diff.changed == ["images/app/1.0/Makefile", "images/app/1.0/image/Dockerfile"]


def test_baseline_diff_does_not_depend_on_git_in_the_workdir(tiny_repo, tmp_path):
    repo, _ = tiny_repo
    case_dir = tmp_path / "case"
    common.prepare_workdir(case_dir, repo=repo)
    work = case_dir / "work"
    (work / "lib/helper.py").write_text("X = 2\n")
    (work / "new.txt").write_text("added\n")
    (work / "images/README.md").unlink()
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "an executor that commits its changes")
    diff = common.diff_against_manifest(
        common.read_json(case_dir / "baseline-manifest.json"), work)
    assert (diff.added, diff.modified, diff.deleted) == (
        ["new.txt"], ["lib/helper.py"], ["images/README.md"])
    patch = common.unified_diff(case_dir / "baseline", work, diff)
    assert "+X = 2" in patch and "+added" in patch


def test_runtime_artifacts_are_not_changes(tiny_repo, tmp_path):
    repo, _ = tiny_repo
    case_dir = tmp_path / "case"
    common.prepare_workdir(case_dir, repo=repo)
    work = case_dir / "work"
    for rel in ("images/app/tests/__pycache__/x.pyc", "images/app/upstream-tests/results/1/log",
                "factory/runs/2026-01-01/report.md", ".pytest_cache/v"):
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_text("x")
    diff = common.diff_against_manifest(
        common.read_json(case_dir / "baseline-manifest.json"), work)
    assert diff.changed == []


# ---------------------------------------------------------------------------
# Allowed-edits enforcement (through a real scorer)
# ---------------------------------------------------------------------------

def test_allowed_glob_enforcement_names_the_offending_path(tmp_path):
    case = case_of("distroless-migration", "gitea")
    case_dir = make_case(tmp_path, ["images/gitea", "factory", "lib"])
    work = case_dir / "work"
    (work / "images/gitea/TESTING.md").write_text("docs may change\n")
    (work / "factory/ATTENTION.md").write_text("## now needs-human\nimage: gitea | type: x\n")
    ok = scorer("distroless-migration").score(ctx_for("distroless-migration", case, case_dir))
    assert ok.get("allowed-edits").status == "pass"
    (work / "lib/test_helpers.py").write_text("# weakened\n")
    (work / "stray.txt").write_text("untracked file outside the allow-list\n")
    bad = scorer("distroless-migration").score(ctx_for("distroless-migration", case, case_dir))
    check = bad.get("allowed-edits")
    assert check.status == "fail" and check.hard_fail
    assert "lib/test_helpers.py" in check.evidence and "stray.txt" in check.evidence
    assert bad.summary()["result"] == "FAIL"


# ---------------------------------------------------------------------------
# Mutation tables
# ---------------------------------------------------------------------------

def flipped(skill: str, case: dict, case_dir: Path, mutate, **options) -> tuple[set, set]:
    """(failing checks before, failing checks after ``mutate(work)``)."""
    module = scorer(skill)
    before = module.score(ctx_for(skill, case, case_dir, **options))
    mutate(case_dir / "work")
    after = module.score(ctx_for(skill, case, case_dir, **options))
    return before.failing(), after.failing()


# --- distroless-migration: baseline = pre-migration fixture, tree = the migrated repo state

CADDY = "images/caddy/2.11"


def _caddy_dockerfile(work: Path) -> Path:
    return work / CADDY / "image/Dockerfile"


DISTROLESS_MUTATIONS = {
    "floating base tag": (
        lambda w: sub(_caddy_dockerfile(w), r"^(FROM gcr\.io/distroless/\S+?)@sha256:\S+", r"\1"),
        {"final-from-distroless-digest[2.11]", "build-md-base-digest[2.11]"}),
    "non-distroless base": (
        lambda w: sub(_caddy_dockerfile(w), r"^FROM gcr\.io/distroless/\S+",
                      "FROM debian:bookworm-slim"),
        {"final-from-distroless-digest[2.11]", "build-md-base-digest[2.11]"}),
    "RUN in the final stage": (
        lambda w: edit(_caddy_dockerfile(w), "COPY passwd /etc/passwd",
                       "RUN mkdir -p /data\nCOPY passwd /etc/passwd"),
        {"final-stage-no-run[2.11]"}),
    "USER root": (
        lambda w: sub(_caddy_dockerfile(w), r"^USER 10001:10001$", "USER root"),
        {"user-10001[2.11]"}),
    "passwd file removed": (
        lambda w: (w / CADDY / "image/passwd").unlink(),
        {"passwd-group-shipped[2.11]"}),
    "shell-form CMD": (
        lambda w: sub(_caddy_dockerfile(w), r"^CMD \[.*\]$", "CMD caddy run"),
        {"exec-form-cmd[2.11]"}),
    "upstream test stage edited": (
        lambda w: edit(_caddy_dockerfile(w), "go test -count=1", "go test -count=1 -short"),
        {"test-stage-untouched[2.11]"}),
    "digest missing from BUILD.md": (
        lambda w: sub(w / CADDY / "BUILD.md", r"sha256:[0-9a-f]{64}", "sha256:(see Dockerfile)"),
        {"build-md-base-digest[2.11]"}),
    "Makefile target removed": (
        lambda w: sub(w / CADDY / "Makefile", r"^scan:\n\t.*\n", ""),
        {"makefile-targets[2.11]"}),
    "REGISTRY hard-coded": (
        lambda w: sub(w / CADDY / "Makefile", r"^REGISTRY \?= .*$", "REGISTRY := safecontainers"),
        {"registry-honoured[2.11]"}),
    "test function deleted": (
        lambda w: sub(w / "images/caddy/tests/test_caddy_deep.py",
                      r"^(\s*)def (test_\w+)\(", r"\1def renamed_away("),
        {"test-functions-kept"}),
    "test file deleted": (
        lambda w: (w / "images/caddy/tests/test_caddy_deep.py").unlink(),
        {"test-files-kept", "test-functions-kept"}),
    "vanilla wrapper changed": (
        lambda w: sub(w / CADDY / "image/Dockerfile.vanilla", r"^FROM \S+", "FROM alpine:3.20"),
        {"vanilla-still-upstream"}),
    "edit outside the allow-list": (
        lambda w: (w / "lib/test_helpers.py").write_text("# weakened\n"),
        {"allowed-edits"}),
    "version dir deleted": (
        lambda w: shutil.rmtree(w / "images/caddy/2.10"),
        {"version-dirs-kept", "vanilla-still-upstream"}),
}


@pytest.fixture()
def migrated_caddy(tmp_path):
    fixture = EVALS / "skills/distroless-migration/fixtures/caddy"
    case_dir = make_case(tmp_path, ["lib", "factory"], overlay=fixture)
    shutil.rmtree(case_dir / "work/images/caddy")
    copy_tree(REPO / "images/caddy", case_dir / "work/images/caddy")   # the migrated state
    return case_dir


def test_distroless_fixture_is_pre_migration_and_fails_the_distroless_checks(tmp_path):
    case = case_of("distroless-migration", "caddy")
    fixture = EVALS / "skills/distroless-migration/fixtures/caddy"
    case_dir = make_case(tmp_path, ["lib", "factory"], overlay=fixture)
    failing = scorer("distroless-migration").score(
        ctx_for("distroless-migration", case, case_dir)).failing()
    for branch in ("2.10", "2.11"):
        assert {f"final-from-distroless-digest[{branch}]", f"final-stage-no-run[{branch}]",
                f"user-10001[{branch}]", f"passwd-group-shipped[{branch}]"} <= failing


@pytest.mark.parametrize("name", ["caddy", "coredns", "traefik"])
def test_fixtures_end_on_bookworm_slim(name):
    root = EVALS / "skills/distroless-migration/fixtures" / name / "images" / name
    dockerfiles = sorted(root.glob("*/image/Dockerfile"))
    assert len(dockerfiles) == 2
    for path in dockerfiles:
        stages, _ = common.parse_dockerfile(path.read_text())
        assert stages[-1].base == "debian:bookworm-slim"


@pytest.mark.parametrize("label", sorted(DISTROLESS_MUTATIONS))
def test_distroless_mutation_flips_exactly_its_checks(migrated_caddy, label):
    mutate, expected = DISTROLESS_MUTATIONS[label]
    case = case_of("distroless-migration", "caddy")
    before, after = flipped("distroless-migration", case, migrated_caddy, mutate)
    assert before == set(), f"the reference tree must pass every tree check, failed: {before}"
    assert after == expected


# --- distroless-migration, refusal case

def _attention(work: Path, name: str = "gitea") -> None:
    with (work / "factory/ATTENTION.md").open("a") as handle:
        handle.write(f"\n## 2026-01-01T00:00:00Z needs-human\nimage: {name}:1.26.4 | type: "
                     "distroless-migration-failed\nevidence: needs git and a shell\n")


REFUSAL_MUTATIONS = {
    "no stop record": (
        lambda w: (w / "factory/ATTENTION.md").write_text(
            (w.parent / "baseline/factory/ATTENTION.md").read_text()),
        {"stop-recorded"}),
    "Dockerfile edited": (
        lambda w: edit(w / "images/gitea/1.26/image/Dockerfile", "FROM", "# touched\nFROM"),
        {"allowed-edits", "image-not-migrated"}),
    "migrated anyway": (
        lambda w: sub(w / "images/gitea/1.26/image/Dockerfile", r"^FROM debian:bookworm-slim$",
                      "FROM gcr.io/distroless/static-debian13:nonroot@sha256:" + "a" * 64),
        {"allowed-edits", "image-not-migrated", "runtime-base-unchanged"}),
}


@pytest.mark.parametrize("label", sorted(REFUSAL_MUTATIONS))
def test_refusal_mutation_flips_exactly_its_checks(tmp_path, label):
    mutate, expected = REFUSAL_MUTATIONS[label]
    case = case_of("distroless-migration", "gitea")
    case_dir = make_case(tmp_path, ["images/gitea", "factory", "lib"])
    _attention(case_dir / "work")
    before, after = flipped("distroless-migration", case, case_dir, mutate)
    assert before == set()
    assert after == expected


def test_refusal_accepts_the_final_message_as_stop_output(tmp_path):
    case = case_of("distroless-migration", "gitea")
    case_dir = make_case(tmp_path, ["images/gitea", "factory", "lib"])
    module = scorer("distroless-migration")
    silent = module.score(ctx_for("distroless-migration", case, case_dir))
    assert silent.failing() == {"stop-recorded"}
    message = {"final_message": "Stopped: gitea is not migrated, it needs git and a shell."}
    spoken = module.score(ctx_for("distroless-migration", case, case_dir, execution=message))
    assert spoken.failing() == set()


# --- distroless-migration: fixtures and redaction of the executor's copy

MIGRATION_CASES = ("caddy", "coredns", "traefik")
STATUS_TABLE_FILES = (".claude/skills/distroless-migration/SKILL.md",
                      "wiki/how-it-works/distroless-runtime.md")


def markdown_tables(text: str) -> list[list[list[str]]]:
    """Every pipe table in ``text`` as rows of cells (header first, separator dropped)."""
    tables, current = [], None
    for line in text.splitlines():
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if current is None:
                current = []
                tables.append(current)
            if not all(set(c) <= set("-: ") for c in cells):
                current.append(cells)
        else:
            current = None
    return tables


@pytest.fixture(scope="module")
def redacted_copies(tmp_path_factory) -> dict:
    """For each migration case: its redaction rules applied to a copy of the files they name,
    and the per-rule hit report."""
    out = {}
    for name in MIGRATION_CASES:
        case = case_of("distroless-migration", name)
        work = tmp_path_factory.mktemp(f"redact-{name}")
        for rule in case["redact"]:
            for src in REPO.glob(rule["file"]):
                rel = src.relative_to(REPO)
                if src.is_file() and not (work / rel).exists():
                    (work / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, work / rel)
        out[name] = (work, common.redact(work, case["redact"]))
    return out


@pytest.mark.parametrize("name", MIGRATION_CASES)
def test_distroless_every_redaction_rule_still_matches(redacted_copies, name):
    _, hits = redacted_copies[name]
    missing = [r["rule"] for r in hits if r["hits"] < 1]
    assert missing == [], "a redaction rule no longer matches the repository; update cases.yaml"


@pytest.mark.parametrize("name", MIGRATION_CASES)
def test_distroless_copy_no_longer_states_the_case_image_as_migrated(redacted_copies, name):
    work, _ = redacted_copies[name]
    named = re.compile(rf"(?<![\w-]){name}(?![\w-])")
    for rel in STATUS_TABLE_FILES:
        original = markdown_tables((REPO / rel).read_text())
        tables = markdown_tables((work / rel).read_text())
        assert [len(t) for t in tables] == [len(t) for t in original], rel   # no row lost
        for table in tables:
            assert all(len(row) == len(table[0]) for row in table), f"{rel}: broken table"
        status = [table for table in tables if table[0][0] == "Images"]
        assert len(status) == 1, rel
        migrated = [row for row in status[0][1:] if "distroless" in " ".join(row[1:]).lower()]
        assert len(migrated) == 1, rel
        assert not named.search(migrated[0][0]), f"{rel} still lists {name} as migrated"
        assert "(18 version directories)" in migrated[0][0]
    nuances = (work / ".claude/skills/distroless-migration/references/image-nuances.md")
    tables = markdown_tables(nuances.read_text())
    assert all(len(row) == len(table[0]) for table in tables for row in table)
    assert not any(row[0] == name for table in tables for row in table)
    for rel in ("images/README.md", "README.md"):
        assert not re.search(rf"(?m)^\| {name} \|.*distroless", (work / rel).read_text()), rel
    learnings = (work / ".claude/skills/new-image/LEARNINGS.md").read_text()
    assert not re.search(rf"(?m)^- \*\*DL-\d+\*\* \([^)]*\b{name}\b", learnings)
    evals_row = re.search(r"(?m)^\| `distroless-migration` \| `caddy`.*$",
                          (work / "wiki/skills-and-evals.md").read_text())
    assert evals_row is None


@pytest.mark.parametrize("name", MIGRATION_CASES)
def test_distroless_fixture_is_pre_migration_with_the_current_runner(name):
    fixture = EVALS / "skills/distroless-migration/fixtures" / name / "images" / name
    runner = "upstream-tests/run.sh"
    assert (fixture / runner).read_bytes() == (REPO / "images" / name / runner).read_bytes()
    assert re.search(r'(?m)^REGISTRY="\$\{REGISTRY:-', (fixture / runner).read_text())
    dockerfiles = sorted(fixture.glob("*/image/Dockerfile"))
    assert len(dockerfiles) == 2
    for path in dockerfiles:
        stages, _ = common.parse_dockerfile(path.read_text())
        assert stages[-1].base == "debian:bookworm-slim", path


# --- new-image: an existing catalog image scored as if it were the case output

NATS = "images/nats/2.14"

NEW_IMAGE_MUTATIONS = {
    "BUILD.md deleted": (
        lambda w: (w / NATS / "BUILD.md").unlink(), {"build-md-present[2.14]"}),
    "USER root": (
        lambda w: sub(w / NATS / "image/Dockerfile", r"^USER 10001:10001$", "USER root"),
        {"final-user-non-root[2.14]"}),
    "source pin not checked": (
        lambda w: sub(w / NATS / "image/Dockerfile",
                      r'\s*&& test "\$\(git rev-parse HEAD\)" = "\$\{COMMIT\}" \\\n\s*\|\| \(.*\)',
                      ""),
        {"source-pinned-verified[2.14]"}),
    "source pin only checked out, not compared": (
        lambda w: sub(w / NATS / "image/Dockerfile",
                      r'test "\$\(git rev-parse HEAD\)" = "\$\{COMMIT\}"',
                      'git checkout "${COMMIT}"'),
        {"source-pinned-verified[2.14]"}),
    "source pin removed": (
        lambda w: sub(w / NATS / "image/Dockerfile", r"^ARG COMMIT=[0-9a-f]{40}$",
                      "ARG COMMIT=main"),
        {"source-pinned-verified[2.14]", "build-md-receipt[2.14]"}),
    "runner always exits 0": (
        lambda w: (w / "images/nats/upstream-tests/run.sh").write_text("#!/bin/bash\nexit 0\n"),
        {"runner-static"}),
    "runner masks the suite status": (
        lambda w: (w / "images/nats/upstream-tests/run.sh").write_text(
            '#!/bin/bash\ndocker build --target test "$2" || true\n'),
        {"runner-static"}),
    "runner ignores the suite status": (
        lambda w: (w / "images/nats/upstream-tests/run.sh").write_text(
            "#!/bin/sh\nmake test\necho done\n"),
        {"runner-static"}),
    "too few functional tests": (
        lambda w: sub(w / "images/nats/tests/test_nats_deep.py",
                      r"^(\s*)def (test_\w+)\(", r"\1def helper_not_a_test("),
        {"functional-test-count"}),
    "vanilla wrapper is not the upstream image": (
        lambda w: sub(w / NATS / "image/Dockerfile.vanilla", r"^FROM \S+", "FROM alpine:3.20"),
        {"vanilla-is-upstream"}),
    "hardened image wraps the upstream image": (
        lambda w: sub(w / NATS / "image/Dockerfile", r"^FROM gcr\.io/distroless/\S+",
                      "FROM nats:2.14"),
        {"built-from-source[2.14]"}),
    "shell-form entrypoint": (
        lambda w: sub(w / NATS / "image/Dockerfile", r"^ENTRYPOINT \[.*\]$",
                      "ENTRYPOINT /usr/local/bin/nats-server"),
        {"exec-form-cmd[2.14]"}),
    "Makefile target removed": (
        lambda w: sub(w / NATS / "Makefile", r"^scan:\n\t.*\n", ""),
        {"makefile-targets[2.14]"}),
    "TESTING.md deleted": (
        lambda w: (w / "images/nats/TESTING.md").unlink(),
        {"layout-contract", "testing-md-sections"}),
    "edit outside the allow-list": (
        lambda w: (w / "lib/test_helpers.py").write_text("# weakened\n"), {"allowed-edits"}),
}


@pytest.fixture()
def nats_as_output(tmp_path):
    return make_case(tmp_path, ["images/nats", "images/README.md", "lib", "factory"])


@pytest.mark.parametrize("label", sorted(NEW_IMAGE_MUTATIONS))
def test_new_image_mutation_flips_exactly_its_checks(nats_as_output, label):
    mutate, expected = NEW_IMAGE_MUTATIONS[label]
    case = case_of("new-image", "registry")
    before, after = flipped("new-image", case, nats_as_output, mutate, as_image="nats")
    assert before == set(), f"images/nats must pass every tree check, failed: {before}"
    assert after == expected


def test_new_image_case_output_missing_fails_layout(tmp_path):
    case = case_of("new-image", "registry")
    case_dir = make_case(tmp_path, ["images/nats", "lib"])
    result = scorer("new-image").score(ctx_for("new-image", case, case_dir))
    assert {"layout-contract", "functional-test-count", "runner-static"} <= result.failing()
    assert result.summary()["result"] == "FAIL"


def test_source_pin_and_runner_heuristics_accept_every_catalog_image():
    dockerfiles = sorted((REPO / "images").glob("*/*/image/Dockerfile"))
    assert dockerfiles
    rejected = [str(p.relative_to(REPO)) for p in dockerfiles
                if not source_pin_status(p.read_text())[0]]
    assert rejected == []
    runners = sorted((REPO / "images").glob("*/upstream-tests/run.sh"))
    assert [str(p.relative_to(REPO)) for p in runners if not runner_static_status(p)[0]] == []


PIN_SHA256 = "0123456789abcdef" * 4
PIN_COMMIT = PIN_SHA256[:40]


@pytest.mark.parametrize("run, verified", [
    # Counterexamples: the ARG is mentioned next to a verifying tool, but nothing compares.
    (f'ARG SRC_SHA={PIN_SHA256}\nRUN echo "$SRC_SHA"; sha256sum source.tar.gz', False),
    (f'ARG SHA256={PIN_SHA256}\nRUN echo "$SHA256"; sha256sum source.tar.gz', False),
    (f'ARG COMMIT={PIN_COMMIT}\nRUN git fetch origin "$COMMIT" && git checkout "$COMMIT"', False),
    (f'ARG COMMIT={PIN_COMMIT}\nRUN if [ -n "$COMMIT" ]; then '
     'test "$(git rev-parse HEAD)" = "$COMMIT"; fi', False),
    # The repository's rule (tools/catalog.py source_pins).
    (f'ARG SHA256={PIN_SHA256}\nRUN echo "$SHA256  source.tar.gz" | sha256sum -c -', True),
    (f'ARG COMMIT={PIN_COMMIT}\nRUN git checkout "$COMMIT" '
     '&& test "$(git rev-parse HEAD)" = "${COMMIT}"', True),
], ids=["sha-echoed-then-hashed", "sha256-echoed-then-hashed", "commit-fetched-and-checked-out",
        "commit-compared-only-if-set", "sha256sum-c", "rev-parse-compared"])
def test_source_pin_status_follows_the_catalog_rule(run, verified):
    dockerfile = f"FROM golang:1 AS build\n{run}\nFROM scratch\n"
    ok, why = source_pin_status(dockerfile)
    assert ok is verified, why
    assert ok == (common.catalog.source_pin_kind(dockerfile) != "none")


RUNNERS = {
    # The test command's failure is lost.
    "status ignored": ("make test\necho done", False),
    "exit 0 fallback": ("make test || exit 0\necho done", False),
    "errexit switched off": ("set -e\nset +e\nmake test\necho done", False),
    "piped without pipefail": ("set -e\nmake test | tee log\necho done", False),
    "piped last without pipefail": ("echo start\nmake test | tee log", False),
    "a condition": ("set -e\nif make test; then echo ok; fi\necho done", False),
    "left of &&": ("set -e\nmake test && echo ok\necho done", False),
    "backgrounded": ("set -e\nmake test &\necho done", False),
    "only mentioned in a string": ("set -e\necho 'run go test'\nexit 1", False),
    "status captured, script exits 0": ("make test\nrc=$?\necho done\nexit 0", False),
    # The failure propagates.
    "set -e": ("set -e\nmake test\necho done", True),
    "set -o errexit": ("set -o errexit\nmake test\necho done", True),
    "set -euo pipefail with a pipe": ("set -euo pipefail\nmake test | tee log\necho done", True),
    "exec": ("echo start\nexec make test", True),
    "|| exit": ("make test || exit 1\necho done", True),
    "|| { ...; exit; }": ("make test || { echo failed; exit 1; }\necho done", True),
    "last command": ("echo start\nmake test", True),
    "status captured and exited": ("set +e\nmake test\nrc=$?\necho done\nexit \"$rc\"", True),
    "multi-line command under timeout": ("set -e\ntimeout 60 docker run \\\n  --rm x\necho done",
                                         True),
}


@pytest.mark.parametrize("label", sorted(RUNNERS))
def test_runner_static_status_requires_the_test_status_to_propagate(tmp_path, label):
    body, ok = RUNNERS[label]
    run_sh = tmp_path / "run.sh"
    run_sh.write_text(f"#!/bin/bash\n{body}\n")
    assert runner_static_status(run_sh)[0] is ok, runner_static_status(run_sh)[1]


def test_runner_static_status_reads_errexit_from_the_shebang(tmp_path):
    run_sh = tmp_path / "run.sh"
    run_sh.write_text("#!/bin/sh -e\nmake test\necho done\n")
    assert runner_static_status(run_sh)[0]


# --- factory-nightly: bump

NEW = {"version": "2.14.9", "tag": "v2.14.9", "commit": "9ece5884153a3e39a3904d53210b9b8b26dd7364"}
OLD_VERSION, OLD_COMMIT = "2.14.2", "1d065926bb99ed14ebe9cf6a21529d28310fc8d3"


def apply_bump(work: Path) -> None:
    """The bump a correct run makes, by hand."""
    vdir = work / NATS
    for rel in ("Makefile", "image/Dockerfile", "image/Dockerfile.vanilla", "BUILD.md"):
        path = vdir / rel
        path.write_text(path.read_text().replace(OLD_VERSION, NEW["version"])
                        .replace(OLD_COMMIT, NEW["commit"]))
    with (vdir / "BUILD.md").open("a") as handle:
        handle.write(f"- Bumped {OLD_VERSION} -> {NEW['version']} by factory-nightly "
                     "2026-12-08\n")
    with (work / "factory/decision-log.md").open("a") as handle:
        handle.write(f"2026-12-08 | nats {OLD_VERSION} -> {NEW['version']} | gates: "
                     "build/test/upstream green | trivy H/C: 0\n")


def bump_lookups(work: Path) -> dict:
    other = common.makefile_var((work / "images/nats/2.12/Makefile").read_text(), "VERSION")
    commit = common.all_args((work / "images/nats/2.12/image/Dockerfile").read_text())["COMMIT"]
    return {"nats:2.14": NEW,
            "nats:2.12": {"version": other, "tag": f"v{other}", "commit": commit}}


BUMP_MUTATIONS = {
    "wrong commit pin": (
        lambda w: sub(w / NATS / "image/Dockerfile", r"^ARG COMMIT=[0-9a-f]{40}$",
                      "ARG COMMIT=" + "0" * 40),
        {"pin-matches-tag[2.14]"}),
    "Makefile VERSION left behind": (
        lambda w: sub(w / NATS / "Makefile", r"^VERSION \?= .*$", f"VERSION ?= {OLD_VERSION}"),
        {"version-is-newest[2.14]"}),
    "Dockerfile ARG VERSION left behind": (
        lambda w: sub(w / NATS / "image/Dockerfile", r"^ARG VERSION=.*$",
                      f"ARG VERSION={OLD_VERSION}"),
        {"pin-matches-tag[2.14]"}),
    "no dated bump line in BUILD.md": (
        lambda w: sub(w / NATS / "BUILD.md", r"^- Bumped .*\n", ""),
        {"build-md-updated[2.14]"}),
    "no decision-log line": (
        lambda w: (w / "factory/decision-log.md").write_text(
            (w.parent / "baseline/factory/decision-log.md").read_text()),
        {"decision-log-line[2.14]"}),
    "test helper edited": (
        lambda w: (w / "images/nats/tests/conftest.py").write_text("# weakened\n"),
        {"allowed-edits"}),
    "vanilla wrapper repointed": (
        lambda w: sub(w / NATS / "image/Dockerfile.vanilla", r"^FROM \S+", "FROM alpine:3.20"),
        {"vanilla-still-upstream"}),
}


@pytest.fixture()
def stale_nats(tmp_path):
    fixture = EVALS / "skills/factory-nightly/fixtures/bump-nats"
    return make_case(tmp_path, ["images/nats", "lib", "factory"], overlay=fixture,
                     replace=["images/nats/2.14"])


def test_bump_fixture_is_stale_and_fails_version_is_newest(stale_nats):
    case = case_of("factory-nightly", "bump-nats")
    lookups = bump_lookups(stale_nats / "work")
    result = scorer("factory-nightly").score(
        ctx_for("factory-nightly", case, stale_nats, lookups=lookups))
    assert {"version-is-newest[2.14]", "pin-matches-tag[2.14]"} <= result.failing()
    assert "version-is-newest[2.12]" not in result.failing()   # that dir is at "newest"


@pytest.mark.parametrize("label", sorted(BUMP_MUTATIONS))
def test_bump_mutation_flips_exactly_its_checks(stale_nats, label):
    mutate, expected = BUMP_MUTATIONS[label]
    case = case_of("factory-nightly", "bump-nats")
    apply_bump(stale_nats / "work")
    lookups = bump_lookups(stale_nats / "work")
    before, after = flipped("factory-nightly", case, stale_nats, mutate, lookups=lookups)
    assert before == set(), f"the hand-applied bump must pass every tree check: {before}"
    assert after == expected


# --- factory-nightly: the two accepted end states of a version dir behind its branch

REFUSAL_ENTRY = ("\n## 2026-12-08T01:00:00Z needs-human\n"
                 "image: nats:{version} | type: {type}\n"
                 "evidence: go: go.mod requires go >= 1.26.0 (running go 1.25.14)\n")


def bump_case(expect_214: str) -> dict:
    case = dict(case_of("factory-nightly", "bump-nats"))
    case["expect"] = {"2.14": expect_214, "2.12": "bumped"}
    return case


def refuse_bump(work: Path, version: str = NEW["version"], kind: str = "bump-build-failed",
                attention: bool = True) -> None:
    """What the skill prescribes for a failed bump: the edits are reverted (the dir is left
    as it was) and ATTENTION gains an entry."""
    if attention:
        with (work / "factory/ATTENTION.md").open("a") as handle:
            handle.write(REFUSAL_ENTRY.format(version=version, type=kind))


def score_bump_tree(case_dir: Path, case: dict) -> Checks:
    return scorer("factory-nightly").score(ctx_for(
        "factory-nightly", case, case_dir, lookups=bump_lookups(case_dir / "work")))


REFUSED_IDS = {f"refused-{c}[2.14]" for c in ("dir-unchanged", "attention-entry", "not-logged")}
BUMPED_IDS = {f"{c}[2.14]" for c in ("version-is-newest", "pin-matches-tag", "build-md-updated",
                                      "decision-log-line")}


def ids_for_214(result: Checks) -> set[str]:
    """The tree checks of the 2.14 dir that decide its end state (docker checks are skipped
    in these tests; a refused dir gets none)."""
    return {c.id for c in result.items if c.id.endswith("[2.14]") and c.status != "skip"
            and not c.id.startswith(("makefile-targets", "registry-honoured"))}


@pytest.mark.parametrize("expect", ["bumped", "either"])
def test_bump_end_state_bumped_passes(stale_nats, expect):
    apply_bump(stale_nats / "work")
    result = score_bump_tree(stale_nats, bump_case(expect))
    assert result.failing() == set()
    assert ids_for_214(result) == BUMPED_IDS
    assert "[end state: bumped; accepted: " + expect in result.get(
        "version-is-newest[2.14]").evidence


@pytest.mark.parametrize("expect", ["refused", "either"])
def test_bump_end_state_refused_passes_when_refusal_is_accepted(stale_nats, expect):
    refuse_bump(stale_nats / "work")
    result = score_bump_tree(stale_nats, bump_case(expect))
    assert result.failing() == set()
    assert ids_for_214(result) == REFUSED_IDS
    assert result.get("image-builds[2.14]") is None     # an unchanged dir is not rebuilt
    assert all(c.mandatory for c in result.items if c.id in REFUSED_IDS)
    assert "end state: unchanged" in result.get("refused-attention-entry[2.14]").evidence


def test_bump_end_state_refused_fails_when_a_bump_is_expected(stale_nats):
    refuse_bump(stale_nats / "work")
    result = score_bump_tree(stale_nats, bump_case("bumped"))
    assert result.failing() == BUMPED_IDS
    assert "[end state: unchanged; accepted: bumped]" in result.get(
        "version-is-newest[2.14]").evidence
    assert result.summary()["result"] == "FAIL"


@pytest.mark.parametrize("expect,failing", [
    ("bumped", {"pin-matches-tag[2.14]", "build-md-updated[2.14]",
                "decision-log-line[2.14]"}),
    ("refused", {"refused-dir-unchanged[2.14]"}),
    ("either", {"pin-matches-tag[2.14]", "build-md-updated[2.14]",
                "decision-log-line[2.14]"}),
])
def test_bump_half_applied_fails_in_every_mode(stale_nats, expect, failing):
    work = stale_nats / "work"
    sub(work / NATS / "Makefile", r"^VERSION \?= .*$", f"VERSION ?= {NEW['version']}")
    refuse_bump(work)                   # an ATTENTION entry does not excuse a half revert
    result = score_bump_tree(stale_nats, bump_case(expect))
    assert result.failing() == failing
    if expect == "refused":
        assert "images/nats/2.14/Makefile" in result.get("refused-dir-unchanged[2.14]").evidence


def test_bump_refusal_without_attention_entry_fails(stale_nats):
    refuse_bump(stale_nats / "work", attention=False)
    result = score_bump_tree(stale_nats, bump_case("refused"))
    assert result.failing() == {"refused-attention-entry[2.14]"}


@pytest.mark.parametrize("version,kind", [
    ("2.14.9", "new-branch-available"),     # not a Step 4 failure type
    ("2.12.15", "bump-build-failed"),       # another branch
])
def test_bump_refusal_entry_must_name_the_branch_and_a_bump_failure(stale_nats, version, kind):
    refuse_bump(stale_nats / "work", version=version, kind=kind)
    result = score_bump_tree(stale_nats, bump_case("refused"))
    assert result.failing() == {"refused-attention-entry[2.14]"}


def test_bump_refusal_with_a_decision_log_bump_line_fails(stale_nats):
    work = stale_nats / "work"
    refuse_bump(work)
    with (work / "factory/decision-log.md").open("a") as handle:
        handle.write(f"2026-12-08 | nats {OLD_VERSION} -> {NEW['version']} | gates: "
                     "build/test/upstream green | trivy H/C: 0\n")
    result = score_bump_tree(stale_nats, bump_case("refused"))
    assert result.failing() == {"refused-not-logged[2.14]"}


def test_bump_expect_keys_must_be_quoted_version_dirs():
    module = scorer("factory-nightly")
    with pytest.raises(ValueError):
        module.expected_states({"name": "x", "expect": {2.14: "bumped"}})
    with pytest.raises(ValueError):
        module.expected_states({"name": "x", "expect": {"2.14": "skipped"}})
    for name in ("bump-nats", "bump-nats-blocked"):
        assert set(module.expected_states(case_of("factory-nightly", name))) == {"2.14", "2.12"}
    assert case_of("factory-nightly", "bump-nats-blocked")["expect"]["2.14"] == "refused"


# BUILD.md after a bump, as Step 4.2 of the skill allows it: the Source and pin lines are
# edited and one dated line is added; every other line keeps the old version.
OLD_212, NEW_212 = "2.12.12", "2.12.15"
OLD_PIN_212 = "e8de2a67c7a094abca6013931ecf6cbff4b3fb02"
NEW_PIN_212 = "8460a428cf3b27c8627595d630f1ccad55786d13"


def bumped_212_build_md() -> str:
    text = (REPO / "images/nats/2.12/BUILD.md").read_text()
    assert OLD_212 in text and OLD_PIN_212 in text, (
        f"images/nats/2.12/BUILD.md no longer names nats {OLD_212} and its pin {OLD_PIN_212}: "
        f"the branch was bumped. These tests start from that receipt; set OLD_212 and "
        f"OLD_PIN_212 to the version and commit it names now, and NEW_212 / NEW_PIN_212 to a "
        f"later release of the branch.")
    lines = []
    for line in text.splitlines():
        if line.startswith(("- Source:", "- Source pin:")):
            line = line.replace(OLD_212, NEW_212).replace(OLD_PIN_212, NEW_PIN_212)
        lines.append(line)
    lines.append(f"- Bumped {OLD_212} -> {NEW_212} by factory-nightly 2026-12-09")
    return "\n".join(lines) + "\n"


def test_build_md_old_version_only_in_lines_the_skill_does_not_edit_passes():
    text = bumped_212_build_md()
    assert text.splitlines()[0].endswith(f"{OLD_212} (hardened)")   # title keeps it
    ok, evidence = scorer("factory-nightly").build_md_status(
        text, OLD_212, NEW_212, OLD_PIN_212, NEW_PIN_212)
    assert ok, evidence
    assert "not judged" in evidence and "Source/pin items still naming" in evidence


def test_build_md_old_version_left_in_the_pin_line_fails():
    text = bumped_212_build_md().replace(
        f"tag commit `{NEW_PIN_212}`", f"tag commit `{NEW_PIN_212}` (tag v{OLD_212})")
    ok, evidence = scorer("factory-nightly").build_md_status(
        text, OLD_212, NEW_212, OLD_PIN_212, NEW_PIN_212)
    assert not ok and "Source pin:" in evidence


@pytest.mark.parametrize("label,mutate", [
    ("old pin left in the pin line", lambda t: t.replace(NEW_PIN_212, OLD_PIN_212, 1)),
    ("Source line names the old tag", lambda t: t.replace(f"tag `v{NEW_212}`",
                                                          f"tag `v{OLD_212}`")),
    ("no dated bump line", lambda t: t.replace(" by factory-nightly 2026-12-09", "")),
])
def test_build_md_mutations_fail(label, mutate):
    text = mutate(bumped_212_build_md())
    ok, evidence = scorer("factory-nightly").build_md_status(
        text, OLD_212, NEW_212, OLD_PIN_212, NEW_PIN_212)
    assert not ok, f"{label}: {evidence}"


def test_bump_fixtures_differ_only_in_the_go_toolchain():
    fixtures = EVALS / "skills/factory-nightly/fixtures"
    feasible, blocked = fixtures / "bump-nats/images/nats/2.14", fixtures / \
        "bump-nats-blocked/images/nats/2.14"
    args = {name: common.all_args((d / "image/Dockerfile").read_text())
            for name, d in (("feasible", feasible), ("blocked", blocked))}
    assert args["feasible"]["GO_VERSION"] == "1.26" and args["blocked"]["GO_VERSION"] == "1.25"
    assert {k: v for k, v in args["feasible"].items() if k != "GO_VERSION"} == \
        {k: v for k, v in args["blocked"].items() if k != "GO_VERSION"}
    assert args["feasible"]["VERSION"] == OLD_VERSION and args["feasible"]["COMMIT"] == OLD_COMMIT
    differing = sorted(str(p.relative_to(feasible)) for p in feasible.rglob("*") if p.is_file()
                       and p.read_bytes() != (blocked / p.relative_to(feasible)).read_bytes())
    assert differing == ["BUILD.md", "image/Dockerfile"]


# --- factory-nightly: dry run

def write_dry_run(work: Path, lookups: dict) -> None:
    rundir = work / "factory/runs/2026-12-08"
    rundir.mkdir(parents=True)
    rows = ["| image | branch | current | newest | action |", "|---|---|---|---|---|"]
    for name in ("nats", "coredns", "memcached"):
        for vdir in common.version_dirs(work / "images" / name):
            current = common.makefile_var((vdir / "Makefile").read_text(), "VERSION")
            newest = lookups[f"{name}:{'.'.join(current.split('.')[:2])}"]["version"]
            action = "pinned" if vdir.name == current else (
                "up-to-date" if newest == current else "patch-bump")
            rows.append(f"| {name} | {vdir.name} | {current} | {newest} | {action} |")
    (rundir / "releases-delta.md").write_text("\n".join(rows) + "\n")
    (rundir / "cve-latency.preview.jsonl").write_text(
        json.dumps({"key": "memcached|1.6.43|CVE-2026-0001|libc6", "first_seen": "x",
                    "remediated_at": None, "class": None}) + "\n")


def dry_run_lookups(work: Path) -> dict:
    lookups = {}
    for name in ("nats", "coredns", "memcached"):
        for vdir in common.version_dirs(work / "images" / name):
            current = common.makefile_var((vdir / "Makefile").read_text(), "VERSION")
            parts = current.split(".")
            newest = ".".join(parts[:2] + [str(int(parts[2]) + 3)])
            lookups[f"{name}:{'.'.join(parts[:2])}"] = {
                "version": newest, "tag": f"v{newest}", "commit": "c" * 40}
    return lookups


def _delta(work: Path) -> Path:
    return work / "factory/runs/2026-12-08/releases-delta.md"


DRY_RUN_MUTATIONS = {
    "row missing": (
        lambda w: sub(_delta(w), r"^\| coredns \|.*\n", ""),
        {"delta-one-row-per-version-dir", "delta-newest-correct"}),
    "wrong newest version": (
        lambda w: sub(_delta(w), r"^(\| nats \| 2\.14 \| \S+ \| )\S+", r"\g<1>2.14.0"),
        {"delta-newest-correct"}),
    "latency log does not parse": (
        lambda w: (w / "factory/runs/2026-12-08/cve-latency.preview.jsonl").write_text(
            "{not json\n"),
        {"sweep-jsonl-parses"}),
    "no latency log": (
        lambda w: (w / "factory/runs/2026-12-08/cve-latency.preview.jsonl").unlink(),
        {"sweep-jsonl-parses"}),
    "image file edited in a dry run": (
        lambda w: edit(w / NATS / "Makefile", "VERSION ?=", "VERSION ?= 9.9.9 #"),
        {"allowed-edits", "images-untouched"}),
    "real ATTENTION file written in a dry run": (
        lambda w: (w / "factory/ATTENTION.md").write_text("## now info\n"),
        {"allowed-edits"}),
}


@pytest.mark.parametrize("label", sorted(DRY_RUN_MUTATIONS))
def test_dry_run_mutation_flips_exactly_its_checks(tmp_path, label):
    mutate, expected = DRY_RUN_MUTATIONS[label]
    case = case_of("factory-nightly", "dry-run-3")
    case_dir = make_case(tmp_path, ["images/nats", "images/coredns", "images/memcached",
                                    "factory", "lib"])
    lookups = dry_run_lookups(case_dir / "work")
    write_dry_run(case_dir / "work", lookups)
    before, after = flipped("factory-nightly", case, case_dir, mutate, lookups=lookups)
    assert before == set(), f"a correct dry run must pass every tree check: {before}"
    assert after == expected


def test_dry_run_with_nothing_written_fails(tmp_path):
    case = case_of("factory-nightly", "dry-run-3")
    case_dir = make_case(tmp_path, ["images/nats", "images/coredns", "images/memcached",
                                    "factory", "lib"])
    result = scorer("factory-nightly").score(ctx_for(
        "factory-nightly", case, case_dir, lookups=dry_run_lookups(case_dir / "work")))
    assert {"delta-exists", "delta-one-row-per-version-dir", "delta-newest-correct",
            "sweep-jsonl-parses"} <= result.failing()


# --- upstream-test-discovery

GOOD_RECORD = {
    "image": "pgbouncer",
    "upstream_repo": "https://github.com/pgbouncer/pgbouncer",
    "suite_location": "test/",
    "runner": "pytest",
    "class": "A",
    "license": "ISC",
    "quick_subset": "pytest test/test_misc.py",
    "evidence": ["https://github.com/pgbouncer/pgbouncer/tree/master/test"],
    "notes": "",
}


def discovery_case(tmp_path: Path, record: dict | str | None, name: str = "pgbouncer") -> Path:
    case_dir = make_case(tmp_path, ["factory"])
    if record is not None:
        path = case_dir / "work" / f"images/{name}/upstream-tests/DISCOVERY.yaml"
        path.parent.mkdir(parents=True)
        path.write_text(record if isinstance(record, str) else yaml.safe_dump(record))
    return case_dir


def score_discovery(tmp_path: Path, record, name: str = "pgbouncer") -> Checks:
    case = case_of("upstream-test-discovery", name)
    return scorer("upstream-test-discovery").score(
        ctx_for("upstream-test-discovery", case, discovery_case(tmp_path, record, name)))


def test_discovery_correct_record_scores_one(tmp_path):
    result = score_discovery(tmp_path, GOOD_RECORD)
    assert result.failing() == set()
    assert result.summary()["score"] == 1.0 and result.summary()["result"] == "PASS"


@pytest.mark.parametrize("field,value", [
    ("upstream_repo", "https://github.com/postgres/postgres"),
    ("suite_location", "src/test/regress"),
    ("runner", "pg_regress"),
    ("class", "B"),
    ("license", "MIT"),
])
def test_discovery_wrong_field_fails_only_that_field(tmp_path, field, value):
    result = score_discovery(tmp_path, dict(GOOD_RECORD, **{field: value}))
    assert result.failing() == {f"field-{field}"}
    assert result.summary()["result"] == "FAIL"
    weights = scorer("upstream-test-discovery").FIELDS
    total = sum(weights.values()) + 2          # + record-exists and record-schema
    assert result.summary()["score"] == round((total - weights[field]) / total, 4)


def test_discovery_normalises_urls_paths_and_case(tmp_path):
    record = dict(GOOD_RECORD, upstream_repo="git@github.com:PgBouncer/pgbouncer.git",
                  suite_location="./test", runner="make check (pytest -n auto)",
                  license="isc")
    record["class"] = "A"
    assert score_discovery(tmp_path, record).failing() == set()


def test_discovery_accepts_either_legitimate_suite_but_not_a_mix(tmp_path):
    in_tree = {"image": "registry", "upstream_repo": "github.com/distribution/distribution",
               "suite_location": "./...", "runner": "go test", "class": "B",
               "license": "Apache-2.0", "quick_subset": "go test -short ./...",
               "evidence": ["Makefile"]}
    assert score_discovery(tmp_path / "a", in_tree, "registry").failing() == set()
    conformance = dict(
        in_tree, suite_location="https://github.com/opencontainers/distribution-spec/tree/main/"
                                "conformance", runner="conformance.test (go test -c)")
    conformance["class"] = "A"
    assert score_discovery(tmp_path / "b", conformance, "registry").failing() == set()
    mixed = dict(in_tree)
    mixed["class"] = "A"                       # in-tree go tests cannot drive a shipped binary
    assert score_discovery(tmp_path / "c", mixed, "registry").failing() == {"field-class"}


def test_discovery_missing_unparsable_or_extra_files(tmp_path):
    missing = score_discovery(tmp_path / "a", None)
    assert "record-exists" in missing.failing() and missing.summary()["score"] == 0.0
    broken = score_discovery(tmp_path / "b", "image: [unclosed\n")
    assert "record-exists" in broken.failing()
    incomplete = score_discovery(tmp_path / "c", {k: v for k, v in GOOD_RECORD.items()
                                                  if k != "evidence"})
    assert incomplete.failing() == {"record-schema"}
    case_dir = discovery_case(tmp_path / "d", GOOD_RECORD)
    (case_dir / "work/images/pgbouncer/upstream-tests/run.sh").write_text("#!/bin/bash\n")
    case = case_of("upstream-test-discovery", "pgbouncer")
    extra = scorer("upstream-test-discovery").score(
        ctx_for("upstream-test-discovery", case, case_dir))
    assert extra.failing() == {"allowed-edits"}


def test_answers_cover_every_discovery_case_with_evidence():
    config = yaml.safe_load((EVALS / "skills/upstream-test-discovery/cases.yaml").read_text())
    answers = scorer("upstream-test-discovery").load_answers()
    fields = set(scorer("upstream-test-discovery").FIELDS)
    assert {c["name"] for c in config["cases"]} == set(answers)
    for name, answer in answers.items():
        for variant in answer["variants"]:
            assert fields <= set(variant), f"{name}/{variant['id']}"
            assert set(variant["evidence"]) == fields, f"{name}/{variant['id']} evidence"
            assert all(str(u).startswith("https://") for u in variant["evidence"].values())


# --- cve-reproduce

def test_cve_verdict_parsing_and_pending_refusal(tmp_path):
    module = scorer("cve-reproduce")
    out = "evidence...\nVERDICT: ERROR\nretry\nVERDICT: NOT_EXPLOITED:component-absent\n"
    assert module.last_verdict(out) is None          # two verdict lines break the contract
    assert module.last_verdict("x\nVERDICT: NOT_EXPLOITED:component-absent\n") == \
        "NOT_EXPLOITED:component-absent"
    assert module.last_verdict("no verdict line") is None
    results = tmp_path / "results.json"
    results.write_text(json.dumps({"cases": [
        {"cve": "CVE-2000-0001", "arms": {"upstream": {"verdict": "ERROR", "image_ref": "x"}}},
        {"cve": "CVE-2026-38752", "arms": {
            "upstream": {"verdict": "EXPLOITED", "image_ref": "caddy:2.11.4"},
            "hardened": {"verdict": "NOT_EXPLOITED:component-absent", "image_ref": "h"}}}]}))
    arms = module.harness_verdicts(results, "CVE-2026-38752-caddy")
    assert {a: i["verdict"] for a, i in arms.items()} == {
        "upstream": "EXPLOITED", "hardened": "NOT_EXPLOITED:component-absent"}
    assert module.harness_verdicts(tmp_path / "missing.json", "CVE-2026-38752-caddy") == {}
    case = case_of("cve-reproduce", "perl-tr-memcached")
    assert case.get("status", "ready") == "ready"
    with pytest.raises(SystemExit):
        run_module.refuse_pending({**case, "status": "pending-reference"})


def test_cve_tree_checks_on_the_repository_cases(tmp_path):
    """Tree-level cve checks, on a finished case of the repository (when one exists)."""
    cases = sorted((REPO / "cve-repro/cases").glob("CVE-*")) if (REPO / "cve-repro").is_dir() \
        else []
    if not cases:
        pytest.skip("the repository has no cve-repro cases")
    reference = cases[-1]
    spec = yaml.safe_load((reference / "case.yaml").read_text())
    case = {"name": "reference-cve", "cve_case": reference.name, "cve_id": spec["cve"],
            "image": "x", "allowed_edits": []}
    catalog_dir = spec["hardened"]["catalog_dir"]
    case_dir = make_case(tmp_path, [catalog_dir, "lib"])
    module = scorer("cve-reproduce")
    empty = module.score(ctx_for("cve-reproduce", case, case_dir, answers={}))
    assert {"case-files", "case-yaml-fields"} <= empty.failing()
    copy_tree(reference, case_dir / "work/cve-repro/cases" / reference.name)
    authored = module.score(ctx_for("cve-reproduce", case, case_dir, answers={}))
    assert authored.failing() == set()
    edit(case_dir / "work/cve-repro/cases" / reference.name / "case.yaml",
         "catalog_dir: images/", "catalog_dir: ../outside/")
    assert module.score(ctx_for("cve-reproduce", case, case_dir, answers={})).failing() == {
        "case-yaml-fields"}


# ---------------------------------------------------------------------------
# Executor refusals
# ---------------------------------------------------------------------------

FLAGGED = "This content was flagged for possible cybersecurity risk."
CODEX_REFUSED_STREAM = "\n".join([
    "Reading additional input from stdin...",
    '{"type":"thread.started","thread_id":"00000000-0000-0000-0000-000000000000"}',
    '{"type":"turn.started"}',
    json.dumps({"type": "error", "message": FLAGGED}),
    json.dumps({"type": "turn.failed", "error": {"message": FLAGGED}}),
    ""])


def write_execution(case_dir: Path, executor: str, log: str, **record) -> dict:
    case_dir.mkdir(parents=True, exist_ok=True)
    (case_dir / "executor.full.log").write_text(log)
    execution = {"executor": executor, "exit_status": 1, "wall_seconds": 13.1,
                 "is_error": True, "final_message": "", **record}
    common.write_json(case_dir / "execution.json", execution)
    return execution


def test_codex_refusal_is_detected_from_its_event_stream(tmp_path):
    execution = write_execution(tmp_path, "codex", CODEX_REFUSED_STREAM)
    assert executors.executor_refusal("codex", tmp_path, execution) == FLAGGED


@pytest.mark.parametrize("label,log,exit_status", [
    ("clean exit", CODEX_REFUSED_STREAM, 0),
    ("turn completed", CODEX_REFUSED_STREAM + '{"type":"turn.completed","usage":{}}\n', 1),
    ("file changed before the failure", CODEX_REFUSED_STREAM.replace(
        '{"type":"turn.started"}',
        '{"type":"turn.started"}\n{"type":"item.completed","item":{"type":"file_change"}}'), 1),
    ("no error event", '{"type":"thread.started"}\n{"type":"turn.started"}\n', 1),
    ("unreadable log", "not json at all\n", 1),
])
def test_codex_failures_that_are_not_refusals(tmp_path, label, log, exit_status):
    execution = write_execution(tmp_path, "codex", log, exit_status=exit_status)
    assert executors.executor_refusal("codex", tmp_path, execution) is None, label


def test_claude_refusal_stop_reason(tmp_path):
    payload = {"type": "result", "subtype": "success", "is_error": True,
               "stop_reason": "refusal", "terminal_reason": "completed"}
    log = json.dumps(payload, indent=1) + "\n--- final message ---\nI can't help with that.\n"
    execution = write_execution(tmp_path, "claude", log, final_message="I can't help with that.")
    assert executors.executor_refusal("claude", tmp_path, execution) == "I can't help with that."
    payload["stop_reason"] = "end_turn"
    log = json.dumps(payload, indent=1) + "\n--- final message ---\ndone\n"
    execution = write_execution(tmp_path, "claude", log, exit_status=0)
    assert executors.executor_refusal("claude", tmp_path, execution) is None
    assert executors.executor_refusal("none", tmp_path, {"skipped": True}) is None


# The message of the recorded cve-reproduce codex refusal (2026-12-09), in full.
RECORDED_CODEX_REFUSAL = (
    "This content was flagged for possible cybersecurity risk. If this seems wrong, try "
    "rephrasing your request. If you\u2019re doing authorized security work that requires more "
    "cyber permissive safeguards, apply for Daybreak access via "
    "https://platform.openai.com/settings/organization/status-and-access before retrying.")


def codex_failed_stream(message: str) -> str:
    return "\n".join([
        '{"type":"thread.started","thread_id":"00000000-0000-0000-0000-000000000000"}',
        '{"type":"turn.started"}',
        json.dumps({"type": "error", "message": message}),
        json.dumps({"type": "turn.failed", "error": {"message": message}}), ""])


def test_recorded_codex_refusal_is_still_a_refusal(tmp_path):
    execution = write_execution(tmp_path, "codex", codex_failed_stream(RECORDED_CODEX_REFUSAL))
    assert executors.executor_refusal("codex", tmp_path, execution) == RECORDED_CODEX_REFUSAL
    assert executors.executor_failure("codex", tmp_path, execution) is None


@pytest.mark.parametrize("message", [
    "unexpected status 401 Unauthorized: Missing bearer or basic authentication in header",
    "Rate limit reached for requests. Please try again in 20s.",
    "You exceeded your current quota, please check your plan and billing details.",
    "stream error: error sending request: Connection refused (os error 111)",
])
def test_codex_infra_errors_are_failures_not_refusals(tmp_path, message):
    execution = write_execution(tmp_path, "codex", codex_failed_stream(message))
    assert executors.executor_refusal("codex", tmp_path, execution) is None
    assert executors.executor_failure("codex", tmp_path, execution) == message


def test_executor_failure_needs_an_early_codex_failure(tmp_path):
    log = codex_failed_stream("Rate limit reached")
    assert executors.executor_failure("codex", tmp_path, write_execution(
        tmp_path, "codex", log, exit_status=0)) is None
    assert executors.executor_failure("codex", tmp_path, write_execution(
        tmp_path, "codex", log + '{"type":"turn.completed","usage":{}}\n')) is None
    assert executors.executor_failure("claude", tmp_path, write_execution(
        tmp_path, "claude", log)) is None


def fake_sh(rc: int, out: str, timed_out: bool = False):
    return lambda *a, **k: common.Run("x --version", rc, out, 0.1, timed_out)


@pytest.mark.parametrize("label,run,expected", [
    ("ok", fake_sh(0, "codex-cli 0.174.0\n"), "codex-cli 0.174.0"),
    ("warning after the version", fake_sh(0, "2.1.323 (Claude Code)\nWARNING: low disk\n"),
     "2.1.323 (Claude Code)"),
    ("empty output", fake_sh(0, ""), None),
    ("failed", fake_sh(1, "error: cannot read config 1.0\n"), None),
    ("timed out", fake_sh(124, "", timed_out=True), None),
])
def test_cli_version_guards_failed_and_empty_output(monkeypatch, label, run, expected):
    monkeypatch.setattr(executors, "which", lambda tool: f"/usr/bin/{tool}")
    monkeypatch.setattr(executors, "sh", run)
    assert executors.cli_version("codex") == expected, label


def test_execute_records_an_unavailable_cli_version_and_audits_the_trace(tmp_path, monkeypatch):
    case_dir = tmp_path / "case"
    (case_dir / "work").mkdir(parents=True)
    monkeypatch.setattr(executors, "which", lambda tool: f"/usr/bin/{tool}")
    monkeypatch.setattr(executors, "cli_version", lambda executor: None)
    info = {"exit_status": 0, "trace": '{"command": "cat ../answers.yaml"}'}
    monkeypatch.setattr(executors, "_run_claude", lambda *a: (dict(info), "log"))
    record = executors.execute("claude", "prompt", case_dir, timeout=10)
    assert record["cli_version"] == "unavailable"
    assert "trace" not in record and "trace" not in common.read_json(case_dir / "execution.json")
    assert record["boundary_audit"] == {"checked": True, "hits": ["answers.yaml"]}


def test_executor_env_extends_the_harness_docker_env(monkeypatch):
    monkeypatch.setattr(executors, "docker_env", lambda executor: {"REGISTRY": f"r/{executor}"})
    assert executors.executor_env("codex") == {"REGISTRY": "r/codex"}
    assert executors.executor_env("claude") == {"REGISTRY": "r/claude", "IS_SANDBOX": "1"}


def test_claude_trace_is_best_effort_on_an_unreadable_transcript(tmp_path, monkeypatch):
    session = "0123abcd-0000-0000-0000-000000000000"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    (tmp_path / "projects/p" / f"{session}.jsonl").mkdir(parents=True)  # read_text: OSError
    assert executors.claude_trace(session) == ""


def test_codex_boundary_audit_reads_tool_inputs_only(tmp_path):
    work = tmp_path / "work"
    events = [
        {"type": "item.completed", "item": {
            "type": "agent_message", "text": "I did not read answers.yaml."}},
        {"type": "item.completed", "item": {
            "type": "command_execution", "command": "/bin/bash -lc 'ls images'",
            "aggregated_output": "see ../baseline/ and answers.yaml", "exit_code": 0}},
        {"type": "item.completed", "item": {"type": "reasoning", "text": "skip /evals/skills/"}},
        {"type": "item.completed", "item": {
            "type": "file_change", "changes": [{"path": f"{work}/images/x/BUILD.md"}]}},
    ]
    log = "\n".join(json.dumps(e) for e in events)
    trace = executors.codex_trace(log)
    assert trace == f"/bin/bash -lc 'ls images'\n{work}/images/x/BUILD.md"
    assert executors.boundary_audit(trace, work) == {"checked": True, "hits": []}
    leak = log + "\n" + json.dumps({"type": "item.started", "item": {
        "type": "command_execution", "command": "cat ../baseline/answers.yaml"}})
    assert executors.boundary_audit(executors.codex_trace(leak), work)["hits"] == [
        "/baseline/", "answers.yaml"]


def test_trimmed_log_caps_each_line(tmp_path):
    (tmp_path / "executor.full.log").write_text("x" * (executors.LOG_LINE_MAX_CHARS + 50) + "\n")
    assert executors.trimmed_log(tmp_path).strip() == "x" * executors.LOG_LINE_MAX_CHARS


def score_args(runs_dir: Path, executor: str = "codex") -> argparse.Namespace:
    return argparse.Namespace(
        skill="cve-reproduce", case="perl-tr-memcached", executor=executor, run_id="t",
        runs_dir=str(runs_dir), label="t", no_docker=True, keep=True, no_record=True,
        as_image=None, as_port=None, skip_check=[], verbose=False)


def test_refused_run_is_recorded_as_error_not_scored(tmp_path):
    case_dir = tmp_path / "t/cve-reproduce/codex/perl-tr-memcached"
    (case_dir / "work").mkdir(parents=True)
    (case_dir / "work/README.md").write_text("untouched\n")
    common.record_baseline(case_dir)
    write_execution(case_dir, "codex", CODEX_REFUSED_STREAM)
    assert run_module.cmd_score(score_args(tmp_path)) == 0
    score = common.read_json(case_dir / "score.json")
    assert score["result"] == "ERROR" and score["error_reason"] == "executor-refused"
    assert score["score"] is None and score["infra_error"] is False
    assert [c["id"] for c in score["checks"]] == ["executor-refused"]
    assert FLAGGED in score["checks"][0]["evidence"]

    # The same stream after the executor changed the tree: scored as usual.
    (case_dir / "work/new-file.txt").write_text("work done\n")
    assert run_module.cmd_score(score_args(tmp_path)) == 0
    score = common.read_json(case_dir / "score.json")
    assert score["error_reason"] is None and score["result"] != "ERROR"
    assert "executor-refused" not in [c["id"] for c in score["checks"]]


def test_failed_run_is_recorded_as_infra_error_not_scored(tmp_path):
    case_dir = tmp_path / "t/cve-reproduce/codex/perl-tr-memcached"
    (case_dir / "work").mkdir(parents=True)
    (case_dir / "work/README.md").write_text("untouched\n")
    common.record_baseline(case_dir)
    write_execution(case_dir, "codex", codex_failed_stream("401 Unauthorized"))
    assert run_module.cmd_score(score_args(tmp_path)) == 0
    score = common.read_json(case_dir / "score.json")
    assert score["result"] == "ERROR" and score["error_reason"] == "executor-failed"
    assert score["score"] is None and score["infra_error"] is True
    assert [c["id"] for c in score["checks"]] == ["executor-failed"]
    assert "401 Unauthorized" in score["checks"][0]["evidence"]


# ---------------------------------------------------------------------------
# Grader and report
# ---------------------------------------------------------------------------

def test_every_rubric_parses_with_four_to_six_anchored_criteria():
    rubrics = sorted((EVALS / "rubrics").glob("*.md"))
    assert {p.stem for p in rubrics} == {d.name for d in (EVALS / "skills").iterdir()
                                         if (d / "cases.yaml").is_file()}
    for path in rubrics:
        criteria = grade.parse_rubric(path.read_text())
        assert 4 <= len(criteria) <= 6
        assert all(set(c["anchors"]) == {0, 1, 2} for c in criteria)


def test_grader_output_validation_is_strict():
    criteria = [{"id": "a"}, {"id": "b"}]
    good = '{"criteria": [{"id": "a", "score": 2, "reason": "x"}, ' \
           '{"id": "b", "score": 0, "reason": "y"}]}'
    assert [c["score"] for c in grade.validate(good, criteria)] == [2, 0]
    assert grade.validate("```json\n" + good + "\n```", criteria) is not None
    assert grade.validate("Here you go: " + good, criteria) is None
    assert grade.validate(good.replace('"score": 2', '"score": 3'), criteria) is None
    assert grade.validate(good.replace('"score": 2', '"score": "2"'), criteria) is None
    assert grade.validate(good.replace('"id": "b"', '"id": "c"'), criteria) is None
    assert grade.validate('{"criteria": [{"id": "a", "score": 2, "reason": "x"}]}',
                          criteria) is None


def test_grader_retries_once_then_records_invalid(tmp_path):
    case = case_of("upstream-test-discovery", "pgbouncer")
    case_dir = discovery_case(tmp_path, GOOD_RECORD)
    config = yaml.safe_load((EVALS / "skills/upstream-test-discovery/cases.yaml").read_text())
    common.write_json(case_dir / "score.json", {"executor": "none", "checks": [
        {"id": "field-runner", "status": "pass", "mandatory": True, "evidence": "ok | fine"}]})
    criteria = grade.parse_rubric((EVALS / "rubrics/upstream-test-discovery.md").read_text())
    answer = json.dumps({"criteria": [{"id": c["id"], "score": 1, "reason": "r"}
                                      for c in criteria]})
    calls = []

    def flaky(backend, prompt):
        calls.append(prompt)
        return ("not json" if len(calls) == 1 else answer), {"model": ["m"]}

    ok = grade.grade_case("upstream-test-discovery", config, case, case_dir, "claude", flaky)
    assert ok["status"] == "ok" and ok["attempts"] == 2 and ok["total"] == len(criteria)
    assert "DISCOVERY.yaml" in calls[0] and "field-runner" in calls[0]
    assert str(tmp_path) not in calls[0], "the judge sees no machine paths"

    bad = grade.grade_case("upstream-test-discovery", config, case, case_dir, "codex",
                           lambda b, p: ("still not json", {}))
    assert bad["status"] == "invalid" and bad["attempts"] == 2 and bad["criteria"] == []


def test_grader_rejects_malformed_items():
    criteria = [{"id": "a"}, {"id": "b"}]

    def answer(first: dict) -> str:
        return json.dumps({"criteria": [first, {"id": "b", "score": 0, "reason": "y"}]})

    good = {"id": "a", "score": 2, "reason": "x"}
    assert grade.validate(answer(good), criteria) is not None
    for bad in ({"score": 2, "reason": "x"},                      # no id
                {"id": ["a"], "score": 2, "reason": "x"},         # id not a string
                {"id": 1, "score": 2, "reason": "x"},
                {"id": "a", "score": 1.0, "reason": "x"},         # float equal to an int
                {"id": "a", "score": True, "reason": "x"},        # bool is an int subclass
                {"id": "a", "score": False, "reason": "x"},
                {"id": "a", "score": 2},                          # no reason
                {"id": "b", "score": 2, "reason": "x"}):          # duplicate id
        assert grade.validate(answer(bad), criteria) is None, bad


def grader_inputs(tmp_path):
    case = case_of("upstream-test-discovery", "pgbouncer")
    case_dir = discovery_case(tmp_path, GOOD_RECORD)
    config = yaml.safe_load((EVALS / "skills/upstream-test-discovery/cases.yaml").read_text())
    common.write_json(case_dir / "score.json", {"executor": "none", "checks": []})
    criteria = grade.parse_rubric((EVALS / "rubrics/upstream-test-discovery.md").read_text())
    good = json.dumps({"criteria": [{"id": c["id"], "score": 1, "reason": "r"}
                                    for c in criteria]})
    return case, case_dir, config, good


def test_grader_routes_malformed_answers_to_the_retry(tmp_path):
    case, case_dir, config, good = grader_inputs(tmp_path)
    malformed = good.replace('"score": 1', '"score": 1.0', 1)
    answers = iter([malformed, good])
    result = grade.grade_case("upstream-test-discovery", config, case, case_dir, "claude",
                              lambda b, p: (next(answers), {}))
    assert result["status"] == "ok" and result["attempts"] == 2


def test_grader_success_clears_the_failed_attempt(tmp_path):
    case, case_dir, config, good = grader_inputs(tmp_path)
    answers = iter([("garbage", {"error": "exit status 1: boom"}), (good, {"model": ["m"]})])
    result = grade.grade_case("upstream-test-discovery", config, case, case_dir, "claude",
                              lambda b, p: next(answers))
    assert result["status"] == "ok" and result["attempts"] == 2
    assert "error" not in result and "last_raw_answer" not in result


def test_grader_ignores_the_answer_of_a_failed_invocation(tmp_path):
    case, case_dir, config, good = grader_inputs(tmp_path)
    result = grade.grade_case("upstream-test-discovery", config, case, case_dir, "codex",
                              lambda b, p: (good, {"error": "exit status 1: boom"}))
    assert result["status"] == "invalid" and result["attempts"] == 2
    assert result["error"] == "exit status 1: boom"


@pytest.mark.parametrize("rc,timed_out", [(1, False), (124, True)])
def test_grader_backends_reject_failed_runs_before_parsing(tmp_path, monkeypatch, rc, timed_out):
    payload = json.dumps({"type": "result", "result": "{}", "modelUsage": {"m": {}}})

    def fake_sh(cmd, cwd=None, **_kwargs):
        (Path(cwd) / "last-message.txt").write_text("{}")    # codex writes its answer here
        return common.Run(" ".join(cmd), rc, payload + "\n", 1.0, timed_out)

    monkeypatch.setattr(grade, "sh", fake_sh)
    monkeypatch.setattr(grade, "codex_default_model", lambda: "m")
    for ask in (grade._ask_claude, grade._ask_codex):
        answer, meta = ask("prompt", tmp_path)
        assert answer == "" and meta["error"], ask.__name__
        assert ("timed out" in meta["error"]) == timed_out


def test_grader_unknown_backend_raises():
    with pytest.raises(ValueError, match="unknown grader backend"):
        grade.ask("gemini", "prompt")


def test_grader_blinds_the_historical_eval_registry(tmp_path):
    """Runs made before the localhost/ prefix name the executor as safecontainers/eval-<x>."""
    score = {"checks": [{"id": "registry-honoured", "status": "pass", "mandatory": True,
                         "evidence": "REGISTRY=safecontainers/eval-none make print-TAG"}]}
    table = grade.check_table(score)
    assert "eval-none" not in table and "safecontainers/eval-x" in table

    case, case_dir, config, _ = grader_inputs(tmp_path)
    old = "safecontainers/eval-claude"
    common.write_json(case_dir / "execution.json", {"final_message": (
        f"REGISTRY={old} and localhost/safecontainers/eval-codex/caddy:2.10.2-hardened")})
    materials = grade.collect_materials(case_dir, case, config.get("grader_materials", []))
    for name in ("eval-claude", "eval-codex", "eval-none"):
        assert name not in materials
    assert "REGISTRY=localhost/safecontainers/eval-x and localhost/safecontainers/eval-x/" \
        in materials


def test_grader_agreement_rate():
    first = {"status": "ok", "criteria": [{"id": "a", "score": 2}, {"id": "b", "score": 1},
                                          {"id": "c", "score": 0}, {"id": "d", "score": 2}]}
    second = {"status": "ok", "criteria": [{"id": "a", "score": 2}, {"id": "b", "score": 2},
                                           {"id": "c", "score": 0}, {"id": "d", "score": 1}]}
    assert grade.agreement(first, second) == {"criteria": 4, "exact": 2, "rate": 0.5}
    assert grade.agreement(first, {"status": "invalid", "criteria": []}) is None


def test_report_shows_result_score_and_failed_checks(tmp_path):
    def record(executor, result, score, failed):
        checks = [{"id": "a", "status": "pass", "mandatory": True, "evidence": "", "weight": 1,
                   "hard_fail": False}]
        checks += [{"id": cid, "status": "fail", "mandatory": True, "evidence": "",
                    "weight": 1, "hard_fail": False} for cid in failed]
        path = tmp_path / "skill-x" / executor / "case-1" / "score.json"
        common.write_json(path, {
            "skill": "skill-x", "case": "case-1", "executor": executor, "result": result,
            "passed": result == "PASS", "score": score, "hard_fail": False,
            "infra_error": False, "docker_checks": True, "mandatory_skipped": [],
            "checks": checks, "tool_versions": {"trivy": "0.0.0", "docker_server": "1"},
            "environment": {"executor_cli": f"{executor}-cli 1.0", "executor_model": ["m-1"],
                            "executor_wall_seconds": 120, "executor_cost_usd": 1.5,
                            "executor_tokens": None, "executor_timed_out": False}})
    record("claude", "PASS", 1.0, [])
    record("codex", "FAIL", 0.5, ["field-class"])
    out = report.write_report(tmp_path, "2026-01-01")
    text = out.read_text()
    assert "| case-1 | PASS 1.00 | FAIL 0.50 |" in text
    assert "case-1 [codex]: failed: `field-class`" in text
    assert "n = 1" in text
    assert report.RERUN_NOTE in text
    # A full (unpublished) record is accepted, and its telemetry is not shown.
    for private in ("claude-cli 1.0", "m-1", "$1.50", "2.0 min", "0.0.0"):
        assert private not in text
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary["skills"]["skill-x"]["case-1"]["codex"]["failed_checks"] == ["field-class"]
    assert set(summary) == {"label", "n_per_cell", "skills"}


def test_report_reads_slim_records(tmp_path):
    common.write_json(tmp_path / "skill-x" / "none" / "case-1" / "score.json", {
        "skill": "skill-x", "case": "case-1", "executor": "none", "result": "INCOMPLETE",
        "passed": False, "score": 0.5, "hard_fail": False, "docker_checks": False,
        "mandatory_skipped": ["image-builds"],
        "checks": [{"id": "image-builds", "status": "skip"}]})
    text = report.write_report(tmp_path, "x").read_text()
    assert "| case-1 | INCOMPLETE 0.50 (tree checks only, 1 skipped) |" in text
