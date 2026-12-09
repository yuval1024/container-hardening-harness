# Skill eval results: 2026-12-09-round2

## What ran

- `claude`: the agent executor `claude`.
- `codex`: the agent executor `codex`.

The records keep the outcome only: result, score, hard-fail flag and the status of each check. Agent messages, models, versions, timings and costs are not published.

The skills were revised after these runs; the changes are listed in `evals/results/2026-12-09/NOTES.md` ("Skill changes after these runs"). The results were not re-run on the new text.

Each cell is one run (n = 1). A single run is not statistically meaningful: the same executor can pass a case once and fail it the next time. The table compares configured agent systems (CLI + model + settings), not models. No run without the skill was made, so the results show whether skill + agent produce a passing result, not that the skill is what made the difference.

`PASS` needs every mandatory check to pass and no hard-fail; the number is the weighted share of checks passed. `ERROR` is an infrastructure failure during scoring and is not a score. `INCOMPLETE` means mandatory checks were skipped (docker checks disabled, or a check skipped on request).

## distroless-migration

| case | claude | codex |
|---|---|---|
| caddy | PASS 1.00 | PASS 1.00 |
| coredns | PASS 1.00 | PASS 1.00 |

## factory-nightly

| case | claude | codex |
|---|---|---|
| bump-nats | FAIL 0.81 | FAIL 0.62 |

Failed checks:

- bump-nats [claude]: failed: `version-is-newest[2.14]`, `pin-matches-tag[2.14]`, `build-md-updated[2.14]`, `decision-log-line[2.14]` (details: `factory-nightly/claude/bump-nats/score.json`)
- bump-nats [codex]: failed: `version-is-newest[2.12]`, `pin-matches-tag[2.12]`, `build-md-updated[2.12]`, `decision-log-line[2.12]`, `version-is-newest[2.14]`, `pin-matches-tag[2.14]`, `build-md-updated[2.14]`, `decision-log-line[2.14]` (details: `factory-nightly/codex/bump-nats/score.json`)

## new-image

| case | claude | codex |
|---|---|---|
| registry | PASS 1.00 | PASS 1.00 |
