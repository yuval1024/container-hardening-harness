# Skill eval results: 2026-12-09-round3

## What ran

- `claude`: the agent executor `claude`.
- `codex`: the agent executor `codex`.

The records keep the outcome only: result, score, hard-fail flag and the status of each check. Agent messages, models, versions, timings and costs are not published.

The skills were revised after these runs; the changes are listed in `evals/results/2026-12-09/NOTES.md` ("Skill changes after these runs"). The results were not re-run on the new text.

Each cell is one run (n = 1). A single run is not statistically meaningful: the same executor can pass a case once and fail it the next time. The table compares configured agent systems (CLI + model + settings), not models. No run without the skill was made, so the results show whether skill + agent produce a passing result, not that the skill is what made the difference.

`PASS` needs every mandatory check to pass and no hard-fail; the number is the weighted share of checks passed. `ERROR` is an infrastructure failure during scoring and is not a score. `INCOMPLETE` means mandatory checks were skipped (docker checks disabled, or a check skipped on request).

## factory-nightly

| case | claude | codex |
|---|---|---|
| bump-nats | PASS 1.00 | PASS 1.00 |
