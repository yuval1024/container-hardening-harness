# Alertmanager Testing Guide

Tests are shared across versions; each version dir's Makefile targets them.

## Directory Layout

```
images/alertmanager/
  0.33/            # newer line (VERSION=0.33.0)
    Makefile
    BUILD.md       # exact reproducible build recipe (peeled-tag commit pin)
    image/         # Dockerfile (src + ui + builder + test + runtime stages),
                   # Dockerfile.vanilla, passwd, group, patches/
                   # (passwd/group = uid-10001 overlay for the distroless runtime)
  0.32/            # previous stable line (VERSION=0.32.2)
  tests/           # shared pytest functional tests (19 tests, dependency-free:
                   # urllib/http.client + docker SDK)
  upstream-tests/  # Class B runner: go test in the hardened Dockerfile's test stage
```

No `benchmarks/`: alertmanager is a notification router with no ecosystem-standard
load tool (unlike redis/nginx/postgres); skipped per the postgresql/mariadb
precedent for "if applicable".

## Quick Reference

From the repository root:

```bash
make -C images/alertmanager/0.33 build test           # build + functional (hardened)
make -C images/alertmanager/0.33 test-vanilla         # same suite vs official busybox image
make -C images/alertmanager/0.33 upstream-test-quick  # go test ./config/... ./dispatch/... ./silence/...
make -C images/alertmanager/0.33 upstream-test        # FULL go test ./... incl. acceptance suites (long)
make -C images/alertmanager/0.33 compare              # trivy hardened vs vanilla
```

## Upstream testing (Class B mechanics, A-embedded coverage in full mode)

The official image (prom/alertmanager) does not compile — it copies
promu-crossbuilt release binaries onto quay.io/prometheus/busybox. Our
evidence chain, implemented as in nats/caddy:

1. **Same-stage suite:** the hardened `image/Dockerfile` has a `test` stage
   `FROM builder` — identical source checkout (peeled-tag commit verified),
   identical GO_VERSION (1.26, from `.promu.yml` at the tag), identical
   `CGO_ENABLED=0` and `netgo` build tag — driven by `upstream-tests/run.sh`
   via `docker build --target test --no-cache-filter test`.
2. **Shipped-binary spawning (Class A, embedded):** the
   acceptance suites (`test/with_api_v2/acceptance`, `test/cli/acceptance`)
   exec `../../../alertmanager` and `../../../amtool` from the repo root; the
   test stage links those paths to the same `/out` binaries the runtime stage
   ships. Full mode (`go test ./...`) therefore drives the exact shipped bits
   end-to-end (spawns servers, calls api/v2, runs amtool against them).
3. **Binary identity:** run.sh asserts the shipped image's `--version` output
   (both binaries) matches the tag; the Dockerfile additionally asserts
   version and revision (peeled commit) at build time.
4. **Shipped-artifact coverage:** the functional pytest layer (19 tests)
   exercises the actual shipped image (API, silences, reload, cluster,
   signals, persistence, UI assets).

Quick mode = `go test ./config/... ./dispatch/... ./silence/...` (config
parsing/marshalling incl. receivers, dispatch routing/grouping, silence
store). Verified offline-deterministic: the builder stage runs
`go mod download` so the test stage performs zero network fetches (0
`go: downloading` lines), and two consecutive runs per version passed with
identical package results (~10 s of test time; measured 2026-07-04).
Full mode = `go test ./...` including the acceptance suites (bind localhost
ports, timing-sensitive cluster/HA tests) — on-demand, not a
per-commit gate.

## Known deltas vs the official image (sanctioned vanilla-parity exceptions)

