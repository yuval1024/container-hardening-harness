#!/usr/bin/env python3
"""Eval harness for the repository's agent skills.

    python3 evals/run.py list
    python3 evals/run.py run     --skill S --case C --executor claude|codex|none
    python3 evals/run.py prepare --skill S --case C --executor E      # the three steps
    python3 evals/run.py execute --skill S --case C --executor E      # of `run`, one
    python3 evals/run.py score   --skill S --case C --executor E      # at a time
    python3 evals/run.py grade   --skill S --case C --executor E --grader both
    python3 evals/run.py report

See evals/README.md.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml  # noqa: E402
from common import (  # noqa: E402
    EVALS_DIR,
    REPO_ROOT,
    RESULTS_DIR,
    RUNS_DIR,
    SKILLS_DIR,
    Checks,
    DockerLedger,
    InfraError,
    prepare_workdir,
    public_grade,
    public_score,
    read_json,
    read_text,
    registry_for,
    sanitize,
    sh,
    tool_versions,
    unified_diff,
    utc_now,
    write_json,
)
from executors import (  # noqa: E402
    EXECUTORS,
    cli_version,
    execute,
    executor_failure,
    executor_refusal,
    render_prompt,
    trimmed_log,
)
from scoring import Ctx  # noqa: E402

PENDING = "pending-reference"
EMPTY_FIXTURE = EVALS_DIR / "skills" / "_empty-fixture"


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------

def skill_names() -> list[str]:
    return sorted(d.name for d in SKILLS_DIR.iterdir() if (d / "cases.yaml").is_file())


def load_skill(skill: str) -> dict:
    path = SKILLS_DIR / skill / "cases.yaml"
    if not path.is_file():
        raise SystemExit(f"unknown skill '{skill}'. Known: {', '.join(skill_names())}")
    return yaml.safe_load(path.read_text())


def load_case(skill: str, name: str) -> tuple[dict, dict]:
    config = load_skill(skill)
    for case in config["cases"]:
        if case["name"] == name:
            return config, case
    known = ", ".join(c["name"] for c in config["cases"])
    raise SystemExit(f"skill '{skill}' has no case '{name}'. Known: {known}")


def load_scorer(skill: str):
    path = SKILLS_DIR / skill / "score.py"
    spec = importlib.util.spec_from_file_location(f"score_{skill.replace('-', '_')}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def today() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")


def case_dir(args: argparse.Namespace) -> Path:
    return Path(args.runs_dir) / args.run_id / args.skill / args.executor / args.case


def results_dir(args: argparse.Namespace) -> Path:
    return RESULTS_DIR / args.label / args.skill / args.executor / args.case


def timeout_minutes(config: dict, case: dict, override: int | None) -> int:
    return override or case.get("timeout_minutes") or config.get("timeout_minutes", 60)


def build_prompt(skill: str, config: dict, case: dict, executor: str) -> str:
    rules = render_prompt(read_text(EVALS_DIR / "prompt-rules.md"),
                          {"registry": registry_for(executor)})
    values = {k: v for k, v in case.items() if isinstance(v, (str, int, float))}
    values.update({"rules": rules.strip(), "registry": registry_for(executor),
                   "skill_path": config.get("skill_path", "")})
    values.setdefault("note", "")
    return render_prompt(read_text(SKILLS_DIR / skill / "prompt.md"), values).strip() + "\n"


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_list(args: argparse.Namespace) -> int:
    rows = []
    for skill in skill_names():
        if args.skill and skill != args.skill:
            continue
        config = load_skill(skill)
        for case in config["cases"]:
            status = case.get("status") or ("optional" if case.get("optional") else "ready")
            docker = "yes" if config.get("needs_docker") else "no"
            rows.append((skill, case["name"], case.get("kind", "-"), status, docker,
                         f"{timeout_minutes(config, case, None)} min"))
    header = ("skill", "case", "kind", "status", "docker", "timeout")
    widths = [max(len(str(r[i])) for r in [header] + rows) for i in range(len(header))]
    for row in [header] + rows:
        print("  ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(row)).rstrip())
    pending = sum(1 for r in rows if r[3] == PENDING)
    print(f"\n{len(rows)} case(s) in {len({r[0] for r in rows})} skill(s); {pending} pending. "
          f"Executors: {', '.join(EXECUTORS)}.")
    return 0


def refuse_pending(case: dict) -> None:
    if case.get("status") == PENDING:
        raise SystemExit(f"case '{case['name']}' is {PENDING}: its reference is not authored "
                         "yet (set its reference fields in cases.yaml and answers.yaml)")


def cmd_prepare(args: argparse.Namespace) -> int:
    config, case = load_case(args.skill, args.case)
    refuse_pending(case)
    target = case_dir(args)
    fixture = case.get("fixture") or {}
    use_fixture = bool(fixture) and not args.no_fixture
    # A fixture without `dir` only removes paths (`replace`) from the copy.
    overlay = SKILLS_DIR / args.skill / fixture["dir"] if fixture.get("dir") else EMPTY_FIXTURE
    info = prepare_workdir(
        target, repo=REPO_ROOT,
        fixture_dir=overlay if use_fixture else None,
        replace=fixture.get("replace") if use_fixture else None,
        redactions=case.get("redact") if use_fixture else None,
        reference_paths=case.get("reference_paths") if args.reference else None,
        # Bring generated files (the catalog) in line with the fixture before the baseline.
        commands=case.get("prepare_commands") if use_fixture else None,
        meta={"skill": args.skill, "case": args.case, "executor": args.executor,
              "run_id": args.run_id})
    print(f"prepared {target}/work: {info['baseline_files']} files, fixture="
          f"{info['fixture']}, reference files={info['reference_files']}")
    return 0


def cmd_execute(args: argparse.Namespace) -> int:
    config, case = load_case(args.skill, args.case)
    refuse_pending(case)
    target = case_dir(args)
    if not (target / "work").is_dir():
        raise SystemExit(f"{target}/work does not exist: run `prepare` first")
    minutes = timeout_minutes(config, case, args.timeout_min)
    prompt = build_prompt(args.skill, config, case, args.executor)
    prebuilt = []
    if args.executor != "none":
        for rel in case.get("prebuild") or []:
            run = sh(["make", "-C", str(target / "work" / rel), "build"],
                     env={"REGISTRY": registry_for(args.executor), "DOCKER_BUILDKIT": "1"},
                     timeout=3600)
            prebuilt.append({"dir": rel, "rc": run.rc, "seconds": run.seconds})
            if run.rc != 0:
                raise InfraError(f"prebuild of {rel} failed: {run.tail(2)}")
    record = execute(args.executor, prompt, target, minutes * 60, model=args.model)
    if prebuilt:
        record["prebuilt"] = prebuilt
        write_json(target / "execution.json", record)
    print(f"executed {args.skill}/{args.case} with {args.executor}: exit="
          f"{record.get('exit_status')} wall={record.get('wall_seconds')}s "
          f"cost={record.get('cost_usd')} model={record.get('model')}")
    return 0


def cmd_score(args: argparse.Namespace, case_override: dict | None = None,
              extra_options: dict | None = None) -> int:
    """Score one prepared case. ``case_override`` and ``extra_options`` let a validation
    script score a case definition that is not (yet) in cases.yaml, with injected answers."""
    config, case = load_case(args.skill, args.case)
    if case_override is not None:
        case = case_override
    refuse_pending(case)
    target = case_dir(args)
    if not (target / "work").is_dir():
        raise SystemExit(f"{target}/work does not exist: run `prepare` first")
    docker = not args.no_docker and bool(config.get("needs_docker"))
    execution = read_json(target / "execution.json") if (target / "execution.json").exists() \
        else {}
    options = dict(extra_options or {})
    if args.as_image:
        options["as_image"] = args.as_image
        options["as_port"] = args.as_port
    if args.skip_check:
        options["skip"] = args.skip_check
    ctx = Ctx(skill=args.skill, case=case, executor=args.executor, case_dir=target,
              docker=docker, keep=args.keep, options=options, execution=execution,
              manifest=read_json(target / "baseline-manifest.json"))
    # A run that the executor's provider refused before any work is not a measurement of the
    # skill: it is recorded as ERROR (reason executor-refused) and the tree is not scored. A
    # run that failed before any work for another reason (authentication, rate limit) is an
    # infrastructure error (reason executor-failed), also not scored. Only an untouched tree
    # qualifies; a run that changed files is scored as usual.
    refusal = executor_refusal(args.executor, target, execution)
    failure = None if refusal else executor_failure(args.executor, target, execution)
    if ctx.diff.changed:
        refusal = failure = None
    # Images the scorer may remove afterwards: the case's own images in the eval registry,
    # plus upstream-suite runner images (`<registry>/<name>-upstream-test:<version>`; older
    # runners used names outside the registry). Runner images are never removed for a
    # catalog image scored through the validation hook, where the same tag may belong to a
    # real build.
    names = tuple(sorted(filter(None, {args.as_image, case.get("name"), case.get("image"),
                                       *case.get("images", [])})))
    helper_names = () if args.as_image else tuple(filter(None, [case.get("name")]))
    helper_repos = tuple(pattern.format(n, reg=ctx.registry) for n in helper_names
                         for pattern in ("{reg}/{}-upstream-test", "{reg}/{}-upstream-tests",
                                         "{}-upstream-test", "sc-{}-upstream-test",
                                         "sc-{}-upstream-tests"))
    ledger = DockerLedger(ctx.registry, names, helper_repos) \
        if docker and not (refusal or failure) else None
    started = utc_now()
    if refusal:
        checks = Checks()
        checks.error("executor-refused",
                     f"the {args.executor} run was refused by its provider before any work "
                     f"(exit={execution.get('exit_status')}, {execution.get('wall_seconds')}s,"
                     f" tree unchanged; not scored): {' '.join(refusal.split())[:300]}",
                     weight=0)
    elif failure:
        checks = Checks()
        checks.error("executor-failed",
                     f"infrastructure problem: the {args.executor} run failed before any work "
                     f"(exit={execution.get('exit_status')}, {execution.get('wall_seconds')}s,"
                     f" tree unchanged; not scored): {' '.join(failure.split())[:300]}",
                     weight=0)
    else:
        try:
            checks = load_scorer(args.skill).score(ctx)
        except InfraError as exc:
            checks = Checks()
            checks.error("scoring-aborted", f"infrastructure problem: {exc}", weight=0)
    removed = ledger.cleanup() if ledger and not args.keep else []

    summary = checks.summary()
    hook = {k: v for k, v in options.items() if k != "answers"}
    if case_override is not None:
        hook["case_override"] = {k: v for k, v in case.items() if isinstance(v, str)}
    score = {
        "skill": args.skill, "case": args.case, "executor": args.executor,
        "result": summary["result"], "passed": summary["passed"], "score": summary["score"],
        "hard_fail": summary["hard_fail"], "hard_fail_checks": summary["hard_fail_checks"],
        "infra_error": summary["infra_error"] and not refusal,
        # Why an ERROR left the tree unscored: the provider refused (not an infrastructure
        # error) or the executor run failed before any work (an infrastructure error).
        "error_reason": "executor-refused" if refusal else "executor-failed" if failure else None,
        "mandatory_failed": summary["mandatory_failed"],
        "mandatory_skipped": summary["mandatory_skipped"],
        "docker_checks": docker,
        "validation_hook": hook or None,
        "checks": summary["checks"],
        "changed_paths": ctx.diff.changed,
        "timings": {"scoring_started": started, "scoring_finished": utc_now(),
                    "seconds_per_check": checks.timings},
        "lookups": checks.lookups,
        "tool_versions": tool_versions(docker=docker),
        "environment": {
            "executor_cli": execution.get("cli_version") or cli_version(args.executor),
            "executor_model": execution.get("model"),
            "executor_timeout_seconds": execution.get("timeout_seconds"),
            "executor_wall_seconds": execution.get("wall_seconds"),
            "executor_cost_usd": execution.get("cost_usd"),
            "executor_tokens": execution.get("tokens"),
            "executor_exit_status": execution.get("exit_status"),
            "executor_timed_out": execution.get("timed_out"),
            "registry": ctx.registry,
            "images_removed_after_scoring": removed,
        },
    }
    write_json(target / "score.json", score)
    if not args.no_record:
        out = results_dir(args)
        out.mkdir(parents=True, exist_ok=True)
        work = target / "work"
        # Only the outcome is published (public_score); the full score record, the execution
        # record, the diff and the executor transcript stay in the git-ignored run directory.
        public = json.loads(sanitize((target / "score.json").read_text(), work))
        write_json(out / "score.json", public_score(public))
        (target / "diff.patch").write_text(
            sanitize(unified_diff(target / "baseline", work, ctx.diff), work))
        if execution and not execution.get("skipped"):
            (target / "executor-tail.log").write_text(trimmed_log(target))
        print(f"recorded in {out.relative_to(REPO_ROOT)}")
    failed = [c for c in summary["checks"] if c["status"] in ("fail", "error")]
    print(f"{args.skill}/{args.case} [{args.executor}]: {summary['result']} "
          f"score={summary['score']} hard_fail={summary['hard_fail']} "
          f"checks={len(summary['checks'])} failed={len(failed)}")
    for check in summary["checks"]:
        flag = {"pass": "ok  ", "fail": "FAIL", "skip": "skip", "error": "ERR ",
                "warn": "warn"}[check["status"]]
        if args.verbose or check["status"] != "pass":
            mark = "M" if check["mandatory"] else " "
            print(f"  {flag} {mark} {check['id']}: {check['evidence'][:260]}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    for step in (cmd_prepare, cmd_execute, cmd_score):
        step(args)
    return 0


def cmd_grade(args: argparse.Namespace) -> int:
    import grade
    config, case = load_case(args.skill, args.case)
    backends = ["claude", "codex"] if args.grader == "both" else [args.grader]
    for backend in backends:
        result = grade.grade_case(args.skill, config, case, case_dir(args), backend)
        if not args.no_record:
            write_json(results_dir(args) / f"grade-{backend}.json", public_grade(result))
        scores = {c["id"]: c["score"] for c in result.get("criteria", [])}
        print(f"grader {backend}: {result['status']} {scores}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    import report
    out = report.write_report(RESULTS_DIR / args.label, args.label)
    print(f"wrote {out.relative_to(REPO_ROOT)} and summary.json")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def case_args(p, executor_default=None):
        p.add_argument("--skill", required=True)
        p.add_argument("--case", required=True)
        p.add_argument("--executor", choices=EXECUTORS, required=executor_default is None,
                       default=executor_default)
        p.add_argument("--run-id", default=today(),
                       help="directory name under evals/runs/ (default: today's UTC date)")
        p.add_argument("--runs-dir", default=str(RUNS_DIR),
                       help="where workdirs live (default: evals/runs, or $EVALS_RUNS_DIR)")
        p.add_argument("--label", default=today(),
                       help="directory name under evals/results/ (default: today's UTC date)")

    def prepare_args(p):
        p.add_argument("--no-fixture", action="store_true",
                       help="do not apply the case fixture (score the repository as it is)")
        p.add_argument("--reference", action="store_true",
                       help="after recording the baseline, copy the repository's own state of "
                            "the case's reference_paths into the workdir (scorer validation)")

    def execute_args(p):
        p.add_argument("--timeout-min", type=int, help="override the case's wall-clock timeout")
        p.add_argument("--model", help="model name passed to the executor CLI")

    def score_args(p):
        p.add_argument("--no-docker", action="store_true",
                       help="tree-level checks only; docker checks are recorded as skipped")
        p.add_argument("--keep", action="store_true",
                       help="keep the images the scorer built")
        p.add_argument("--no-record", action="store_true",
                       help="do not copy the result into evals/results/")
        p.add_argument("--as-image", help=argparse.SUPPRESS)   # scorer-validation hook
        p.add_argument("--as-port", type=int, help=argparse.SUPPRESS)
        p.add_argument("--skip-check", action="append", default=[], metavar="ID",
                       help="record this docker check as skipped (new-image: upstream-quick)")
        p.add_argument("-v", "--verbose", action="store_true", help="print passing checks too")

    p = sub.add_parser("list", help="list skills and cases")
    p.add_argument("--skill")
    p.set_defaults(func=cmd_list)
    p = sub.add_parser("prepare", help="create the isolated workdir and its baseline")
    case_args(p)
    prepare_args(p)
    p.set_defaults(func=cmd_prepare)
    p = sub.add_parser("execute", help="run the executor in the prepared workdir")
    case_args(p)
    execute_args(p)
    p.set_defaults(func=cmd_execute)
    p = sub.add_parser("score", help="score the workdir")
    case_args(p)
    score_args(p)
    p.set_defaults(func=cmd_score)
    p = sub.add_parser("run", help="prepare + execute + score")
    case_args(p)
    prepare_args(p)
    execute_args(p)
    score_args(p)
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("grade", help="rubric-grade a scored case with an LLM judge")
    case_args(p)
    p.add_argument("--grader", choices=("claude", "codex", "both"), default="both")
    p.add_argument("--no-record", action="store_true")
    p.set_defaults(func=cmd_grade)
    p = sub.add_parser("report", help="write results/<label>/summary.md and summary.json")
    p.add_argument("--label", default=today())
    p.set_defaults(func=cmd_report)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except InfraError as exc:
        print(f"infrastructure error: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
