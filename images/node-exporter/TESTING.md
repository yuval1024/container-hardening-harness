# node_exporter — Testing

Hardened, from-source builds of prometheus/node_exporter with vanilla
(official `prom/node-exporter`) baselines for parity and CVE comparison.

## Directory layout

```
images/node-exporter/
  1.11/                     # 1.11.x line (current: 1.11.1)
    Makefile                # build/test/scan targets for this version
    BUILD.md                # exact reproducible build receipt
    image/
      Dockerfile            # builder (golang alpine) + test stage + distroless static runtime
      Dockerfile.vanilla    # thin wrapper around prom/node-exporter:v1.11.1
      passwd, group         # uid-10001 overlay COPY'd over the distroless base's nonroot
      patches/              # empty (future use)
  1.10/                     # 1.10.x line (current: 1.10.2) — same shape
  tests/
    conftest.py             # fixtures: random ports, metrics helpers
    test_node_exporter_deep.py  # 13 functional tests, shared hardened+vanilla
  upstream-tests/
    run.sh                  # Class-B driver: docker build --target test
  TESTING.md                # this file
```

## Quick reference

```bash
cd images/node-exporter/1.11        # or 1.10

make build                # hardened image (source build, pinned tag+commit)
make build-vanilla        # official image wrapper
make test                 # pytest deep tests vs hardened
make test-vanilla         # same tests vs vanilla (must pass identically)
make upstream-test-quick  # official go test ./collector/... (~10 s)
make upstream-test        # official go test ./... (make-test scope)
make compare              # trivy CVE + size comparison
```

Pytest is always invoked with `-o "addopts="` (see Makefile).

## Test layers

### 1. Upstream tests (Class B — the most important layer)

node_exporter's upstream suite is A-embedded (`end-to-end-test.sh`
drives the built binary); this repo uses the Class-B test-stage
pattern instead. Implemented as a `test` stage in the hardened Dockerfile —
same checkout (annotated tag, peeled commit asserted in-Dockerfile), same
GOTOOLCHAIN as the shipped binary by construction. It mirrors upstream
`make test` semantics exactly: `./ttar` extraction of the `sys`/`udev`
fixture archives, then `go test -short`.

Bridge to the A-embedded intent: the test stage installs the shipped binary
into `GOPATH/bin`, so in full mode the root-package tests
(`node_exporter_test.go`: `TestFileDescriptorLeak`,
`TestHandlingOfDuplicatedMetrics` — they exec the binary and scrape it over
HTTP) run against the exact shipped artifact instead of skipping.

- **quick** = `go test -short ./collector/...` — the whole collector package
  (fixture-driven, in-process). A `-run` subset was considered (task wording)
  but the full package runs in ~9 s, so narrowing saves nothing and loses
  coverage (caddy precedent). Verified offline-deterministic twice per
  version; second run inside the built test-stage image with
  `--network none` + `GOPROXY=off` (coredns pattern — `docker build
  --network=none` would bust the layer cache instead).
- **full** = `go test -short ./...` (upstream `make test` scope + root-package
  tests vs the shipped binary).
- `--no-cache-filter test` forces reruns; `set -o pipefail` guards the
  `| tee` in the RUN (without it, `tee` masks a failing `go test`).

Results (2026-07-04): quick PASS ×2 per version (incl. offline run),
full PASS ×1 per version, shipped-binary version identity asserted by run.sh.

### 2. Pytest functional tests (13, shared hardened + vanilla)

`tests/test_node_exporter_deep.py` — all 13 passed on all four variants
(1.11.1/1.10.2 × hardened/vanilla) on 2026-07-04, zero skips:

- Binary identity: `--version` matches tag (`exec_run(["/bin/node_exporter",
  "--version"])` — argv[0] is the shipped binary, allowed on distroless);
  `node_exporter_build_info` version label matches tag; process is non-root.
  The hardened distroless runtime ships no `grep`/shell, so non-root is
  asserted via `Config.User == "10001:10001"` + `docker top` (UID column not
  root/0), per the distroless-migration test-contract; the vanilla busybox
  image keeps the `/proc/1/status` read (PID-1 uid 65534).
