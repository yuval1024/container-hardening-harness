# SafeContainers

Hardened rebuilds of 21 widely used official upstream container images: built from verified upstream
source, run as a non-root user, and kept honest by tests, scans and exploit replays that you
can re-run. Ten of them (single-binary Go services) ship on a distroless runtime with no shell.

Every image in the catalog comes with:

- a **build receipt** (`BUILD.md`) — the exact source pin, base images, toolchain and flags;
- a **functional test suite** that must pass on the hardened image *and* on the official one;
- the **upstream project's own test suite**: for 9 images it is driven against the built
  binary or install tree from a test container, for 12 it runs on the same checkout and
  toolchain that produced the binary;
- a **vulnerability comparison** against the official image, produced by a tool in this repo;
- **Claude Code skills** that onboard a new image, move a runtime to distroless, watch for new
  releases and CVEs, and reproduce a CVE against both images — plus an **eval harness** that
  checks whether an agent following a skill produces a result that passes independent gates.

This is a recipe-and-evidence repository. It does not publish images or signatures and makes
no patch-SLA promise; see [Limitations](#limitations).

<p align="center"><img src="docs/demo.gif" alt="37-second terminal demo: official vs hardened images, a live Trivy comparison, and 4 real exploits that work on the official images and fail on the hardened ones" width="800"></p>

## Why

Official images are convenient. Two things work against them over time:

1. **A tag is frozen the day it stops being rebuilt.** `memcached:1.6.31` was last pushed in
   October 2024. A CVE published since then in any package it carries is still inside.
2. **The runtime carries more than the application needs.** A shell, a package manager,
   `awk`, `perl`: none of them serves a request, and all of them help someone who got in.

Rebuilding with today's package updates addresses the first; a minimal runtime addresses the
second. This catalog rebuilds all 21 images (the C/C++ and JVM ones on a freshly updated
Debian 12 slim, while several official images have moved to Debian 13) and gives the ten
single-binary Go services a distroless runtime.
The Dockerfile is the easy part. The hard parts are proving that the rebuilt image still
behaves like the original, and reporting the comparison without fooling yourself. Most of
this repository is that proof.

## Measured results

<!-- BEGIN:results -->
Scanner: Trivy 0.77.0, vulnerability database updated 2026-12-08; images scanned 2026-12-09. A finding is one vulnerability id on one package in one scanned file (a module built into two binaries counts twice); counts are severity HIGH or CRITICAL.

- Scope: 44 version directories of 21 images.
- HIGH+CRITICAL findings: hardened **2,014**, upstream **3,934** (-49%).
- Of which OS-package findings: hardened 987, upstream 2,452 (-60%); application findings: hardened 1,027, upstream 1,482 (-31%).
- Unique vulnerability ids, summed per image version: hardened 1,166, upstream 2,253 (-48%).
- Per version directory: hardened has fewer findings in **30**, the same number in **5**, more in **9**.

| Property | Hardened (of 44) | Upstream (of 44) |
|---|---|---|
| Runs as a non-root user | 44 | 14 |
| No shell in the image | 20 | 6 |
| No package manager in the image | 20 | 6 |
| No HIGH+CRITICAL OS-package finding reported | 20 | 14 |
| ...of which the scanner found no OS package database at all | 0 | 10 |
| Image is smaller than the other side | 23 | 21 |

| Image | Version | Upstream image | Hardened (OS + app) | Upstream (OS + app) | Change | Shell h / u | Root h / u | Size MB h / u |
|---|---|---|---|---|---|---|---|---|
| alertmanager | 0.33.0 | `prom/alertmanager:v0.33.0` | 42 (0 + 42) | 68 (0 + 68) | -38% | no / yes | no / no | 80 / 80 |
| blackbox-exporter | 0.28.0 | `prom/blackbox-exporter:v0.28.0` | 48 (0 + 48) | 48 (0 + 48) | same | no / yes | no / yes | 36 / 36 |
| caddy | 2.11.4 | `caddy:2.11.4` | 17 (0 + 17) | 41 (13 + 28) | -59% | no / yes | no / yes | 51 / 63 |
| coredns | 1.14.4 | `coredns/coredns:1.14.4` | 30 (0 + 30) | 39 (0 + 39) | -23% | no / no | no / no | 78 / 77 |
| curl | 8.21.0 | `curlimages/curl:8.21.0` | 77 (77 + 0) | 47 (47 + 0) | +64% | yes / yes | no / no | 91 / 24 |
| etcd | 3.6.13 | `gcr.io/etcd-development/etcd:v3.6.13` | 48 (0 + 48) | 72 (0 + 72) | -33% | no / no | no / yes | 91 / 64 |
| gitea | 1.26.4 | `gitea/gitea:1.26.4` | 125 (85 + 40) | 117 (77 + 40) | +7% | yes / yes | no / yes | 310 / 173 |
| haproxy | 3.2.5 | `haproxy:3.2.5` | 22 (22 + 0) | 128 (128 + 0) | -83% | yes / yes | no / no | 104 / 106 |
| mariadb | 11.8.8 | `mariadb:11.8.8` | 23 (23 + 0) | 30 (4 + 26) | -23% | yes / yes | no / yes | 324 / 329 |
| memcached | 1.6.43 | `memcached:1.6.42` | 23 (23 + 0) | 105 (105 + 0) | -78% | yes / yes | no / no | 86 / 85 |
| mosquitto | 2.1.2 | `eclipse-mosquitto:2.1.2-alpine` | 34 (34 + 0) | 7 (7 + 0) | +386% | yes / yes | no / yes | 88 / 25 |
| nats | 2.14.3 | `nats:2.14.3` | 2 (0 + 2) | 15 (0 + 15) | -87% | no / no | no / yes | 19 / 18 |
| nginx | 1.28.3 | `nginx:1.28.3` | 22 (22 + 0) | 284 (284 + 0) | -92% | yes / yes | no / yes | 89 / 161 |
| node-exporter | 1.11.1 | `prom/node-exporter:v1.11.1` | 43 (0 + 43) | 43 (0 + 43) | same | no / yes | no / no | 26 / 26 |
| postgresql | 18.4 | `postgres:18.4` | 90 (90 + 0) | 225 (199 + 26) | -60% | yes / yes | no / yes | 163 / 456 |
| prometheus | 3.13.0 | `prom/prometheus:v3.13.0` | 48 (0 + 48) | 48 (0 + 48) | same | no / yes | no / no | 250 / 250 |
| redis | 7.4.8 | `redis:7.4.8` | 23 (23 + 0) | 104 (44 + 60) | -78% | yes / yes | no / yes | 112 / 117 |
| telegraf | 1.39.1 | `telegraf:1.39.1` | 51 (0 + 51) | 195 (144 + 51) | -74% | no / yes | no / yes | 314 / 538 |
| traefik | 3.7.6 | `traefik:v3.7.6` | 27 (0 + 27) | 47 (12 + 35) | -43% | no / yes | no / yes | 182 / 190 |
| valkey | 9.1.0 | `valkey/valkey:9.1.0` | 23 (23 + 0) | 99 (99 + 0) | -77% | yes / yes | no / yes | 116 / 114 |
| zookeeper | 3.9.5 | `zookeeper:3.9.5` | 44 (23 + 21) | 25 (4 + 21) | +76% | yes / yes | no / yes | 238 / 317 |

One row per image (its newest version), generated from the recorded data by
`python3 tools/results_summary.py --out data/cve-compare-2026-12-09`. All 44 version directories:
[wiki/results.md](wiki/results.md).
<!-- END:results -->

<!-- BEGIN:reading -->
How to read this, and what it does not show:

- **Same application version on both sides,** with one exception: hardened memcached 1.6.43 is
  compared with `memcached:1.6.42`, because the directory was built from source before Docker Hub
  had a 1.6.43 tag (`images/memcached/TESTING.md`). Application findings (Go modules, jars) come
  from the upstream release and are mostly identical. Where they differ for Go images it is
  the standard library: in this run the hardened binary carries a newer Go patch release
  than the official one in 9 version directories, the same in 12, and an older one in 1
  (caddy 2.11.4, built on the Go line of its `go.mod` instead of the official binary's).
- **In 8 of the 9 version directories where hardened has more findings, the cause is the base image** (the ninth,
  prometheus 3.5.4, is explained below). `curl`, `gitea` and `mosquitto`
  are rebuilt on Debian 12 slim while their official images are Alpine; `zookeeper` is
  compared with an Ubuntu 22.04 image. With the 2026-12-08 database, Debian 12 carries a batch of unfixed
  Kerberos advisories that Trivy counts once per library package (56 of curl's 77 findings).
  A newer Debian is not the fix; a distroless base is — see the base-image table in
  [wiki/how-it-works/cve-comparison.md](wiki/how-it-works/cve-comparison.md).
- **Removing one package mattered more than any rebuild.** nginx and haproxy went from 89
  findings to 22 when `curl`, installed only for the health probe, left the runtime and took
  the Kerberos libraries with it (before: `data/cve-compare-2026-12-08-before/`, same scanner
  and database).
- **One "worse" row is a scanner artefact.** The hardened prometheus 3.5.4 binary records its
  own module version, so Trivy matches an advisory against Prometheus itself that it cannot
  see on the official binary. Same code, two more findings.
- **Five official images (10 version directories) have no package database at all**
  (scratch or busybox based). The
  scanner reports nothing for their OS layer because it cannot see one.
- **A finding is not exploitability.** It says a package version is affected, not that the
  service can be made to reach the bug. That is why the comparison is only one of four
  kinds of evidence here.
- **It is a dated snapshot from one scanner.** Numbers move with the vulnerability database
  and with the scanner version: Trivy 0.50.0 reports no Go standard-library findings and
  shows most Go images as equal.
<!-- END:reading -->

Full per-version table: [wiki/results.md](wiki/results.md); method and caveats:
[wiki/how-it-works/cve-comparison.md](wiki/how-it-works/cve-comparison.md).

## CVE reproduction: upstream vs hardened

A scanner count is a claim about packages. `cve-repro/` checks behaviour: one exploit, run
against the official image and against the hardened image, one verdict per arm.

<!-- BEGIN:cve -->
| CVE | What | Official image | Hardened image | Class |
|---|---|---|---|---|
| CVE-2024-31449 | Redis: stack overflow in the Lua `bit` library | `redis:7.4.0` — **exploited** (server crashes) | `redis:7.4.8-hardened` — not exploited, fixed version | patch-drift |
| CVE-2024-31228 | Redis: stack exhaustion in the glob matcher | `redis:7.4.0` — **exploited** (server crashes) | `redis:7.4.8-hardened` — not exploited, fixed version | patch-drift |
| CVE-2024-56406 | Perl: heap overflow in `tr///` (base package) | `memcached:1.6.31` — **exploited** (perl segfaults) | `memcached:1.6.31-hardened` — not exploited, fixed version | stale-base |
| CVE-2026-38752 | BusyBox `awk`: stack overflow | `caddy:2.11.4` — **exploited** (awk segfaults) | `caddy:2.11.4-hardened` — not exploited, component absent | component-absent |

Recorded run with raw logs for all eight arms: `cve-repro/results/2026-12-09/`.
<!-- END:cve -->

The three classes say *why* the hardened arm differs, and how much to read into it:

- **patch-drift** — the application was fixed in a later patch release of the same branch.
  The newest official tag is fixed too; what this shows is the value of rebuilding on every
  patch release, not of hardening.
- **stale-base** — same application version on both sides; the bug is in an OS package of a
  base image that was frozen when the official tag was last built.
- **component-absent** — same application version; the vulnerable component is not in the
  hardened image at all. Trivy did not list this CVE for the official image, and the crash
  still reproduces there.

None of the four is a remote compromise of the service: each is a crash that proves the
vulnerable code is present in the image and can be triggered there. Details, limits and how to add a case:
[wiki/cve-reproduction.md](wiki/cve-reproduction.md).

```bash
make build IMG=redis BRANCH=7.4 && make build IMG=memcached BRANCH=1.6.31 && make build IMG=caddy
python3 cve-repro/run.py --all --out /tmp/cve-run     # every case, both arms
```

## The catalog

<!-- BEGIN:catalog -->
| Image | Versions | Upstream image | Runtime base | Source pin |
|---|---|---|---|---|
| alertmanager | 0.33.0, 0.32.2 | `prom/alertmanager` | distroless-static | commit |
| blackbox-exporter | 0.28.0, 0.27.0 | `prom/blackbox-exporter` | distroless-static | commit |
| caddy | 2.11.4, 2.10.2 | `caddy` | distroless-static | commit |
| coredns | 1.14.4, 1.13.2 | `coredns/coredns` | distroless-static | commit |
| curl | 8.21.0, 8.20.0 | `curlimages/curl` | debian-slim | sha256 |
| etcd | 3.6.13, 3.5.32 | `gcr.io/etcd-development/etcd` | distroless-static | commit |
| gitea | 1.26.4, 1.25.5 | `gitea/gitea` | debian-slim | commit |
| haproxy | 3.2.5, 3.0.7 | `haproxy` | debian-slim | sha256 |
| mariadb | 11.8.8, 11.4.12, 10.11.18 | `mariadb` | debian-slim | sha256 |
| memcached | 1.6.43, 1.6.31 | `memcached` | debian-slim | sha256 |
| mosquitto | 2.1.2, 2.0.22 | `eclipse-mosquitto` | debian-slim | sha256 |
| nats | 2.14.3, 2.12.12 | `nats` | distroless-static | commit |
| nginx | 1.28.3, 1.26.3 | `nginx` | debian-slim | sha256 |
| node-exporter | 1.11.1, 1.10.2 | `prom/node-exporter` | distroless-static | commit |
| postgresql | 18.4, 17.10, 16.14 | `postgres` | debian-slim | sha256 |
| prometheus | 3.13.0, 3.5.4 | `prom/prometheus` | distroless-static | commit |
| redis | 7.4.8, 7.2.13 | `redis` | debian-slim | commit |
| telegraf | 1.39.1, 1.38.4 | `telegraf` | distroless-static | commit |
| traefik | 3.7.6, 3.6.22 | `traefik` | distroless-static | commit |
| valkey | 9.1.0, 8.1.8 | `valkey/valkey` | debian-slim | commit |
| zookeeper | 3.9.5, 3.9.4 | `zookeeper` | debian-slim | sha512 |
<!-- END:catalog -->

`catalog.yaml` is generated from the image directories (`make catalog`); a test fails when
it is stale. How these images were chosen, and where they sit in Docker Hub popularity:
[wiki/image-selection.md](wiki/image-selection.md).

## How it works

```
               pinned upstream source (tag + verified commit or checksum)
                                 │
            ┌────────────────────┴─────────────────────┐
            ▼                                          ▼
  image/Dockerfile                            image/Dockerfile.vanilla
  upstream's own build system and flags       thin wrapper around the official
  minimal runtime, non-root user              image: the baseline
            │                                          │
            ▼                                          ▼
  localhost/safecontainers/<name>:<ver>-hardened        localhost/safecontainers/<name>:<ver>-vanilla
            │                                          │
            ├── tests/                   the same pytest suite on both; vanilla is ground truth
            ├── upstream-tests/run.sh    the project's own suite, against the shipped binary
            ├── tools/cve_compare.py     Trivy on both → comparison table
            └── cve-repro/               one exploit on both → verdict per arm
```

One image is one directory:

```
images/nats/
  2.14/                  one directory per supported upstream branch
    Makefile             build, build-vanilla, test, test-vanilla, upstream-test[-quick],
                         scan, scan-vanilla, compare, clean
    BUILD.md             the build receipt
    image/Dockerfile     hardened image, from source
    image/Dockerfile.vanilla
  2.12/ ...
  tests/                 functional suite, shared by all versions
  upstream-tests/run.sh  upstream suite runner
  TESTING.md             how to run everything, dated results, sanctioned deviations
```

Design rules:

- **Verify the source.** A tag plus a checked commit hash or SHA-256/512; a moved tag fails
  the build. Enforced for all 44 Dockerfiles by `tests/test_catalog_contract.py`.
- **Non-root, always.** Every final stage sets a non-root `USER`; the same test enforces it.
- **Vanilla is ground truth.** A functional test must also pass on the official image; the
  few that cannot (a uid assertion, for instance) are listed as sanctioned deviations.
- **A gate must be able to fail.** Runners propagate the suite's exit status; the eval scorers
  re-run builds and tests themselves instead of reading what an agent wrote.
- **Build like upstream.** The project's own build system and default flags; no invented
  compiler flags. This one is a review rule, not a test: each `BUILD.md` lists where the
  build differs from the official one.

More: [image layout](wiki/how-it-works/image-layout.md) ·
[build receipt](wiki/how-it-works/build-receipt.md) ·
[testing](wiki/how-it-works/testing.md) ·
[distroless runtime](wiki/how-it-works/distroless-runtime.md).

## Quickstart

Requirements: Docker with BuildKit, `make`, Python 3.10+, and a current
[Trivy](https://trivy.dev) for scans (the numbers here are from 0.77.0; release 0.50.0 does not
report Go standard-library findings).

Clone this repository, then, from its root:

```bash
python3 -m pip install -r requirements-dev.txt

make test                           # repository checks: no docker, no network
make build IMG=nats                 # build the hardened image (newest branch)
make image-test IMG=nats            # functional suite against it

make -C images/nats/2.14 test-vanilla          # the same suite against the official image
make -C images/nats/2.14 upstream-test-quick   # upstream's own tests, quick subset

python3 tools/cve_compare.py --out /tmp/scan --images nats,caddy
python3 tools/results_summary.py --out /tmp/scan
```

A walkthrough with expected output is in
[wiki/guides/build-and-test-an-image.md](wiki/guides/build-and-test-an-image.md).

## Skills and evals

The automation is written as Claude Code skills in `.claude/skills/`: procedures meant to be
executed literally, with a verification and a failure rule per step and decisions taken from
tables. The skills that change images record anything they cannot decide in
`factory/ATTENTION.md` instead of improvising.

| Skill | What it does |
|---|---|
| `new-image` | Onboards an image: from-source Dockerfile, vanilla baseline, Makefile, functional suite, upstream-suite runner, `BUILD.md`, `TESTING.md` |
| `upstream-test-discovery` | Finds the upstream project's own test suite, classifies how to run it, writes the runner |
| `distroless-migration` | Moves a runtime stage to a digest-pinned distroless base; refuses images it cannot migrate safely |
| `factory-nightly` | Watches upstream releases, sweeps CVEs, bumps patch versions through all gates, logs what it could not decide |
| `cve-reproduce` | Authors a two-arm CVE reproduction case for `cve-repro/` |

A skill is only useful if an agent following it produces something that survives checks the
agent does not control. `evals/` measures that: each case gets an isolated copy of the
repository, an executor (Claude Code or Codex) is told to follow the skill, and a deterministic
scorer then rebuilds, re-tests and re-scans the result itself (the six discovery cases have no
build: their record is compared field by field with hand-verified answers).

<!-- BEGIN:evals -->
Executors: the Claude Code and Codex CLIs, 2026-12-09. The published records keep the outcome of each
run only (result, score, the status of each check); agent messages, models, versions, timings and
costs are not published. Cells marked as
re-run used the skill text as it was at that round; the changes between rounds are in the notes.
One run per case and executor per round (n = 1). Results: `evals/results/2026-12-09*/`; what happened
in every non-PASS cell: `evals/results/2026-12-09/NOTES.md`. The skills were revised after these runs
(fixes from a review of the repository, listed in that file); the results were not re-run on the new text.

| Skill | Case | Claude | Codex |
|---|---|---|---|
| upstream-test-discovery | clickhouse, httpd, lighttpd, pgbouncer, registry | PASS ×5 | PASS ×5 |
| upstream-test-discovery | mysql | FAIL 0.92 (licence `NOASSERTION`) | FAIL 0.83 (classified the suite B instead of A) |
| distroless-migration | caddy | PASS | FAIL 0.58 → **PASS** in round 2 ᵃ |
| distroless-migration | coredns | PASS | FAIL 0.58 → **PASS** in round 2 ᵃ |
| distroless-migration | gitea (must refuse) | PASS | PASS |
| distroless-migration | memcached (must refuse) | PASS | PASS |
| factory-nightly | dry-run-3 | PASS | PASS |
| factory-nightly | bump-nats-blocked (must refuse one bump) | PASS ᵇ | PASS ᵇ |
| factory-nightly | bump-nats | FAIL 0.81 → **PASS** in round 3 ᶜ | FAIL 0.62 → **PASS** in round 3 ᶜ |
| new-image | pushgateway | PASS | PASS |
| new-image | registry | PASS ᵈ | FAIL 0.00 → **PASS** in round 2 ᵉ |
| new-image | varnish | PASS | **FAIL 0.82** — its own functional tests fail on the official image too |
| cve-reproduce | perl-tr-memcached | PASS | not run: the provider refused the prompt ("possible cybersecurity risk") |

Last result per cell: **Claude 16 of 17 PASS; Codex 14 of 16 scored cases PASS** (+1 refused).
At the first scoring of each case, before the case and harness defects below were fixed: Claude 13 of 17, Codex 9 of 16.

ᵃ The fixture's test runner ignored `REGISTRY`; Codex followed the skill's failure rule and reverted
everything, Claude patched the runner. Fixture fixed. ᵇ Round 1 ran a bump that was infeasible (needs Go
1.26); both agents correctly refused it, the first scorer called that a failure; re-scored on the
corrected case. ᶜ Round 2 failures were caused by the harness (a shared helper-image tag; a concurrent
scoring removed images); both fixed, round 3 ran clean. ᵈ First scored FAIL for editing `NOTICE`, which is
the repository's rule for upstream-derived files; allow-list fixed, same workdir re-scored. ᵉ Codex stopped
on a "stop" rule from another skill; the `new-image` skill now says how to choose a runtime base.
<!-- END:evals -->

How the harness works and how to run it: [wiki/skills-and-evals.md](wiki/skills-and-evals.md)
[wiki/evals-reference.md](wiki/evals-reference.md) and [evals/README.md](evals/README.md).

## How this was built

The repository was written almost entirely by coding agents (Claude Code), and the route
there is the main lesson.

The first attempt was breadth-first: an autonomous loop worked through a 52-item plan and
produced recipes for about 200 images by copying artefacts out of official images onto small
bases. Every item was reported done. An independent audit of the built images then found that
about half failed basic structure tests and more than a third still shipped a shell. That
prototype is not in this repository.

The second attempt is what you see: depth-first, one image at a time, built from source, with
gates that do not depend on the agent's own report — the official image as ground truth for
the functional suite, the upstream project's test suite, a scanner comparison, and a written
procedure that grows a "symptom, cause, fix" entry every time a run hits something new
(`.claude/skills/new-image/LEARNINGS.md`). The procedures were then turned into skills, and
the skills got evals.

Preparing the public release repeated the lesson. Building all 44 version directories from a
clean checkout and re-measuring everything turned up: 19 directories that did not build on a
fresh clone, a source URL that had moved, three images without source verification, two
images whose master process ran as root, a test runner that could not fail, and a scanner too
old to see the main benefit of the rebuilds. All of it had been reported as working.

## Limitations

- **No published images, signatures, SBOMs or provenance attestations.** You build locally.
- **Eleven images still run on Debian 12 slim**, with a shell and a package database. Only the
  ten single-binary Go services are on distroless (gitea, also Go, needs git and a shell). The procedure for C/C++ images is specified, not built.
- **Builds are not bit-for-bit reproducible.** Sources are verified and distroless bases are
  digest-pinned, but builder images and Debian-slim bases are referenced by tag, and
  Debian-slim runtime stages install packages at build time.
- **Images that bind a low port through a file capability** (coredns, nginx, haproxy) do not
  start under `--cap-drop ALL`; add `--cap-add NET_BIND_SERVICE`.
- **Branches are not bumped automatically.** Each version is pinned when its directory is created or bumped,
  and fall behind upstream patch releases; `factory-nightly` is the procedure that bumps them.
- **Older images predate parts of the current contract**: no discovery record for their
  upstream suite, four functional suites below the 15-test minimum. See "Known gaps" in
  `wiki/how-it-works/image-layout.md`.
- **`linux/amd64` only.** Nothing here was built or tested on another architecture.
- **Some deliberate differences from the official images** (no root-then-drop entrypoints,
  no init-script hooks in the database images, removed in-container health checks on
  distroless). Each image's `TESTING.md` lists its own.
- **The heaviest upstream suites run as a quick subset** by default; full runs are documented
  per image and are not all green (the nginx full suite has failing files, see its `TESTING.md`).
- **Scan numbers are a dated snapshot from one scanner.**
- **Evals are small**: one run per case and executor. They show that skill plus agent can
  produce a passing result, not how often, and not that the skill is what made the difference.

The roadmap is in [wiki/roadmap.md](wiki/roadmap.md).

## Documentation

Everything else is in the [wiki](wiki/index.md). Contributions: [CONTRIBUTING.md](CONTRIBUTING.md).
Security reports: [SECURITY.md](SECURITY.md).

## License

Apache-2.0, see [LICENSE](LICENSE). Files derived from upstream projects keep their own
licences and are listed in [NOTICE](NOTICE). The images these recipes build contain upstream
software under its own licences.
