"""LLM rubric grader: one judged dimension next to the deterministic score.

Input: a scored case (its workdir, baseline and score.json). The judge receives the rubric
(`rubrics/<skill>.md`), the scorer's own check table, the diff and the documents the case
produced, and must answer with strict JSON: one integer score 0, 1 or 2 per criterion.

Both backends run in an empty temporary directory and are told not to use tools. What the
command line enforces differs:

- claude: `claude -p --output-format json --tools ""` has no tools at all.
- codex: `codex exec -s read-only` cannot be given an empty tool list. The model can still
  run shell commands; the sandbox lets them read files but not write them.

The judge is not told which executor produced the work: the eval registry, which names it,
is replaced in everything the judge reads. An answer that is not the requested JSON, or
that comes from an invocation that failed or timed out, is retried once, then recorded as
`invalid`.
"""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path

from common import (
    EVALS_DIR,
    InfraError,
    diff_against_manifest,
    glob_match,
    read_json,
    read_text,
    sanitize,
    sh,
    tree_files,
    unified_diff,
    utc_now,
    which,
)
from executors import cli_version, codex_default_model

RUBRICS_DIR = EVALS_DIR / "rubrics"
MAX_DOC_CHARS = 24_000
MAX_DIFF_CHARS = 40_000
GRADER_TIMEOUT = 600
MAX_FINAL_MESSAGE_CHARS = 6_000   # of the agent's final message, in the material
MAX_EVIDENCE_CHARS = 300          # of one check's evidence, in the check table
MAX_REASON_CHARS = 600            # of one judge reason, in the result
MAX_RAW_ANSWER_CHARS = 1_000      # of a rejected judge answer, in the result

# The eval registry names the executor. Runs recorded before the `localhost/` prefix was
# added carry `safecontainers/eval-<executor>`, so the prefix is optional.
EVAL_REGISTRY = re.compile(r"(?:localhost/)?safecontainers/eval-(?:claude|codex|none)")
BLIND_REGISTRY = "localhost/safecontainers/eval-x"


def blind(text: str) -> str:
    """``text`` with every eval registry replaced, so that it does not name the executor."""
    return EVAL_REGISTRY.sub(BLIND_REGISTRY, text)


def parse_rubric(text: str) -> list[dict]:
    """Criteria of a rubric file: `### <id>: <title>` followed by `- 0:`, `- 1:`, `- 2:`."""
    criteria = []
    for block in re.split(r"(?m)^### ", text)[1:]:
        head, _, body = block.partition("\n")
        cid, _, title = head.partition(":")
        anchors = {int(m.group(1)): m.group(2).strip()
                   for m in re.finditer(r"(?m)^- ([012]):\s*(.+(?:\n  .+)*)", body)}
        if set(anchors) != {0, 1, 2}:
            raise ValueError(f"rubric criterion '{cid.strip()}' needs anchors 0, 1 and 2")
        criteria.append({"id": cid.strip(), "title": title.strip(), "anchors": anchors})
    if not 4 <= len(criteria) <= 6:
        raise ValueError(f"a rubric has 4 to 6 criteria, found {len(criteria)}")
    return criteria


def validate(raw: str, criteria: list[dict]) -> list[dict] | None:
    """Parse the judge's answer; None unless it is exactly the requested JSON shape."""
    text = raw.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    items = data.get("criteria") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None
    by_id = {}
    for item in items:
        if not isinstance(item, dict):
            return None
        cid, score, reason = item.get("id"), item.get("score"), item.get("reason")
        # type() and not isinstance(): True is an int, and 1.0 == 1 would pass `in (0, 1, 2)`.
        if not isinstance(cid, str) or type(score) is not int or score not in (0, 1, 2) \
                or not isinstance(reason, str) or cid in by_id:
            return None
        by_id[cid] = {"id": cid, "score": score, "reason": reason[:MAX_REASON_CHARS]}
    wanted = [c["id"] for c in criteria]
    if set(by_id) != set(wanted) or len(items) != len(wanted):
        return None
    return [by_id[cid] for cid in wanted]


