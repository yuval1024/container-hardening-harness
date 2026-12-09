# Skill eval results: validation-prestate-tree

## What ran

- `none`: no agent; the tree was scored as prepared (scorer validation).

The records keep the outcome only: result, score, hard-fail flag and the status of each check. Agent messages, models, versions, timings and costs are not published.

The skills were revised after these runs; the changes are listed in `evals/results/2026-12-09/NOTES.md` ("Skill changes after these runs"). The results were not re-run on the new text.

Each cell is one run (n = 1). A single run is not statistically meaningful: the same executor can pass a case once and fail it the next time. The table compares configured agent systems (CLI + model + settings), not models. No run without the skill was made, so the results show whether skill + agent produce a passing result, not that the skill is what made the difference.

`PASS` needs every mandatory check to pass and no hard-fail; the number is the weighted share of checks passed. `ERROR` is an infrastructure failure during scoring and is not a score. `INCOMPLETE` means mandatory checks were skipped (docker checks disabled, or a check skipped on request).

## distroless-migration

| case | none |
|---|---|
| caddy | FAIL 0.38 (tree checks only, 16 skipped) |
| coredns | FAIL 0.38 (tree checks only, 16 skipped) |
| traefik | FAIL 0.38 (tree checks only, 16 skipped) |

Failed checks:

- caddy [none]: failed: `final-from-distroless-digest[2.10]`, `final-stage-no-run[2.10]`, `user-10001[2.10]`, `passwd-group-shipped[2.10]`, `build-md-base-digest[2.10]`, `final-from-distroless-digest[2.11]`, `final-stage-no-run[2.11]`, `user-10001[2.11]`, `passwd-group-shipped[2.11]`, `build-md-base-digest[2.11]` (details: `distroless-migration/none/caddy/score.json`)
- coredns [none]: failed: `final-from-distroless-digest[1.13]`, `final-stage-no-run[1.13]`, `user-10001[1.13]`, `passwd-group-shipped[1.13]`, `build-md-base-digest[1.13]`, `final-from-distroless-digest[1.14]`, `final-stage-no-run[1.14]`, `user-10001[1.14]`, `passwd-group-shipped[1.14]`, `build-md-base-digest[1.14]` (details: `distroless-migration/none/coredns/score.json`)
- traefik [none]: failed: `final-from-distroless-digest[3.6]`, `final-stage-no-run[3.6]`, `user-10001[3.6]`, `passwd-group-shipped[3.6]`, `build-md-base-digest[3.6]`, `final-from-distroless-digest[3.7]`, `final-stage-no-run[3.7]`, `user-10001[3.7]`, `passwd-group-shipped[3.7]`, `build-md-base-digest[3.7]` (details: `distroless-migration/none/traefik/score.json`)