1. **User model:** official runs as `nobody` (65534); ours as uid 10001
   (`alertmanager`, via our own `image/passwd`+`image/group` COPY'd over the
   distroless base's uid-65532 `nonroot`). Tests assert PER-VARIANT expectations
   instead of skipping (`test_runs_as_expected_user`,
   `test_data_dir_ownership_and_writability`). On the hardened (distroless) image
   there is no `id`/`stat`/shell to exec, so those two tests use the distroless
   distroless-migration test-contract on the hardened branch:
   `test_runs_as_expected_user` asserts `Config.User == "10001:10001"` and that
   `docker top` shows no root process; `test_data_dir_ownership_and_writability`
   reads `/alertmanager`'s uid from the docker archive-API tar header (== 10001)
   and defers writability to `test_silence_persists_across_restart`. The vanilla
   branch keeps `exec_run(["id","-u"])`/`stat` (busybox ships them).
   `/alertmanager` is owned by the runtime uid on the hardened image (writable by
   its owner, so no g+w); the official/vanilla dir stays `nobody` + g+w.
2. **HEALTHCHECK:** the official image defines none, and after the distroless
   migration **neither does the hardened image** — the former bash `/dev/tcp`
   probe of `/-/healthy` was removed (distroless has no shell to run it;
   healthcheck-policy: bash `/dev/tcp` → remove). Readiness/liveness is proven by
   the functional suite probing the mapped :9093 externally (`/-/healthy`,
   `/-/ready`, `wait_for_http`). `Dockerfile.vanilla` still ships a busybox
   `wget` probe against the official busybox image.
3. **Version stamp:** `--version` shows identical version/revision/branch
   (branch `HEAD` — release CI also builds from a detached tag checkout) and
   identical `go1.26.4`; only build user/date differ
   (`safecontainers@docker` vs `root@<ci-host>`). Tests assert the version
   via `/api/v2/status` only.
4. **Base/runtime:** **distroless static-debian13** (digest-pinned
   `sha256:dfadf31…a42d79c`; distroless-migrated from debian:bookworm-slim on
   2026-07-04) vs busybox-uclibc. The base already ships
   ca-certificates + tzdata, so there is no apt layer and no RUN in the final
   stage. Same ENTRYPOINT/CMD shape, same paths (`/bin/alertmanager`,
   `/bin/amtool`, `/etc/alertmanager/alertmanager.yml` from `examples/ha/`,
   `VOLUME`+`WORKDIR /alertmanager`), same EXPOSE 9093. The distroless base has
   none of the bookworm-slim base findings (see the dated migration results
   below; current numbers: [wiki/results.md](../../wiki/results.md)).

## Results — 2026-07-04 (initial onboarding)

- Functional: 19/19 PASS on all four variants (0.33.0/0.32.2 ×
  hardened/vanilla). No skips — user-model tests assert per-variant.
- Upstream quick (Class B): PASS ×2 runs per version
  (`ok config`, `ok config/common`, `ok config/receiver`, `ok dispatch`,
  `ok silence`), 0 network downloads in the test stage; shipped-binary
  version identity asserted for alertmanager and amtool.
- HEALTHCHECK: both variants reach `healthy` (bash probe / busybox wget).
- Trivy 0.50.0 HIGH/CRITICAL (2026-07-04 DB):

  | Image | OS packages | gobinary (alertmanager + amtool) | Total |
  |---|---|---|---|
  | 0.33.0-hardened | 11 (debian 12.14 will_not_fix set: gzip, libacl1, libtinfo6, ncurses, perl-base, zlib1g…) | 9 + 9 | 29 |
  | 0.33.0-vanilla  | 0 (busybox — no OS package DB for trivy to scan) | 9 + 9 | 18 |
  | 0.32.2-hardened | 11 (same set) | 15 + 15 | 41 |
  | 0.32.2-vanilla  | 0 | 15 + 15 | 30 |

  Reading: gobinary counts are identical hardened vs vanilla at both tags —
  the findings are dependency CVEs pinned by each tag's go.sum
  (golang.org/x/* etc.), and the official 0.33.0/0.32.2 binaries were also
  built with go1.26.4, so rebuilding buys no stdlib delta here (0.32.2 shows
  what upstream patching buys: 15 → 9 dep findings between the tags). The
  hardened total is higher purely because bookworm-slim carries 11
  will_not_fix base-package findings while trivy cannot scan busybox at all —
  the known Go-image base inversion (a distroless/static runtime is the
  follow-up, not done in this run).
- Sizes: 0.33.0-hardened 162MB vs official 80.1MB; 0.32.2 154MB vs 72.1MB
  (debian base + tzdata/ca-certificates vs busybox).

## Results — 2026-07-04 (distroless-static runtime migration)

Runtime base swapped `debian:bookworm-slim` → digest-pinned
`gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31…a42d79c` (per the
`distroless-migration` skill). uid 10001 via COPY'd `image/passwd`+`image/group`;
`/alertmanager` (silence + nflog store) is a builder skeleton COPY'd
`--chown=10001:10001` — the anon volume inherits the uid, so silence persistence
survives restart; HEALTHCHECK dropped (no shell); the `id -u` / `stat` / `sh`
execs re-expressed on the hardened branch per the distroless test adaptation. The
`amtool check-config` exec is kept (amtool is a shipped binary, resolved via the
base PATH which includes `/bin`). Vanilla untouched.

- Filesystem (G4 tar-export triple): `/tmp`, `/etc/ssl/certs/ca-certificates.crt`,
  and `/usr/share/zoneinfo/` all present on both hardened images; `/etc/passwd`
  = `alertmanager:x:10001:…:/alertmanager:/sbin/nologin`; `/alertmanager` owned
  `10001:10001`; no `sh`/`bash`/`id`/`stat`/`apt` binaries; `Config.User=10001:10001`,
  `Entrypoint=["/bin/alertmanager"]`, `Cmd=["--config.file=…","--storage.path=/alertmanager"]`,
  `Healthcheck=null` on both.
- Functional: hardened **19/19 PASS** and vanilla **19/19 PASS** on both versions
  (0.33.0, 0.32.2) — no skips (per-variant asserts preserved), including
  `test_silence_persists_across_restart` (proves the uid-10001 data-volume
  skeleton), the cluster/HA suite, config reload, and `amtool check-config`.
- Upstream quick (Class B, unchanged runner — the `test` stage is `FROM builder`,
  untouched by the runtime migration): PASS both versions (`ok config`,
  `ok config/common`, `ok config/receiver`, `ok dispatch`, `ok silence`),
  shipped-binary version identity re-asserted for alertmanager and amtool on the
  distroless images.
- Trivy 0.50.0 HIGH/CRITICAL (2026-07-04 DB), before → after the migration. gobinary
  VulnerabilityID sets were baselined on the pre-migration images and diffed:

  | Image | OS pkgs | alertmanager gobinary | amtool gobinary | Total |
  |---|---|---|---|---|
  | 0.33.0-hardened | 11 → **0** | 9 → 9 (identical) | 9 → 9 (identical) | 29 → **18** |
  | 0.32.2-hardened | 11 → **0** | 15 → 15 (identical) | 15 → 15 (identical) | 41 → **30** |

  The 11 bookworm-slim base OS findings are eliminated on both lines (hardened OS
  now **0**). The gobinary sets are BYTE-invariant across the runtime-base swap
  (the builder/test stages are unchanged, so the shipped binaries are the same
  bits) — the 9/15 remaining are go.sum-pinned dependency CVEs, identical to the
  official binary and out of scope for a base swap.
- Image size: 0.33.0 **162 MB → 80.2 MB**; 0.32.2 **154 MB → 72.2 MB** — now
  matching the official busybox vanilla (80.1 / 72.1 MB) while going 11 → 0 OS
  findings. The distroless/static runtime that the initial onboarding left as a
  follow-up is now done for alertmanager.

## Support reality

Upstream (prometheus/alertmanager) cuts releases from the newest minor;
0.32.2 (2026-06) is the last 0.32.x at onboarding time and may stop
receiving patches now that 0.33 is out. Both tags are published on Docker
Hub (`prom/alertmanager:v0.33.0`, `v0.32.2`) — no VANILLA_VERSION lag var
needed.