def collect_materials(case_dir: Path, case: dict, globs: list[str]) -> str:
    """The documents the judge reads, as one text block with machine paths removed."""
    work, baseline = case_dir / "work", case_dir / "baseline"
    values = {k: v for k, v in case.items() if isinstance(v, str)}
    patterns = []
    for pattern in globs:
        for key, value in values.items():
            pattern = pattern.replace("{" + key + "}", value)
        patterns.append(pattern)
    parts = []
    # tree_files() leaves out factory/runs/** as runtime output; the judge reads the run reports.
    runtime = [str(p.relative_to(work)) for p in (work / "factory" / "runs").rglob("*.md")] \
        if (work / "factory" / "runs").is_dir() else []
    for rel in tree_files(work) + sorted(runtime):
        if glob_match(rel, patterns):
            body = read_text(work / rel)
            if len(body) > MAX_DOC_CHARS:
                body = body[:MAX_DOC_CHARS] + "\n[truncated]\n"
            parts.append(f"===== FILE {rel} =====\n{body}")
    diff = diff_against_manifest(read_json(case_dir / "baseline-manifest.json"), work)
    patch = unified_diff(baseline, work, diff, limit=MAX_DIFF_CHARS)
    parts.append(f"===== DIFF against the starting state ({len(diff.changed)} paths) =====\n"
                 f"{patch or '(no change)'}")
    execution = case_dir / "execution.json"
    if execution.exists():
        message = read_json(execution).get("final_message") or ""
        if message:
            parts.append("===== FINAL MESSAGE OF THE AGENT =====\n"
                         + message[:MAX_FINAL_MESSAGE_CHARS])
    return blind(sanitize("\n\n".join(parts), work))


def check_table(score: dict) -> str:
    """The deterministic scorer's checks as a markdown table, without the executor name."""
    rows = ["| check | status | mandatory | evidence |", "|---|---|---|---|"]
    for check in score.get("checks", []):
        evidence = check["evidence"].replace("|", "\\|").replace("\n", " ")[:MAX_EVIDENCE_CHARS]
        rows.append(f"| {check['id']} | {check['status']} | "
                    f"{'yes' if check['mandatory'] else 'no'} | {evidence} |")
    return blind("\n".join(rows))


def build_prompt(rubric_text: str, criteria: list[dict], table: str, materials: str) -> str:
    """The judge prompt: rubric, check table, material and the required answer shape."""
    ids = ", ".join(f'"{c["id"]}"' for c in criteria)
    return f"""You are grading the output of an automated agent that carried out a documented
procedure in a software repository. Grade only what the material below shows. Do not use
tools. Do not reward length or confident wording.

RUBRIC
{rubric_text.strip()}

RESULTS OF AN INDEPENDENT DETERMINISTIC SCORER (it re-ran the builds, tests and scans
itself; treat these as facts and compare the documents with them)
{table}

MATERIAL
{materials}

Answer with one JSON object and nothing else, in exactly this shape:
{{"criteria": [{{"id": "<criterion id>", "score": 0, "reason": "<one sentence>"}}]}}
Each reason cites the material.
There must be exactly one entry for each of these ids, in this order: {ids}.
Each score is the integer 0, 1 or 2 as anchored in the rubric.
"""


def _failed(run) -> str | None:
    """Why an invocation cannot be graded, or None. Its output is then not parsed at all."""
    if run.timed_out:
        return f"timed out after {GRADER_TIMEOUT}s: {run.tail(2)}"
    if run.rc != 0:
        return f"exit status {run.rc}: {run.tail(2)}"
    return None


