# evals: skill evals

A harness that answers one question per case: when a coding agent is told to follow one
of the skills in `.claude/skills/`, does the repository end up in a state that passes
checks the harness runs itself? The executor is an agent CLI (`claude -p` or
`codex exec`). The result comes from a deterministic scorer that checks the working tree and,
where the case calls for it, rebuilds, re-tests and re-scans the images
([what each scorer checks](../wiki/evals-reference.md#cases-and-what-the-scorers-check));
nothing the agent wrote is accepted as proof. An optional LLM judge grades the documents
against a fixed rubric.

This file is an orientation. The harness is explained in
[wiki/skills-and-evals.md](../wiki/skills-and-evals.md), and its reference is
[wiki/evals-reference.md](../wiki/evals-reference.md).

## Layout

```
run.py                   the command line: list, prepare, execute, score, run, grade, report
common.py scoring.py     working copy, baseline manifest, fixtures, redaction; shared checks
executors.py grade.py    the agent CLIs; the rubric grader
report.py                summary.md and summary.json of a results directory
prompt-rules.md          rules appended to every executor prompt
skills/<skill>/
  cases.yaml             the cases of the skill
  prompt.md              the task prompt (it names the skill file; it does not repeat it)
  score.py               the deterministic scorer
  answers.yaml           reference answers, where a case has a ground truth
  fixtures/<case>/       starting state of a case, as an overlay on the repository
rubrics/<skill>.md       criteria for the LLM judge
tests/                   unit tests and mutation tables of the scorers (no docker)
results/<label>/         recorded outcomes: score.json, grade-<judge>.json, summary.md/json
                         per case; summary.md and summary.json per label
runs/                    working copies, logs and diffs of runs; ignored by git
```

## Commands

Run from the repository root.

```bash
python3 evals/run.py list                                   # every case with status and timeout
python3 evals/run.py run --skill upstream-test-discovery --case httpd --executor claude
python3 evals/run.py report                                 # summary.md of today's label
python3 -m pytest evals/tests -q                            # the harness's own tests

# score work done by hand: prepare the working copy, edit it, then score it
python3 evals/run.py prepare --skill factory-nightly --case bump-nats --executor none
#   ... edit evals/runs/<run-id>/factory-nightly/none/bump-nats/work/ ...
python3 evals/run.py score   --skill factory-nightly --case bump-nats --executor none

# grade a case already scored under the same --run-id (it reads that score.json);
# needs the claude and codex CLIs for --grader both
python3 evals/run.py grade --skill distroless-migration --case caddy --executor claude --grader both
```

`run` is `prepare`, `execute` and `score` in sequence; `<run-id>` defaults to today's UTC
date. The executors run with permission prompts disabled, because the skills build and run
containers: run the evals in a disposable VM or container that holds nothing you would mind
an agent reading or deleting.

## Where things are explained

| Question | Read |
|---|---|
| The skills, the subcommands, `result` and `score`, hard-fail conditions | [skills-and-evals.md](../wiki/skills-and-evals.md) |
| The cases and what each scorer checks | [Cases and what the scorers check](../wiki/evals-reference.md#cases-and-what-the-scorers-check) |
| Prerequisites, every option | [Prerequisites](../wiki/evals-reference.md#prerequisites), [Commands](../wiki/evals-reference.md#commands) |
| Which files a run records, and which stay local | [What is recorded, and where](../wiki/evals-reference.md#what-is-recorded-and-where) |
| Measured run times and disk use | [Run time and disk](../wiki/evals-reference.md#run-time-and-disk) |
| How the scorers were validated | [Scorer validation](../wiki/evals-reference.md#scorer-validation) |
| Adding a case or a skill | [Adding a case](../wiki/evals-reference.md#adding-a-case) |
| What the results do not show | [Limits](../wiki/evals-reference.md#limits) |
