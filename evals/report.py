"""Build ``results/<label>/summary.md`` and ``summary.json`` from recorded score files."""

from __future__ import annotations

import json
from pathlib import Path

from common import write_json
from grade import agreement


# Shown with every results table: the recorded runs predate later skill changes.
RERUN_NOTE = ("The skills were revised after these runs; the changes are listed in "
              "`evals/results/2026-12-09/NOTES.md` (\"Skill changes after these runs\"). The "
              "results were not re-run on the new text.")


def load_results(root: Path) -> list[dict]:
    """One record per ``<skill>/<executor>/<case>/score.json`` under ``root``."""
    records = []
    for path in sorted(root.glob("*/*/*/score.json")):
        score = json.loads(path.read_text())
        grades = {}
        for grade_file in sorted(path.parent.glob("grade-*.json")):
            grades[grade_file.stem.removeprefix("grade-")] = json.loads(grade_file.read_text())
        records.append({"score": score, "grades": grades,
                        "dir": str(path.parent.relative_to(root))})
    return records


def cell(score: dict) -> str:
    if score.get("error_reason"):
        return f"{score['result']} ({score['error_reason']})"
    value = "n/a" if score["score"] is None else f"{score['score']:.2f}"
    text = f"{score['result']} {value}"
    if score.get("hard_fail"):
        text += " (hard-fail)"
    skipped = len(score.get("mandatory_skipped") or [])
    if skipped and not score.get("docker_checks"):
        text += f" (tree checks only, {skipped} skipped)"
    elif skipped:
        text += f" ({skipped} mandatory checks skipped)"
    return text


def summarise(records: list[dict], label: str) -> dict:
    """Machine-readable summary: per skill, per case, per executor (outcomes only)."""
    skills: dict = {}
    for record in records:
        score = record["score"]
        checks = score.get("checks", [])
        entry = {
            "result": score["result"], "passed": score.get("passed"), "score": score.get("score"),
            "hard_fail": score.get("hard_fail", False),
            "infra_error": score.get("infra_error", False),
            "error_reason": score.get("error_reason"),
            "docker_checks": score.get("docker_checks"),
            "mandatory_skipped": score.get("mandatory_skipped") or [],
            "validation_hook": score.get("validation_hook"),
            "failed_checks": [c["id"] for c in checks if c["status"] == "fail"],
            "error_checks": [c["id"] for c in checks if c["status"] == "error"],
            "warnings": [c["id"] for c in checks if c["status"] == "warn"],
            "grades": {name: {"status": g["status"], "total": g.get("total"),
                              "max": g.get("max"),
                              "criteria": {c["id"]: c["score"] for c in g.get("criteria", [])}}
                       for name, g in record["grades"].items()},
            "dir": record["dir"],
        }
        if {"claude", "codex"} <= set(record["grades"]):
            entry["grader_agreement"] = agreement(record["grades"]["claude"],
                                                  record["grades"]["codex"])
        skills.setdefault(score["skill"], {}).setdefault(score["case"], {})[
            score["executor"]] = entry
    return {"label": label, "n_per_cell": 1, "skills": skills}


def render(summary: dict) -> str:
    lines = [f"# Skill eval results: {summary['label']}", ""]
    executors = sorted({e for cases in summary["skills"].values()
                        for per in cases.values() for e in per})
    lines += ["## What ran", ""]
    for name in executors:
        lines.append("- `none`: no agent; the tree was scored as prepared (scorer validation)."
                     if name == "none" else f"- `{name}`: the agent executor `{name}`.")
    lines += ["", "The records keep the outcome only: result, score, hard-fail flag and the "
              "status of each check. Agent messages, models, versions, timings and costs are "
              "not published.", "",
              RERUN_NOTE, ""]
    lines += [
        "Each cell is one run (n = 1). A single run is not statistically meaningful: the "
        "same executor can pass a case once and fail it the next time. The table compares "
        "configured agent systems (CLI + model + settings), not models. No run without the "
        "skill was made, so the results show whether skill + agent produce a passing "
        "result, not that the skill is what made the difference.", "",
        "`PASS` needs every mandatory check to pass and no hard-fail; the number is the "
        "weighted share of checks passed. `ERROR` is an infrastructure failure during "
        "scoring and is not a score. `INCOMPLETE` means mandatory checks were skipped "
        "(docker checks disabled, or a check skipped on request).", ""]

    for skill, cases in sorted(summary["skills"].items()):
        executors = sorted({e for per in cases.values() for e in per})
        lines += [f"## {skill}", "",
                  "| case | " + " | ".join(executors) + " |",
                  "|---|" + "---|" * len(executors)]
        for case, per in sorted(cases.items()):
            row = [case]
            for executor in executors:
                entry = per.get(executor)
                row.append("not run" if entry is None else cell(entry))
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")
        hooks = [(case, executor, entry["validation_hook"]) for case, per in sorted(cases.items())
                 for executor, entry in sorted(per.items()) if entry.get("validation_hook")]
        if hooks:
            lines += ["Scored through a validation hook (not the case's own output):", ""]
            lines += [f"- {case} [{executor}]: `{json.dumps(hook, sort_keys=True)}`"
                      for case, executor, hook in hooks]
            lines.append("")
        failed = [(case, executor, entry) for case, per in sorted(cases.items())
                  for executor, entry in sorted(per.items())
                  if entry["failed_checks"] or entry["error_checks"] or entry["warnings"]]
        if failed:
            lines += ["Failed checks:", ""]
            for case, executor, entry in failed:
                parts = []
                if entry["failed_checks"]:
                    parts.append("failed: " + ", ".join(f"`{c}`" for c in entry["failed_checks"]))
                if entry["error_reason"]:
                    parts.append(f"not scored: `{entry['error_reason']}`")
                elif entry["error_checks"]:
                    parts.append("infra errors: "
                                 + ", ".join(f"`{c}`" for c in entry["error_checks"]))
                if entry["warnings"]:
                    parts.append("warnings: " + ", ".join(f"`{c}`" for c in entry["warnings"]))
                lines.append(f"- {case} [{executor}]: {'; '.join(parts)} "
                             f"(details: `{entry['dir']}/score.json`)")
            lines.append("")
        graded = [(case, executor, entry) for case, per in sorted(cases.items())
                  for executor, entry in sorted(per.items()) if entry["grades"]]
        if graded:
            judges = sorted({name for _, _, entry in graded for name in entry["grades"]})
            lines += [f"LLM rubric grades (each criterion 0 to 2). Judges: {'; '.join(judges)}.",
                      "The judges are not told which executor produced the work.", "",
                      "| case | executor | grader | total | per criterion | exact agreement |",
                      "|---|---|---|---|---|---|"]
            for case, executor, entry in graded:
                agree = entry.get("grader_agreement")
                agree_text = (f"{agree['exact']}/{agree['criteria']} ({agree['rate']:.0%})"
                              if agree else "-")
                for grader, grade in sorted(entry["grades"].items()):
                    per_criterion = ", ".join(f"{k}={v}" for k, v in grade["criteria"].items())
                    total = (f"{grade['total']}/{grade['max']}" if grade["status"] == "ok"
                             else grade["status"])
                    lines.append(f"| {case} | {executor} | {grader} | {total} | "
                                 f"{per_criterion or '-'} | {agree_text} |")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_report(root: Path, label: str) -> Path:
    records = load_results(root)
    if not records:
        raise SystemExit(f"no score.json under {root}")
    summary = summarise(records, label)
    write_json(root / "summary.json", summary)
    out = root / "summary.md"
    out.write_text(render(summary))
    return out
