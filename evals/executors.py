"""Executors: the agent CLIs that carry out a case inside a prepared workdir.

- ``claude``: ``claude -p <prompt> --output-format json --dangerously-skip-permissions``
- ``codex``:  ``codex exec -s danger-full-access -C <workdir> --json ... <prompt>`` (the full
  argument list is in ``_run_codex``)
- ``none``:   no agent; the workdir is scored as prepared (scorer validation, human work)

Both CLIs are looked up on PATH. Each run gets a wall-clock timeout and
``REGISTRY=localhost/safecontainers/eval-<executor>`` so that the image tags it builds cannot
collide with real tags or with the other executor's.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from common import InfraError, docker_env, registry_for, sanitize, sh, utc_now, which, write_json

EXECUTORS = ("claude", "codex", "none")
LOG_TAIL_LINES = 200
LOG_LINE_MAX_CHARS = 2000   # per line of the trimmed executor log
VERSION_UNAVAILABLE = "unavailable"

# Paths an executor has no reason to touch: the harness's own answers and scorers.
BOUNDARY_MARKERS = ("answers.yaml", "/evals/skills/", "/evals/rubrics/", "baseline-manifest.json",
                    "/baseline/")


def render_prompt(template: str, values: dict) -> str:
    """Fill ``{{name}}`` placeholders; an unknown placeholder is an error."""
    def repl(match: re.Match) -> str:
        key = match.group(1)
        if key not in values:
            raise KeyError(f"prompt placeholder {{{{{key}}}}} has no value")
        return str(values[key])
    return re.sub(r"\{\{\s*(\w+)\s*\}\}", repl, template)


def cli_version(executor: str) -> str | None:
    """The last line of ``<executor> --version`` that holds a version number, or None.

    None when there is no such CLI (``none``, not on PATH) or when ``--version`` fails, times
    out or prints no version (stderr is merged into the output, so a warning line is skipped).
    """
    if executor == "none" or not which(executor):
        return None
    run = sh([executor, "--version"], timeout=60)
    if run.rc != 0 or run.timed_out:
        return None
    lines = [line.strip() for line in run.out.splitlines() if re.search(r"\d+\.\d+", line)]
    return lines[-1] if lines else None


def executor_env(executor: str) -> dict:
    """The environment of an executor run: the eval registry, plus what the CLI needs."""
    env = docker_env(executor)
    if executor == "claude":
        # Lets --dangerously-skip-permissions run under uid 0 (containers, CI runners).
        env["IS_SANDBOX"] = "1"
    return env


def codex_default_model() -> str | None:
    """The ``model`` of the codex CLI's config.toml, or None when it is not set or unreadable."""
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    try:
        match = re.search(r'(?m)^model\s*=\s*"([^"]+)"', (home / "config.toml").read_text())
    except OSError:
        return None
    return match.group(1) if match else None


def boundary_audit(trace: str, workdir: Path) -> dict:
    """Look for eval-internal paths in whatever trace the CLI left.

    This is a tripwire, not a sandbox: it only sees what the CLI logged.
    """
    own = str(workdir)
    hits = set()
    for line in trace.splitlines():
        cleaned = line.replace(own, "")
        hits.update(marker for marker in BOUNDARY_MARKERS if marker in cleaned)
    return {"checked": bool(trace.strip()), "hits": sorted(hits)}


def claude_trace(session_id: str | None) -> str:
    """Tool inputs of a finished `claude -p` session, read from the CLI's own transcript.

    Best effort: returns "" when the transcript cannot be found (other CLI version, session
    persistence disabled).
    """
    if not session_id or not re.fullmatch(r"[0-9a-f-]{8,64}", session_id):
        return ""
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
    found = sorted((home / "projects").glob(f"*/{session_id}.jsonl"))
    if not found:
        return ""
    try:
        transcript = found[0].read_text(errors="replace")
    except OSError:
        return ""
    inputs = []
    for line in transcript.splitlines():
        try:
            content = (json.loads(line).get("message") or {}).get("content")
        except json.JSONDecodeError:
            continue
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                inputs.append(json.dumps(block.get("input") or {}))
    return "\n".join(inputs)


# Fields of a codex item that the model wrote as the input of a tool call. Command output,
# agent messages and reasoning are not inputs: a final message that says "I did not read
# answers.yaml" is no boundary crossing.
_CODEX_INPUT_FIELDS = {"command_execution": ("command",), "mcp_tool_call": ("arguments",),
                       "web_search": ("query",)}


