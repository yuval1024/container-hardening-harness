# Prometheus Testing Guide

Tests are shared across versions; each version dir's Makefile targets them.

## Directory Layout

```
images/prometheus/
  3.13/            # newer line (VERSION=3.13.0)
    Makefile
    BUILD.md       # exact reproducible build recipe (peeled-tag commit pin)
    image/         # Dockerfile (builder + test + runtime stages),
                   # Dockerfile.vanilla, passwd, group, patches/
                   # (passwd/group = uid-10001 overlay for the distroless runtime)
  3.5/             # LTS line (VERSION=3.5.4, patched 2026-06)
  tests/           # shared pytest functional tests (19 tests; HTTP API via
                   # urllib, docker SDK)
  upstream-tests/  # Class B runner: go test in the hardened Dockerfile's test stage
```

No benchmarks/ — not requested for this unit; `promtool tsdb bench write` /
prombench are the ecosystem tools if added later.

## Quick Reference

From the repository root:

```bash
make -C images/prometheus/3.13 build test           # build + functional (hardened)
make -C images/prometheus/3.13 test-vanilla         # same suite vs official busybox image
make -C images/prometheus/3.13 upstream-test-quick  # go test ./config/... ./promql/parser/...
make -C images/prometheus/3.13 upstream-test        # FULL go test ./... (long; on-demand)
make -C images/prometheus/3.13 compare              # trivy hardened vs vanilla
```

All host ports are random (docker-assigned). Containers are named
`sc-prometheus-test-*`; test volumes `sc-prometheus-test-vol-*` (removed with
`remove(v=True)` — the image declares VOLUME /prometheus, so plain removal
would leak an anonymous volume per container).

## Functional test suite (19 tests, hardened AND vanilla — zero skips)

- Endpoints/identity: `/-/healthy` + `/-/ready` 200; `/api/v1/status/buildinfo`
  version == image-tag version (revision is the same 40-char tag commit on
  both variants — we build from the exact pinned commit); `prometheus_build_info`
  on /metrics; `--version` via exec; embedded web UI (builtinassets) serves HTML.
- Scrape + PromQL (mounted prometheus.yml, 1s self-scrape): scalar query API;
  `up{job="prometheus"} == 1`; targets API shows the self target `health=up`;
  recording rule (`job:up:sum`) loads via /api/v1/rules and evaluates;
  `/api/v1/status/flags` shows the `--web.max-connections=256` override;
  `/api/v1/status/config` returns the mounted config.
- Reload: `POST /-/reload` (with `--web.enable-lifecycle`) and `SIGHUP` both
  apply an edited config (external_labels marker asserted via status/config).
- TSDB lifecycle (named volume at /prometheus, --storage.tsdb.path default
  CMD): samples written before a clean stop are queryable at the pre-restart
  timestamp after a new container starts on the same volume (WAL replay);
  SIGTERM → exit code 0 + "See you next time!" goodbye log, and the restart
  has no crash-recovery markers (corrupt/unclean) in its logs.
- Failure/process: invalid config exits nonzero; PID-1 is non-root on both
  variants — vanilla (busybox) keeps the `/proc/1/status` grep (uid 65534,
  nobody); the hardened distroless runtime has no grep/shell, so it asserts
  `Config.User == "10001:10001"` + the host process table (`docker top`, UID
  column not root), per the distroless-migration test-contract (no skip on
  either variant); `promtool check config` passes on the mounted config (the
  shipped promtool binary execs fine on distroless); the default shipped
  example config starts and serves the APIs with default flags.

Flag-override note (both variants): `command=[...]` replaces the whole default
CMD — tests restate `--config.file` + `--storage.tsdb.path` before appending
extra flags (DEFAULT_CMD in conftest.py).

## Class B upstream testing

Prometheus's official suite is `go test ./...`; servers are started
IN-PROCESS from library code — there is no harness that drives an external
binary (and the official image doesn't compile at all: the Dockerfile at the
tag copies promu-built release binaries onto quay.io/prometheus/busybox).
Strongest available evidence, implemented as in nats/caddy/coredns:

1. **Same-stage suite:** the hardened `image/Dockerfile` has a `test` stage
   `FROM builder` — identical source checkout (peeled annotated-tag commit
   verified), identical `GOTOOLCHAIN` (pinned to the official binary's
   reported go version), identical CGO_ENABLED=0 and build tags
   (`netgo,builtinassets`) — driven by `upstream-tests/run.sh` via
   `docker build --target test --no-cache-filter test`.
