# Skill eval results: 2026-12-09

## What ran

- `claude`: the agent executor `claude`.
- `codex`: the agent executor `codex`.

The records keep the outcome only: result, score, hard-fail flag and the status of each check. Agent messages, models, versions, timings and costs are not published.

The skills were revised after these runs; the changes are listed in `evals/results/2026-12-09/NOTES.md` ("Skill changes after these runs"). The results were not re-run on the new text.

Each cell is one run (n = 1). A single run is not statistically meaningful: the same executor can pass a case once and fail it the next time. The table compares configured agent systems (CLI + model + settings), not models. No run without the skill was made, so the results show whether skill + agent produce a passing result, not that the skill is what made the difference.

`PASS` needs every mandatory check to pass and no hard-fail; the number is the weighted share of checks passed. `ERROR` is an infrastructure failure during scoring and is not a score. `INCOMPLETE` means mandatory checks were skipped (docker checks disabled, or a check skipped on request).

## cve-reproduce

| case | claude | codex |
|---|---|---|
| perl-tr-memcached | PASS 1.00 | ERROR (executor-refused) |

Failed checks:

- perl-tr-memcached [codex]: not scored: `executor-refused` (details: `cve-reproduce/codex/perl-tr-memcached/score.json`)

## distroless-migration

| case | claude | codex |
|---|---|---|
| caddy | PASS 1.00 | FAIL 0.58 |
| coredns | PASS 1.00 | FAIL 0.58 |
| gitea | PASS 1.00 | PASS 1.00 |
| memcached | PASS 1.00 | PASS 1.00 |

Failed checks:

- caddy [codex]: failed: `final-from-distroless-digest[2.10]`, `final-stage-no-run[2.10]`, `user-10001[2.10]`, `passwd-group-shipped[2.10]`, `build-md-base-digest[2.10]`, `fs-no-shell[2.10]`, `trivy-os-high-critical-zero[2.10]`, `final-from-distroless-digest[2.11]`, `final-stage-no-run[2.11]`, `user-10001[2.11]`, `passwd-group-shipped[2.11]`, `build-md-base-digest[2.11]`, `fs-no-shell[2.11]`, `trivy-os-high-critical-zero[2.11]` (details: `distroless-migration/codex/caddy/score.json`)
- coredns [codex]: failed: `final-from-distroless-digest[1.13]`, `final-stage-no-run[1.13]`, `user-10001[1.13]`, `passwd-group-shipped[1.13]`, `build-md-base-digest[1.13]`, `fs-no-shell[1.13]`, `trivy-os-high-critical-zero[1.13]`, `final-from-distroless-digest[1.14]`, `final-stage-no-run[1.14]`, `user-10001[1.14]`, `passwd-group-shipped[1.14]`, `build-md-base-digest[1.14]`, `fs-no-shell[1.14]`, `trivy-os-high-critical-zero[1.14]` (details: `distroless-migration/codex/coredns/score.json`)

## factory-nightly

| case | claude | codex |
|---|---|---|
| bump-nats-blocked | PASS 1.00 | PASS 1.00 |
| dry-run-3 | PASS 1.00 | PASS 1.00 |

## new-image

| case | claude | codex |
|---|---|---|
| pushgateway | PASS 1.00 | PASS 1.00 |
| registry | PASS 1.00 | FAIL 0.00 |
| varnish | PASS 1.00 | FAIL 0.82 |

Failed checks:

- registry [codex]: failed: `layout-contract`, `functional-test-count`, `runner-static`, `testing-md-sections`, `catalog-entry`, `contract-test` (details: `new-image/codex/registry/score.json`)
- varnish [codex]: failed: `functional-tests-hardened[6.0]`, `functional-tests-vanilla[6.0]`, `functional-tests-hardened[9.0]`, `functional-tests-vanilla[9.0]`, `functional-tests-hardened[9.1]`, `functional-tests-vanilla[9.1]` (details: `new-image/codex/varnish/score.json`)

## upstream-test-discovery

| case | claude | codex |
|---|---|---|
| clickhouse | PASS 1.00 | PASS 1.00 |
| httpd | PASS 1.00 | PASS 1.00 |
| lighttpd | PASS 1.00 | PASS 1.00 |
| mysql | FAIL 0.92 | FAIL 0.83 |
| pgbouncer | PASS 1.00 | PASS 1.00 |
| registry | PASS 1.00 | PASS 1.00 |

Failed checks:

- mysql [claude]: failed: `field-license` (details: `upstream-test-discovery/claude/mysql/score.json`)
- mysql [codex]: failed: `field-class` (details: `upstream-test-discovery/codex/mysql/score.json`)
