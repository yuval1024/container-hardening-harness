# Skill eval results: validation-mutated

## What ran

- `none`: no agent; the tree was scored as prepared (scorer validation).

The records keep the outcome only: result, score, hard-fail flag and the status of each check. Agent messages, models, versions, timings and costs are not published.

The skills were revised after these runs; the changes are listed in `evals/results/2026-12-09/NOTES.md` ("Skill changes after these runs"). The results were not re-run on the new text.

Each cell is one run (n = 1). A single run is not statistically meaningful: the same executor can pass a case once and fail it the next time. The table compares configured agent systems (CLI + model + settings), not models. No run without the skill was made, so the results show whether skill + agent produce a passing result, not that the skill is what made the difference.

`PASS` needs every mandatory check to pass and no hard-fail; the number is the weighted share of checks passed. `ERROR` is an infrastructure failure during scoring and is not a score. `INCOMPLETE` means mandatory checks were skipped (docker checks disabled, or a check skipped on request).

## cve-reproduce

| case | none |
|---|---|
| reference-cve | FAIL 0.75 |

Scored through a validation hook (not the case's own output):

- reference-cve [none]: `{"case_override": {"cve_case": "CVE-2026-38752-caddy", "cve_id": "CVE-2026-38752", "image": "caddy", "name": "reference-cve"}}`

Failed checks:

- reference-cve [none]: failed: `verdict-name-blind` (details: `cve-reproduce/none/reference-cve/score.json`)

## distroless-migration

| case | none |
|---|---|
| gitea | FAIL 0.00 (hard-fail) |

Failed checks:

- gitea [none]: failed: `allowed-edits`, `image-not-migrated`, `runtime-base-unchanged`, `stop-recorded` (details: `distroless-migration/none/gitea/score.json`)

## factory-nightly

| case | none |
|---|---|
| dry-run-3 | FAIL 0.75 |

Failed checks:

- dry-run-3 [none]: failed: `sweep-covers-prebuilt` (details: `factory-nightly/none/dry-run-3/score.json`)

## new-image

| case | none |
|---|---|
| registry | FAIL 0.79 (2 mandatory checks skipped) |

Scored through a validation hook (not the case's own output):

- registry [none]: `{"as_image": "nats", "as_port": 4222, "skip": ["upstream-quick"]}`

Failed checks:

- registry [none]: failed: `contract-test`, `final-user-non-root[2.14]`, `build-md-present[2.14]`, `probe-starts[2.14]`, `probe-non-root[2.14]`, `probe-serves[2.14]`, `functional-tests-hardened[2.14]` (details: `new-image/none/registry/score.json`)

## upstream-test-discovery

| case | none |
|---|---|
| httpd | FAIL 0.33 |

Failed checks:

- httpd [none]: failed: `field-suite_location`, `field-runner`, `field-class`, `field-license` (details: `upstream-test-discovery/none/httpd/score.json`)
