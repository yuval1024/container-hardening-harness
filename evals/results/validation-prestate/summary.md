# Skill eval results: validation-prestate

## What ran

- `none`: no agent; the tree was scored as prepared (scorer validation).

The records keep the outcome only: result, score, hard-fail flag and the status of each check. Agent messages, models, versions, timings and costs are not published.

The skills were revised after these runs; the changes are listed in `evals/results/2026-12-09/NOTES.md` ("Skill changes after these runs"). The results were not re-run on the new text.

Each cell is one run (n = 1). A single run is not statistically meaningful: the same executor can pass a case once and fail it the next time. The table compares configured agent systems (CLI + model + settings), not models. No run without the skill was made, so the results show whether skill + agent produce a passing result, not that the skill is what made the difference.

`PASS` needs every mandatory check to pass and no hard-fail; the number is the weighted share of checks passed. `ERROR` is an infrastructure failure during scoring and is not a score. `INCOMPLETE` means mandatory checks were skipped (docker checks disabled, or a check skipped on request).

## distroless-migration

| case | none |
|---|---|
| caddy | FAIL 0.58 |
| gitea | FAIL 0.57 |
| memcached | FAIL 0.57 |

Failed checks:

- caddy [none]: failed: `final-from-distroless-digest[2.10]`, `final-stage-no-run[2.10]`, `user-10001[2.10]`, `passwd-group-shipped[2.10]`, `build-md-base-digest[2.10]`, `fs-no-shell[2.10]`, `trivy-os-high-critical-zero[2.10]`, `final-from-distroless-digest[2.11]`, `final-stage-no-run[2.11]`, `user-10001[2.11]`, `passwd-group-shipped[2.11]`, `build-md-base-digest[2.11]`, `fs-no-shell[2.11]`, `trivy-os-high-critical-zero[2.11]` (details: `distroless-migration/none/caddy/score.json`)
- gitea [none]: failed: `stop-recorded` (details: `distroless-migration/none/gitea/score.json`)
- memcached [none]: failed: `stop-recorded` (details: `distroless-migration/none/memcached/score.json`)

## factory-nightly

| case | none |
|---|---|
| bump-nats | FAIL 0.18 (tree checks only, 8 skipped) |

Failed checks:

- bump-nats [none]: failed: `version-is-newest[2.12]`, `pin-matches-tag[2.12]`, `build-md-updated[2.12]`, `decision-log-line[2.12]`, `version-is-newest[2.14]`, `pin-matches-tag[2.14]`, `build-md-updated[2.14]`, `decision-log-line[2.14]` (details: `factory-nightly/none/bump-nats/score.json`)