- Endpoints: `/metrics` 200 with `node_cpu_seconds_total` +
  `node_memory_MemTotal_bytes`; `/` landing page 200 ("Node Exporter");
  `--web.telemetry-path` honored.
- Collector flags: `--collector.disable-defaults --collector.cpu` → the
  collector set is exactly `{cpu}`; `--no-collector.netdev` removes netdev
  only; textfile collector reads a mounted `.prom` file
  (`node_textfile_scrape_error 0`). The mount target is the image's shipped
  textfile-collector skeleton directory
  (`/var/lib/node_exporter/textfile_collector`, owned 10001 — a builder-staged
  skeleton on the no-shell distroless runtime).
- Web flags: `--web.listen-address=:9101` honored.
- Lifecycle: SIGTERM stop (see exit-code note below); unknown flag exits
  non-zero; restart keeps serving.

Conventions: random docker-assigned host ports everywhere; containers named
`sc-node-exporter-test-*`; mounted files 0644 / dirs 0755 (non-root reader).

**/proc & /sys scope:** tests read the container's own /proc and /sys —
that is sufficient and correct for functional validation. Production
deployments that want HOST metrics run e.g.
`docker run --pid=host -v /:/host:ro,rslave prom/node-exporter --path.rootfs=/host`.
Tests deliberately do not mount host /proc or /sys.

**SIGTERM exit code is 2 on both variants** (verified against the official
image before writing the test): node_exporter installs no SIGTERM handler,
and as PID 1 the Go runtime cannot re-raise a default-action signal onto
init, so `dieFromSignal` falls through to `exit(2)`. The test asserts
prompt termination with code 2 (137 would mean SIGKILL after the stop
timeout). Under `docker run --init` it would be 143 instead.

### 3. Benchmarks

No benchmark is defined for node_exporter — skipped (coredns/traefik
precedent). If added later: `ab`/`wrk` against `/metrics` on both variants.

## Known deltas (sanctioned exceptions)

1. **Base image**: hardened runs on digest-pinned
   `gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31…d79c`; official is
   quay.io/prometheus/busybox (uclibc). See the dated distroless-migration
   results below; current numbers: [wiki/results.md](../../wiki/results.md).
2. **User**: hardened uid 10001 (`node_exporter`) via our own `passwd`/`group`
   COPY'd over the distroless base's `nonroot` (65532); official `nobody`
   65534. Both non-root. The shared `test_runs_as_nonroot`: on the hardened
   distroless image (no `id`/`grep`/shell) it asserts `Config.User ==
   "10001:10001"` AND the host process table (`docker top`, UID column not
   root/0), per the distroless-migration test-contract; on the vanilla busybox
   image it reads PID-1 uid from `/proc/1/status` (65534).
3. **HEALTHCHECK**: removed on the hardened image. The prior hardened check was
   a bash `/dev/tcp` probe on :9100; the distroless runtime has no shell, and
   the official image defines no HEALTHCHECK either, so it was dropped.
   Readiness/liveness is proven by the functional suite probing `/metrics` on
   the mapped :9100 externally (`wait_for_metrics`). The vanilla wrapper
   (busybox baseline) keeps its own `wget`-applet healthcheck (verified
   present + healthy) — that is the vanilla-parity delta.