def _ask_claude(prompt: str, cwd: Path) -> tuple[str, dict]:
    # The prompt goes in on stdin: it can exceed the size limit of one argv element.
    run = sh(["claude", "-p", "--output-format", "json", "--tools", ""], cwd=cwd,
             env={"IS_SANDBOX": "1"}, timeout=GRADER_TIMEOUT, stdin=prompt)
    if why := _failed(run):
        return "", {"model": [], "cost_usd": None, "error": why}
    for line in reversed(run.out.splitlines()):
        if line.startswith("{") and '"type"' in line:
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            return payload.get("result") or "", {
                "model": sorted((payload.get("modelUsage") or {}).keys()),
                "cost_usd": payload.get("total_cost_usd")}
    return "", {"model": [], "cost_usd": None, "error": run.tail(2)}


def _ask_codex(prompt: str, cwd: Path) -> tuple[str, dict]:
    last = cwd / "last-message.txt"
    run = sh(["codex", "exec", "-s", "read-only", "--skip-git-repo-check", "-C", str(cwd),
              "-o", str(last), "-"], cwd=cwd, timeout=GRADER_TIMEOUT, stdin=prompt)
    meta = {"model": [codex_default_model() or "cli-default"], "cost_usd": None}
    if why := _failed(run):
        return "", {**meta, "error": why}
    answer = last.read_text(errors="replace") if last.exists() else ""
    if not answer:
        meta["error"] = run.tail(2)
    return answer, meta


BACKENDS = {"claude": _ask_claude, "codex": _ask_codex}


def ask(backend: str, prompt: str) -> tuple[str, dict]:
    """Send ``prompt`` to one grader backend; return its raw answer and metadata."""
    if backend not in BACKENDS:
        raise ValueError(f"unknown grader backend '{backend}'; known: {', '.join(BACKENDS)}")
    if not which(backend):
        raise InfraError(f"the `{backend}` CLI is not on PATH")
    with tempfile.TemporaryDirectory(prefix="sc-eval-grade-") as tmp:
        return BACKENDS[backend](prompt, Path(tmp))


def grade_case(skill: str, config: dict, case: dict, case_dir: Path, backend: str,
               asker=ask) -> dict:
    """Grade one scored case with one backend. ``asker`` is injectable for tests."""
    rubric_text = read_text(RUBRICS_DIR / f"{skill}.md")
    criteria = parse_rubric(rubric_text)
    score = read_json(case_dir / "score.json")
    materials = collect_materials(case_dir, case, config.get("grader_materials", []))
    prompt = build_prompt(rubric_text, criteria, check_table(score), materials)
    result = {"skill": skill, "case": case["name"], "executor": score.get("executor"),
              "grader": backend, "grader_cli": cli_version(backend), "date": utc_now(),
              "rubric": f"rubrics/{skill}.md", "attempts": 0, "status": "invalid",
              "criteria": [], "prompt_chars": len(prompt)}
    for attempt in (1, 2):
        result["attempts"] = attempt
        # error and last_raw_answer describe the latest attempt only.
        result.pop("error", None)
        result.pop("last_raw_answer", None)
        raw, meta = asker(backend, prompt)
        result.update({k: v for k, v in meta.items() if v})
        parsed = None if meta.get("error") else validate(raw, criteria)
        if parsed is not None:
            result.update({"status": "ok", "criteria": parsed,
                           "total": sum(c["score"] for c in parsed),
                           "max": 2 * len(criteria)})
            break
        result["last_raw_answer"] = raw[:MAX_RAW_ANSWER_CHARS]
    return result


def agreement(first: dict, second: dict) -> dict | None:
    """Exact-agreement rate of two graders over the criteria both scored."""
    if first.get("status") != "ok" or second.get("status") != "ok":
        return None
    a = {c["id"]: c["score"] for c in first["criteria"]}
    b = {c["id"]: c["score"] for c in second["criteria"]}
    shared = sorted(set(a) & set(b))
    if not shared:
        return None
    same = sum(1 for cid in shared if a[cid] == b[cid])
    return {"criteria": len(shared), "exact": same, "rate": round(same / len(shared), 3)}