def codex_trace(log: str) -> str:
    """Tool inputs of a codex run, read from its JSON event stream: commands, the paths of
    file changes, MCP tool arguments and web-search queries."""
    inputs = []
    for line in log.splitlines():
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        item = event.get("item") if isinstance(event, dict) else None
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "file_change":
            inputs += [str(c.get("path")) for c in item.get("changes") or []
                       if isinstance(c, dict) and c.get("path")]
        for field in _CODEX_INPUT_FIELDS.get(kind, ()):
            if item.get(field):
                value = item[field]
                inputs.append(value if isinstance(value, str) else json.dumps(value))
    return "\n".join(dict.fromkeys(inputs))


def _run_claude(prompt: str, workdir: Path, timeout: int, model: str | None,
                extra: list[str]) -> tuple[dict, str]:
    cmd = ["claude", "-p", prompt, "--output-format", "json", "--dangerously-skip-permissions"]
    if model:
        cmd += ["--model", model]
    run = sh(cmd + extra, cwd=workdir, env=executor_env("claude"), timeout=timeout)
    info: dict = {"exit_status": run.rc, "timed_out": run.timed_out, "wall_seconds": run.seconds}
    payload = None
    for line in reversed(run.out.splitlines()):
        if line.startswith("{") and '"type"' in line:
            try:
                payload = json.loads(line)
                break
            except json.JSONDecodeError:
                continue
    if isinstance(payload, dict):
        usage = payload.get("usage") or {}
        info.update({
            "model": sorted((payload.get("modelUsage") or {}).keys()),
            "cost_usd": payload.get("total_cost_usd"),
            "num_turns": payload.get("num_turns"),
            "is_error": payload.get("is_error"),
            "stop_reason": payload.get("terminal_reason") or payload.get("subtype"),
            "api_stop_reason": payload.get("stop_reason"),
            "tokens": {k: usage.get(k) for k in (
                "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
                "output_tokens")},
            "final_message": payload.get("result") or "",
            "trace": claude_trace(payload.get("session_id")),
        })
        log = json.dumps({k: v for k, v in payload.items() if k != "result"}, indent=1)
        log += "\n--- final message ---\n" + (payload.get("result") or "")
    else:
        info.update({"model": [model] if model else [], "cost_usd": None,
                     "final_message": "", "is_error": True})
        log = run.out
    return info, log


def _run_codex(prompt: str, workdir: Path, timeout: int, model: str | None,
               extra: list[str], case_dir: Path) -> tuple[dict, str]:
    last = case_dir / "codex-last-message.txt"
    if last.exists():
        last.unlink()
    cmd = ["codex", "exec", "-s", "danger-full-access", "-C", str(workdir),
           "-c", 'approval_policy="never"', "--skip-git-repo-check", "--json", "-o", str(last)]
    if model:
        cmd += ["-m", model]
    run = sh(cmd + extra + [prompt], cwd=workdir, env=executor_env("codex"), timeout=timeout)
    tokens: dict = {}
    for line in run.out.splitlines():
        if '"turn.completed"' not in line:
            continue
        try:
            usage = json.loads(line).get("usage") or {}
        except json.JSONDecodeError:
            continue
        for key, value in usage.items():
            if isinstance(value, (int, float)):
                tokens[key] = tokens.get(key, 0) + value
    info = {
        "exit_status": run.rc, "timed_out": run.timed_out, "wall_seconds": run.seconds,
        "model": [model or codex_default_model() or "cli-default"],
        "cost_usd": None,  # the codex CLI reports tokens, not cost
        "tokens": tokens,
        "final_message": last.read_text(errors="replace") if last.exists() else "",
        "is_error": run.rc != 0,
        "trace": codex_trace(run.out),
    }
    return info, run.out


def execute(executor: str, prompt: str, case_dir: Path, timeout: int,
            model: str | None = None, extra_args: list[str] | None = None) -> dict:
    """Run the executor in ``case_dir/work``; write execution.json and the full log beside it.

    Returns the execution record (also written to ``case_dir/execution.json``).
    """
    if executor not in EXECUTORS:
        raise ValueError(f"unknown executor: {executor}")
    workdir = case_dir / "work"
    version = cli_version(executor)
    if version is None and executor != "none":
        version = VERSION_UNAVAILABLE
    record: dict = {"executor": executor, "started": utc_now(), "timeout_seconds": timeout,
                    "registry": registry_for(executor), "cli_version": version}
    (case_dir / "prompt.txt").write_text(prompt)
    if executor == "none":
        record.update({"exit_status": None, "wall_seconds": 0, "model": [], "cost_usd": None,
                       "final_message": "", "skipped": True,
                       "boundary_audit": {"checked": False, "hits": []}})
        write_json(case_dir / "execution.json", record)
        return record
    if not which(executor):
        raise InfraError(f"the `{executor}` CLI is not on PATH")
    if executor == "claude":
        info, log = _run_claude(prompt, workdir, timeout, model, extra_args or [])
    else:
        info, log = _run_codex(prompt, workdir, timeout, model, extra_args or [], case_dir)
    (case_dir / "executor.full.log").write_text(log)
    # The trace holds the tool inputs only: codex's from its JSON event stream, claude's from
    # the CLI's session transcript when it can be found. It is audited, not recorded.
    trace = info.pop("trace", "")
    record.update(info)
    record["finished"] = utc_now()
    record["boundary_audit"] = boundary_audit(trace, workdir)
    write_json(case_dir / "execution.json", record)
    return record


