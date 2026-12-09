# Telegraf Image Testing

How to run and interpret every test layer for the SafeContainers telegraf images
(the 1.39.x and 1.38.x lines).

## Directory layout

```
images/telegraf/
  1.39/                     # telegraf 1.39.1
    Makefile                # build/test/scan targets
    BUILD.md                # exact reproducible build receipt
    image/
      Dockerfile            # source build (builder + test + runtime stages)
      Dockerfile.vanilla    # thin wrapper around official telegraf:1.39.1
      entrypoint.sh         # official image's entrypoint, verbatim
      patches/              # empty (future use)
  1.38/                     # telegraf 1.38.4 (previous stable) — same layout
  tests/
    conftest.py             # fixtures (random host ports, prometheus scrape helpers)
    test_telegraf_deep.py   # 16 functional tests, shared hardened+vanilla
  upstream-tests/
    run.sh                  # Class-B runner: go test in the Dockerfile `test` stage
    results/                # timestamped logs
  TESTING.md                # this file
```

Class-B layout note: there is no `upstream-tests/Dockerfile.test` or
`entrypoint.sh` — telegraf's upstream suite is in-process `go test` (no
external-binary harness), so `run.sh` drives `docker build --target test` on the
hardened Dockerfile itself (same checkout, toolchain, CGO setting as the shipped
binary by construction).

## Quick reference

```bash
cd images/telegraf/1.39     # or 1.38

make build                  # hardened image (source build, pinned tag+commit)
make build-vanilla          # official image wrapper (CVE baseline)
make test                   # 16 pytest functional tests vs hardened
make test-vanilla           # same 16 tests vs vanilla (must both pass)
make upstream-test-quick    # go test ./config/... ./internal/... ./plugins/parsers/json/...
make upstream-test          # go test -short ./... (LONG — on-demand, see below)
make compare                # trivy HIGH/CRIT + size, hardened vs vanilla
```

Pytest flags used by the Makefile: `-o "addopts="` (host conftest
noise suppression). Direct invocation:

```bash
cd images/telegraf/tests
python3 -m pytest test_telegraf_deep.py -v -o "addopts=" \
    --image localhost/safecontainers/telegraf:1.39.1-hardened
```

## Test layers

### 1. Upstream tests (Class B — in-process go test)

Telegraf's official suite is per-package unit tests; upstream's own `make test`
is `go test -short -race ./...`. There is no mode that drives an external
binary, so the suite runs in the hardened Dockerfile's `test` stage: same
verified checkout, same release toolchain (GOTOOLCHAIN from
`scripts/installgo_linux.sh` at the tag), same `CGO_ENABLED=0` as the shipped
binary. We mirror `-short`; we do not mirror `-race` (it requires cgo — the
shipped binary is a CGO_ENABLED=0 build, and the race-enabled build would not be
the shipped configuration). `run.sh` afterwards asserts the shipped binary's
`--version` matches the tag.

