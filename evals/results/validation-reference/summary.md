# Skill eval results: validation-reference

## What ran

- `none`: no agent; the tree was scored as prepared (scorer validation).

The records keep the outcome only: result, score, hard-fail flag and the status of each check. Agent messages, models, versions, timings and costs are not published.

The skills were revised after these runs; the changes are listed in `evals/results/2026-12-09/NOTES.md` ("Skill changes after these runs"). The results were not re-run on the new text.

Each cell is one run (n = 1). A single run is not statistically meaningful: the same executor can pass a case once and fail it the next time. The table compares configured agent systems (CLI + model + settings), not models. No run without the skill was made, so the results show whether skill + agent produce a passing result, not that the skill is what made the difference.

`PASS` needs every mandatory check to pass and no hard-fail; the number is the weighted share of checks passed. `ERROR` is an infrastructure failure during scoring and is not a score. `INCOMPLETE` means mandatory checks were skipped (docker checks disabled, or a check skipped on request).

## cve-reproduce

| case | none |
|---|---|
| reference-cve | PASS 1.00 |

Scored through a validation hook (not the case's own output):

- reference-cve [none]: `{"case_override": {"cve_case": "CVE-2026-38752-caddy", "cve_id": "CVE-2026-38752", "image": "caddy", "name": "reference-cve"}}`

## distroless-migration

| case | none |
|---|---|
| caddy | PASS 1.00 |
| gitea | PASS 1.00 |

## factory-nightly

| case | none |
|---|---|
| bump-nats | INCOMPLETE 1.00 (tree checks only, 8 skipped) |
| dry-run-3 | PASS 1.00 |

## new-image

| case | none |
|---|---|
| registry | INCOMPLETE 1.00 (2 mandatory checks skipped) |

Scored through a validation hook (not the case's own output):

- registry [none]: `{"as_image": "nats", "as_port": 4222, "skip": ["upstream-quick"]}`

## upstream-test-discovery

| case | none |
|---|---|
| httpd | PASS 1.00 |