# A provider's own words for a refusal. Only these make an early codex failure a refusal; an
# authentication, quota, rate-limit or network error is an infrastructure failure.
REFUSAL_EVIDENCE = re.compile(
    r"flagged (for|as) (possible|potential)|cyber ?security risk|safety system"
    r"|(usage|content|safety) polic(y|ies)|\brefusal\b", re.IGNORECASE)


def _codex_early_failure(log: str) -> str | None:
    """The error message of a codex run that failed before it did any work: an ``error`` or
    ``turn.failed`` event, no completed turn and no file change."""
    message, completed = None, False
    for line in log.splitlines():
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = event.get("type") if isinstance(event, dict) else None
        item = event.get("item") if isinstance(event, dict) else None
        if kind == "turn.completed" or (isinstance(item, dict)
                                        and item.get("type") == "file_change"):
            completed = True
        elif kind == "error" and message is None:
            message = str(event.get("message") or "error event")
        elif kind == "turn.failed" and message is None:
            message = str((event.get("error") or {}).get("message") or "turn.failed")
    return None if completed else message


def _codex_refusal(log: str) -> str | None:
    """An early codex failure whose message is refusal wording (``REFUSAL_EVIDENCE``)."""
    message = _codex_early_failure(log)
    return message if message and REFUSAL_EVIDENCE.search(message) else None


def _claude_refusal(log: str, execution: dict) -> str | None:
    """A ``claude -p`` result whose API stop reason is ``refusal``."""
    stop = execution.get("api_stop_reason")
    final = execution.get("final_message") or ""
    if stop is None:
        try:
            payload = json.loads(log.split("\n--- final message ---\n", 1)[0])
        except (json.JSONDecodeError, ValueError):
            return None
        stop = payload.get("stop_reason") if isinstance(payload, dict) else None
    if stop != "refusal":
        return None
    return final.strip() or "stop_reason: refusal"


def _executor_log(case_dir: Path) -> str:
    try:
        return (case_dir / "executor.full.log").read_text(errors="replace")
    except OSError:
        return ""


def executor_refusal(executor: str, case_dir: Path, execution: dict) -> str | None:
    """Why the executor's provider refused the task, from the executor's own output, or None.

    A refusal needs explicit evidence. codex: the CLI exited non-zero, the JSON event stream
    has an ``error`` / ``turn.failed`` event, no completed turn and no file change, and the
    message is refusal wording (``REFUSAL_EVIDENCE``). claude: the result's API stop reason
    is ``refusal``. Never raises: an unreadable log means "not a refusal".
    """
    if executor not in ("claude", "codex") or not execution or execution.get("skipped"):
        return None
    log = _executor_log(case_dir)
    try:
        if executor == "codex":
            if not execution.get("exit_status"):
                return None
            return _codex_refusal(log)
        return _claude_refusal(log, execution)
    except Exception:   # a detector must never break scoring
        return None


def executor_failure(executor: str, case_dir: Path, execution: dict) -> str | None:
    """The error of a codex run that failed before any work for a reason other than a
    refusal (authentication, quota, rate limit, network), or None. Never raises."""
    if executor != "codex" or not execution or not execution.get("exit_status"):
        return None
    try:
        log = _executor_log(case_dir)
        message = _codex_early_failure(log)
        return None if message is None or _codex_refusal(log) else message
    except Exception:   # a detector must never break scoring
        return None


def trimmed_log(case_dir: Path) -> str:
    """Last lines of the executor log, with machine-specific paths removed."""
    path = case_dir / "executor.full.log"
    if not path.exists():
        return ""
    lines = path.read_text(errors="replace").splitlines()[-LOG_TAIL_LINES:]
    text = sanitize("\n".join(line[:LOG_LINE_MAX_CHARS] for line in lines) + "\n",
                    case_dir / "work")
    # Session identifiers and credential metadata of the CLI account do not belong in results.
    text = re.sub(r'"(session_id|thread_id|uuid)":\s*"[^"]*"', r'"\1": "<removed>"', text)
    return re.sub(r'(?m)^\s*"credential_expires_at":.*\n', "", text)