2. **Binary identity:** run.sh asserts the shipped image's `--version` output
   contains `prometheus, version <tag>` and `tags: netgo,builtinassets`.
   The full stamp (version, branch HEAD, revision, go version, tags) is
   byte-identical to the official binary's — asserted in-Dockerfile too.
3. **Shipped-artifact coverage:** the functional pytest layer (19 tests)
   exercises the actual shipped binaries (prometheus + promtool).

Quick mode = `go test ./config/... ./promql/parser/...` (config
loading/validation + the PromQL parser). **Verified offline + deterministic
(2026-07-04):** passed twice per version, the second run inside the test-stage image with
`--network none` and `GOPROXY=off` (no module downloads, no external
endpoints). Full mode = `go test ./...`, which is long and includes discovery
plugins that reach external endpoints (cloud SDs, docker) — on-demand,
not a per-commit gate.

## Known deltas vs the official image (sanctioned vanilla-parity exceptions)

1. **Base + user:** official is quay.io/prometheus/busybox (BusyBox/uclibc
   Buildroot) with user `nobody` (65534); ours is **distroless
   static-debian13** (uid 10001 via COPY'd `image/passwd`+`image/group`, the
   base's `nonroot` 65532 overwritten). Both run non-root; the shared
   `test_runs_as_nonroot` asserts non-root on both variants (no skip) but with
   per-variant mechanisms: vanilla busybox reads `/proc/1/status` (has grep),
   the hardened distroless image (no grep/shell) uses `Config.User` +
   `docker top`, per the distroless-migration test-contract.
2. **HEALTHCHECK:** the official image defines none. Hardened: **removed** —
   the prior probe was `bash` `/dev/tcp` and distroless has no shell; readiness
   is proven by the functional suite probing the mapped port externally.
   Dockerfile.vanilla is untouched (keeps its busybox `wget -q` probe).
3. **Packaging:** official = promu-built release binaries; ours = compiled
   from the verified tag checkout with the promu-equivalent recipe
   (.promu.yml tags + ldflags) and the official binary's exact go toolchain —
   `--version` output (version, branch HEAD, revision, go version, tags) is
   identical on both variants except build user/date. Web-UI assets are the
   official release artifact (SHA256-pinned), same provenance as the assets
   inside the official binaries — see BUILD.md.
4. **npm_licenses (3.5 line only):** official 3.5 ships
   `/npm_licenses.tar.bz2`; generating it requires the full pnpm
   node_modules tree, which the prebuilt-assets path deliberately avoids —
   the hardened image ships LICENSE + NOTICE but not npm_licenses.tar.bz2
   (the archive is available in the upstream release tarball). The 3.13
   official image dropped it from the Dockerfile as well.
5. **Base:** hardened is now **distroless static-debian13** (digest-pinned
   `gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31…d79c`), migrated
   from debian bookworm-slim (see the dated distroless results section;
   current numbers: [wiki/results.md](../../wiki/results.md)). Shape parity otherwise: ENTRYPOINT ["/bin/prometheus"], CMD
   [--config.file=..., --storage.tsdb.path=/prometheus], binaries at
   /bin/{prometheus,promtool}, example config at
   /etc/prometheus/prometheus.yml, WORKDIR /prometheus, VOLUME /prometheus,
   EXPOSE 9090, LICENSE/NOTICE at /. The writable TSDB dir /prometheus is a
   builder skeleton COPY'd `--chown=10001:10001` so volumes inherit uid-10001
   ownership.

## Results — 2026-07-04 (initial onboarding)

- Functional: 19/19 PASS on all four variants (3.13.0/3.5.4 ×
  hardened/vanilla), zero skips — the sanctioned-exception mechanism exists
  but is unused.
- Upstream quick (Class B): PASS both versions ×2 runs each
  (`ok github.com/prometheus/prometheus/config`,
  `ok github.com/prometheus/prometheus/promql/parser`); second run fully
  offline (`--network none`, `GOPROXY=off`). Shipped-binary identity asserted
  (version 3.13.0 go1.26.4 / 3.5.4 go1.25.11, branch HEAD, tag revision,
  tags netgo,builtinassets — identical to the official binaries' stamps).
- Trivy 0.50.0 HIGH/CRITICAL (2026-07-04 DB):

  | Image | OS packages | gobinary (prometheus + promtool) | Total |
  |---|---|---|---|
  | 3.13.0-hardened | 11 (debian 12.14; the known will_not_fix/fix_deferred base set: gzip, libacl1, libtinfo6, ncurses ×2, perl-base ×5, zlib1g) | 0 + 0 | 11 |
  | 3.13.0-vanilla  | 0 (busybox/uclibc) | 0 + 0 | 0 |
  | 3.5.4-hardened  | 11 (same base set) | 12 + 12 | 35 |
  | 3.5.4-vanilla   | 0 (busybox/uclibc) | 12 + 12 | 24 |

  Reading: the official busybox base wins on OS packages (the same
  bookworm-slim will_not_fix set as nats/caddy/coredns — the expected base
  inversion; an argument for a distroless/static runtime for Go
  images). The 24 gobinary findings on the 3.5 line are identical hardened
  vs vanilla: all are dependency CVEs pinned by the tag's go.sum
  (golang.org/x/crypto ×9 and github.com/docker/docker ×3, in each of the
  two shipped binaries) — 3.13.0 fixed every one by dep upgrades. Zero
  stdlib findings on either line: we pin the release toolchain (official
  binary's go version) for exact stamp parity, and both release toolchains
  are recent.
- Sizes: hardened 332/389MB vs vanilla 250/307MB (bookworm-slim base +
  ca-certificates vs ~5MB busybox; binaries unstripped on both, mirroring
  .promu.yml which does not pass -s -w).

## Results — 2026-07-04 (distroless-static runtime migration)

Runtime base swapped `debian:bookworm-slim` → digest-pinned
`gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31…d79c` (per
the `distroless-migration` skill). uid 10001 via COPY'd
passwd/group; the writable TSDB dir `/prometheus` is an empty builder skeleton
COPY'd `--chown=10001:10001`; HEALTHCHECK dropped (no shell);
`test_runs_as_nonroot` re-expressed for the hardened variant as `Config.User` +
`docker top` (vanilla keeps its `/proc/1/status` grep). Builder + `test` stages
untouched → the shipped binaries are byte-identical, so upstream tests and
gobinary findings are invariant by construction. No functional behavior changed.

- Functional: hardened **19/19 PASS**, vanilla **19/19 PASS** — both versions
  (3.13.0, 3.5.4), zero skips. Includes TSDB persistence across restart on a
  named volume (WAL replay queried at the pre-restart timestamp — proves the
  uid-10001 `/prometheus` skeleton lets named volumes be writable), SIGTERM
  graceful shutdown + clean restart, and config reload via both `POST /-/reload`
  and `SIGHUP`.
- Upstream quick (Class B): PASS both versions
  (`ok github.com/prometheus/prometheus/config`,
  `ok github.com/prometheus/prometheus/promql/parser`); shipped-binary
  `--version` identity re-asserted on the distroless image
  (`prometheus, version 3.13.0 …` / `3.5.4 …`, tags `netgo,builtinassets`).
  `upstream-tests/run.sh` unchanged.
- Filesystem (G4 tar-export triple): `/tmp`, `ca-certificates.crt`, and
  `/usr/share/zoneinfo/` all present on both hardened images; `/etc/passwd`
  = `prometheus:x:10001:10001:…:/prometheus:/sbin/nologin`, `/prometheus` owned
  `10001:10001`, `/bin/{prometheus,promtool}` present (merged-usr → /usr/bin),
  no shell/apt/id binaries, `Config.User=10001:10001`, `Config.Healthcheck=<nil>`,
  ENTRYPOINT/CMD unchanged.
- Trivy 0.50.0 HIGH/CRITICAL (2026-07-04 DB), before → after the migration:

  | Image | OS pkgs | gobinary (prometheus + promtool) | Total |
  |---|---|---|---|
  | 3.13.0-hardened | 11 → **0** | 0 + 0 → 0 + 0 | 11 → **0** |
  | 3.5.4-hardened  | 11 → **0** | 12 + 12 → 12 + 12 (identical IDs) | 35 → **24** |

  The 11 bookworm-slim base OS findings are eliminated on both lines; 3.13
  hardened now matches the busybox official at 0. The 3.5 line's 12+12 gobinary
  findings are byte-identical before → after (same VulnerabilityID sets — a
  runtime-base swap cannot touch the shipped binaries), leaving total 24 =
  vanilla's 24 (go.sum-pinned dependency CVEs, out of scope for this migration).
- Image size: 3.13.0 332 MB → **250 MB**; 3.5.4 389 MB → **307 MB** — hardened
  now equals the busybox-based official vanilla (250/307 MB) at 0 OS findings.