4. **Version stamp**: `--version` output matches the official for version,
   revision, branch (HEAD) and go version (go1.26.1 / go1.25.3 — pinned to
   the official binary's own stamp); `build user`/`build date` necessarily
   differ (promu stamps the release builder's host/time).
5. **Build tags label**: both official and ours print `tags: unknown`
   (promu does not stamp `version.Tags`).

## Results — 2026-07-04 (initial onboarding, bookworm-slim runtime)

| Variant | Functional | Upstream quick | Upstream full | Trivy 0.50.0 HIGH/CRIT | Size |
|---|---|---|---|---|---|
| 1.11.1-hardened | 13/13 | PASS (+offline) | PASS | 11 os-pkgs + 14 gobinary | 98.6MB |
| 1.11.1-vanilla  | 13/13 | n/a | n/a | 0 os-pkgs + 14 gobinary | 25.8MB |
| 1.10.2-hardened | 13/13 | PASS (+offline) | PASS | 11 os-pkgs + 16 gobinary | 97.8MB |
| 1.10.2-vanilla  | 13/13 | n/a | n/a | 0 os-pkgs + 16 gobinary | 25.7MB |

Reading the trivy numbers:

- The 11 os-pkgs findings are the identical bookworm-slim will_not_fix set
  seen on every Go image built on bookworm-slim (gzip, libacl1, libtinfo6, ncurses ×2,
  perl-base ×5, zlib1g). Known delta #1.
- gobinary findings are identical hardened vs vanilla per version
  (1.11.1: x/crypto ×9, x/net ×5; 1.10.2: x/crypto ×10, x/net ×5,
  opencontainers/selinux ×1) — go.sum-pinned dependency CVEs at the tag.
  Building with the exact official toolchain (parity choice) leaves no
  stdlib CVE delta to remove; a newer upstream release is the only fix.
- Healthcheck: `healthy` on both variants (official defines none).

## Results — 2026-07-04 (distroless-static runtime migration)

Runtime base swapped `debian:bookworm-slim` → digest-pinned
`gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31…d79c` (per
the `distroless-migration` skill). uid 10001 via
COPY'd passwd/group; HEALTHCHECK dropped (no shell); the writable
textfile-collector directory (`/var/lib/node_exporter/textfile_collector`)
ships as a builder-staged skeleton COPY'd with uid-10001 ownership (no RUN
mkdir/chown — no shell). `test_runs_as_nonroot` re-expressed (hardened:
`Config.User` + `docker top`; vanilla: `/proc/1/status` read). No
functional/collector behavior changed.

- Functional: **13/13** on all four variants (1.11.1/1.10.2 × hardened/vanilla),
  zero skips — including the textfile collector reading a mounted `.prom` from
  the shipped skeleton dir.
- Upstream quick (Class B): PASS both versions (`ok .../collector`); the `test`
  stage is `FROM builder` and is untouched by the migration. Shipped-binary
  version identity re-asserted on the distroless image
  (`1.11.1 HEAD 0dd664d… go1.26.1`, `1.10.2 HEAD 654f19d… go1.25.3`).
- Filesystem (G4 tar-export triple): `/tmp`, `ca-certificates.crt`, and
  `/usr/share/zoneinfo/` all present on both hardened images;
  `/etc/passwd` = `node_exporter:x:10001:10001:node_exporter:/:/sbin/nologin`;
  textfile skeleton present + owned 10001:10001; no shell/id/apt/grep binaries;
  `Config.User=10001:10001`, `Config.Healthcheck=<nil>`, ENTRYPOINT unchanged.
- Trivy 0.50.0 HIGH/CRITICAL (2026-07-04 DB), before → after. The gobinary sets are
  unchanged (byte-identical binary — only the runtime stage moved): the
  VulnerabilityID lists were captured on the pre-migration images and diffed
  identical post-migration.

  | Image | OS pkgs | node_exporter gobinary | Total |
  |---|---|---|---|
  | 1.11.1-hardened | 11 → **0** | 14 → 14 (identical IDs) | 25 → **14** |
  | 1.10.2-hardened | 11 → **0** | 16 → 16 (identical IDs) | 27 → **16** |

  The 11 bookworm-slim base OS findings are eliminated on both lines; hardened
  now matches the busybox official at 0 OS. The gobinary findings are
  go.sum-pinned dependency CVEs, out of scope for (and untouched by) a
  runtime-base swap.
- Image size: 1.11.1 98.6 MB → **26.0 MB**; 1.10.2 97.8 MB → **25.2 MB**
  (now within ~MB of the busybox vanilla, at 0 OS findings).

**SIGTERM exit code remains 2** on both variants — documented ground-truth
behavior (node_exporter installs no SIGTERM handler; as PID 1 the Go runtime
falls through to `exit(2)`), unchanged by this migration and not "fixed".