- **Quick gate** (`--quick`):
  `./config/... ./internal/... ./plugins/parsers/json/...` — config
  loading/parsing (imports the full plugin registry, so it compiles the exact
  wiring the shipped binary uses), internal helpers, json parser.
  Verified offline-deterministic on both versions: rerun inside the built test
  image with `--network none` + `GOPROXY=off` passes with zero
  `go: downloading` lines (the builder's `go mod download` completes the module
  cache up front). Note the `docker build --network=none` trick does not work
  for this (network mode is part of BuildKit's cache key — coredns learning).
- **Full mode** (`make upstream-test`): `-short ./...` — telegraf's full plugin
  matrix is ~500+ packages; many plugin tests spin up testcontainers or probe
  local services. This is an on-demand gate, not part of the
  per-onboarding contract. Documented result: not run routinely; use the quick
  gate and the functional suite for routine checks.

### 2. Pytest functional tests (16, shared hardened+vanilla)

`tests/test_telegraf_deep.py` — all 16 run on both variants (vanilla is ground
truth; per-variant expectations are asserted per image, zero skips):

- version identity: `--version` flag (entrypoint dash-prepend path) and
  `telegraf version` subcommand both report the tag version and the release
  stamp shape `(git: HEAD@<short8>)`
- default-config parity: bare `docker run` exits nonzero with "no outputs
  found" (the shipped sample config has no active outputs — official behavior)
- shipped files: `/etc/telegraf/telegraf.conf`, `.sample`, `telegraf.d/`
- `telegraf config` prints a sample config
- metrics pipeline: inputs.cpu+mem → outputs.prometheus_client, scraped on a
  random host port mapped to :9273 (`/metrics`; no shared volumes needed)
- agent keeps gathering (cpu samples change between scrapes)
- processors.rename applies end-to-end (measurement renamed in /metrics)
- `--config` + `--config-directory` merge (telegraf.d drop-in adds inputs.mem)
- inputs.http polls JSON from an nginx (nginx:1.27.5-alpine, pinned) on a
  private docker network — no host ports on the target
- `--test` mode gathers once, prints line-protocol samples, exits 0
- unparseable config exits nonzero
- SIGTERM: "flushing any cached metrics before shutdown", exit code 0
- SIGHUP hot reload: in-place config rewrite + SIGHUP → "Reloading Telegraf
  config", new input becomes active, process keeps running (verified supported)
- PID 1 is `telegraf`, non-root — asserted per-variant (no skip): vanilla reads
  uid 999 from `/proc/1/status` (setpriv drop; debian base has cat/grep); the
  hardened distroless image (no shell to exec) asserts `Config.User ==
  "10001:10001"` + `docker top` UID-column ≠ root + the telegraf process in the
  host process table (distroless test adaptation)
- HEALTHCHECK per-variant: vanilla keeps the process-alive bash probe (reaches
  `healthy`); the hardened distroless image defines none (shell probe removed —
  healthcheck policy; liveness covered by every metrics test)

Conventions: random host ports everywhere; containers named
`sc-telegraf-test-*`; temp configs are 0644 (container user must read them);
`command=` is a flag list or explicit `["telegraf", ...]` — never repeats the
entrypoint.

### 3. Benchmarks

Skipped — no ecosystem-standard load tool for a metrics agent (postgresql/
mariadb/alertmanager precedent). If ever needed: measure gather-cycle overhead
via telegraf's own `internal` plugin.

## Upstream chain of custody

- Tag commit asserted in-Dockerfile against the pinned commit
  (1.39.1 = `9a8b2022…`, 1.38.4 = `c79b06d5…`).
- Release toolchain asserted in-Dockerfile: `scripts/installgo_linux.sh` at the
  tag must match the pinned GO_TOOLCHAIN (1.26.4 / 1.26.2).
- Build recipe is the repo's own `make telegraf` with the packaging targets'
  `LDFLAGS="-w -s"` (see per-version BUILD.md; version stamp byte-identical to
  official, binary size Δ ≤ 0.01%).

## Known deltas (sanctioned exceptions)

1. **Runtime package set**: official installs the .deb onto debian bookworm
   with 154 packages (curl, wget, gnupg, snmp, iputils-ping, lm-sensors,
   procps, …). Hardened ships ca-certificates + tzdata only. Consequence:
   plugins that exec external tools (inputs.ping's native fallback, snmp MIB
   translation via net-snmp, sensors) need those tools added by the consumer.
   This is the deliberate CVE-surface trade.
2. **User model**: hardened runs PID 1 as uid 10001 (`telegraf`) directly (uid
   from our own `image/passwd`+`image/group` COPY'd over the distroless base's
   uid-65532 `nonroot`); official is root at image level and drops to uid 999 via
   setpriv in its entrypoint. Functional tests assert per-variant uids — the
   hardened side (distroless, no `id`/shell to exec) uses `Config.User` +
   `docker top` (distroless test adaptation). Consequence: `--user 0` +
   host-metric edge cases behave like any non-root telegraf; plugins needing
   CAP_NET_RAW (ping) won't get the official's setcap path.
3. **HEALTHCHECK**: official defines none. The hardened (distroless) image
   defines **none either** — the previous probe was a bash `[ "$(cat
   /proc/1/comm)" = "telegraf" ]` command and distroless has no shell to run it
   (healthcheck policy: a shell probe is removed). Liveness is covered
   functionally (every metrics test requires a running agent). `Dockerfile.vanilla`
   still ships the process-alive bash probe against the official debian image
   (reaches `healthy`).
4. **Base freshness (CVE compare)**: the hardened images run on
   `gcr.io/distroless/static-debian13:nonroot`, which has none of the
   bookworm-slim will_not_fix base packages. The dated before/after numbers are
   in the results sections below; current numbers: [wiki/results.md](../../wiki/results.md).
5. **ENTRYPOINT (distroless sanctioned delta)**: the official Docker Hub image
   and our former bookworm-slim image used `/entrypoint.sh` (a bash wrapper) as
   ENTRYPOINT. Distroless has **no shell**, so that file cannot exist; the
   hardened image uses the telegraf binary directly:
   `ENTRYPOINT ["/usr/bin/telegraf"]` (exec form), **no CMD**. The wrapper only
   ever prepended `telegraf` to a leading flag and (root branch, dead code under
   `USER 10001`) setcap'd + setpriv-dropped, so running the binary directly
   preserves every reachable behaviour: bare run = agent on the default config
   (exits "no outputs found"), `--flag` / `--config …` overrides = `telegraf
   <flag>`, and subcommands = `telegraf <cmd>`. CMD is **dropped** (not kept as
   `["telegraf"]` like traefik): telegraf does not absorb a redundant leading
   `telegraf` positional (`telegraf telegraf` → "unknown command telegraf",
   verified). The only invocation that differs from vanilla is an explicit
   subcommand: vanilla's wrapper auto-prepends `telegraf` only for FLAG args, so
   it needs the token (`["telegraf","version"]`), while the hardened
   direct-ENTRYPOINT must omit it (`["version"]`) — `test_version_subcommand` and
   `test_config_subcommand_prints_sample` branch on `is_vanilla`. The upstream
   `run.sh` `<img> --version` version-identity check → `telegraf --version` on
   hardened, unchanged. Gated by the whole functional suite on both variants.

## Results (2026-07-04, initial onboarding — bookworm-slim)

| Gate | 1.39.1 | 1.38.4 |
|------|--------|--------|
| `make build` | PASS (commit+toolchain+version asserts in-log) | PASS |
| `make build-vanilla` | PASS | PASS |
| functional hardened | 16/16 | 16/16 |
| functional vanilla | 16/16 | 16/16 |
| upstream quick gate | PASS (9 pkgs ok, 0 FAIL) | PASS |
| upstream quick offline rerun (`--network none`, GOPROXY=off) | PASS, 0 downloads | PASS, 0 downloads |
| healthcheck reaches healthy | yes | yes |
| upstream full (`-short ./...`) | on-demand (huge plugin matrix) | on-demand |

Trivy 0.50.0 HIGH/CRITICAL (2026-07-04):

| Image | os-pkgs | gobinary | total visible |
|-------|---------|----------|---------------|
| 1.39.1-hardened | 11 | 1 | **12** |
| 1.39.1-vanilla | 36 | 0 (hidden) | **36** |
| 1.38.4-hardened | 11 | 20 | **31** |
| 1.38.4-vanilla | 36 | 0 (hidden) | **36** |

Reading the table:

- **gobinary "0 (hidden)" on vanilla is a scanner artifact**: trivy skips
  language analyzers for files owned by dpkg, and the official .deb registers
  `/usr/bin/telegraf`. Scanning the binary extracted OUT of the official image
  shows exactly our counts (1 / 20) — same go.sum, same deps. Honest
  apples-to-apples: 1.39.1 hardened 12 vs official 37 (−68%); 1.38.4 hardened
  31 vs official 56 (−45%).
- The gobinary findings are go.sum-pinned dependency CVEs at each tag
  (1.38.4: x/crypto ×9, x/net ×4, docker/docker ×3, rclone ×3, go-billy;
  1.39.1 fixed all but rclone CVE-2026-49980 via dep upgrades) — unfixable
  without a new upstream release; identical hardened vs official.
- os-pkgs 11 on hardened = the known bookworm base set (delta #4).

Sizes: hardened 395 MB / 392 MB vs vanilla 538 MB / 535 MB (−27%).
Binary size parity: 310,091,938 vs official 310,124,706 (1.39.1);
307,003,554 vs 306,983,074 (1.38.4).

## Results — 2026-07-04 (distroless-static runtime migration)

Runtime migrated bookworm-slim → `gcr.io/distroless/static-debian13:nonroot`
(digest `sha256:dfadf314…a42d79c`). uid 10001 via COPY'd passwd/group;
`/etc/telegraf` + `telegraf.d` skeleton COPY'd `--chown=10001:10001`; the sample
config files COPY'd into it (byte-parity preserved). `/entrypoint.sh` dropped
(direct binary ENTRYPOINT, no CMD — Known deltas #5); HEALTHCHECK removed (#3).
Vanilla untouched (byte-identical to onboarding).

| Gate | 1.39.1 | 1.38.4 |
|------|--------|--------|
| `make build` (hardened) | PASS | PASS |
| G4 filesystem triple (/tmp, ca-certificates.crt, zoneinfo) | present | present |
| no shell/coreutils in image | confirmed | confirmed |
| `Config.User` / ENTRYPOINT / Cmd / Healthcheck | `10001:10001` / `["/usr/bin/telegraf"]` / null / null | idem |
| functional hardened | 16/16 | 16/16 |
| functional vanilla (parity) | 16/16 | 16/16 |
| upstream quick (Class B, unchanged runner) | PASS (9 ok, 0 FAIL) + `--version` identity | PASS (0 FAIL) + `--version` identity |
| trivy OS HIGH/CRIT (hardened) | **0** (was 11) | **0** (was 11) |
| trivy gobinary HIGH/CRIT (hardened) | 1 (identical to pre-migration) | 20 (identical to pre-migration) |
| size (hardened) | 395 → 314 MB | 392 → 310 MB |

- G4 triple-check (tar-export): `/tmp`, `/etc/ssl/certs/ca-certificates.crt`,
  `/usr/share/zoneinfo/` all present on both versions; no `/bin/sh`, `bash`,
  `cat`, `grep`, `id`, or `entrypoint.sh` in the image. `/etc/telegraf` +
  `telegraf.d` owned uid 10001; sample config non-empty with `[agent]`.
- Functional 16/16 hardened + 16/16 vanilla on both versions — including SIGHUP
  hot reload (in-place config rewrite → new input active), SIGTERM graceful
  flush, `--config`/`--config-directory` merge, inputs.http against a private
  nginx, processors.rename, and the shipped sample-config presence/`[agent]`
  parity check (read via the docker archive API on distroless — no shell).
- Trivy (2026-07-04, trivy 0.50.0, `--scanners vuln`): hardened **0** OS
  HIGH/CRIT on both (debian 13, was 11 on bookworm-slim). The gobinary findings
  are the go.sum-pinned dependency CVEs, **identical** to the pre-migration
  binary (runtime-only migration — the builder/test stages are byte-identical
  bar an inert `mkdir` on the build RUN, so the shipped binary bits are the same):
  1.39.1 = 1 (rclone CVE-2026-49980); 1.38.4 = 20 (x/crypto ×9, x/net ×4,
  docker/docker ×3, rclone ×3, go-billy). The like-for-like comparison method (trivy's
  dpkg blind spot hides the same gobinary set on vanilla — scan the extracted
  binary to compare apples-to-apples) is unchanged from onboarding: like-for-like
  totals 1.39.1 hardened 1 vs official 37; 1.38.4 hardened 20 vs official 56.
- Sizes: hardened **395 → 314 MB** (1.39.1) / **392 → 310 MB** (1.38.4) — the
  ~81/82 MB drop is exactly the bookworm-slim → static-debian13 base swap; the
  ~310 MB telegraf binary dominates and is byte-size-identical to before.

## Support reality

Telegraf publishes patch releases on the two most recent minor lines; the
official Docker image (Docker Official `telegraf`, built from
influxdata/influxdata-docker) tracks the same. Both versions here were
published on Docker Hub at the exact tags (no VANILLA_VERSION lag var needed).
