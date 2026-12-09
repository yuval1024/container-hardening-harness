# blackbox-exporter Testing Guide

Tests are shared across versions; each version dir's Makefile targets them.

## Directory Layout

```
images/blackbox-exporter/
  0.28/            # newer line (VERSION=0.28.0)
    Makefile
    BUILD.md       # exact reproducible build recipe (lightweight-tag commit pin)
    image/         # Dockerfile (builder + test + runtime stages),
                   # Dockerfile.vanilla, passwd, group, patches/
                   # (passwd/group = uid-10001 overlay for the distroless runtime)
  0.27/            # previous stable line (VERSION=0.27.0; annotated tag —
                   # pin is the peeled commit)
  tests/           # shared pytest functional tests (19 tests; docker SDK;
                   # nginx probe backend on a private network, zero host ports)
  upstream-tests/  # Class B runner: go test in the hardened Dockerfile's test stage
```

No benchmarks/ — none defined for this image (mariadb/coredns
precedent); the exporter is I/O-bound glue, and `probe_duration_seconds` is
already asserted functionally.

## Quick Reference

From the repository root:

```bash
make -C images/blackbox-exporter/0.28 build test           # build + functional (hardened)
make -C images/blackbox-exporter/0.28 test-vanilla         # same suite vs official busybox image
make -C images/blackbox-exporter/0.28 upstream-test-quick  # go test -short ./config/... ./prober/...
make -C images/blackbox-exporter/0.28 upstream-test        # same pkgs WITHOUT -short (3 tests dial
                                       # external endpoints; on-demand)
make -C images/blackbox-exporter/0.28 compare              # trivy hardened vs vanilla
```

All host ports are random (docker-assigned). Probe targets are an nginx
backend (`nginx:1.25-alpine`, same pin as images/curl) on a private docker
network with zero host ports, addressed by container IP. Containers are named
`sc-blackbox-test-*`.

## Functional test suite (19 tests, hardened AND vanilla)

- Binary identity: `--version` vs image tag; non-root uid 10001
  (hardened-only, see Known deltas #1)
- Endpoints: `/-/healthy` → 200 "Healthy"; `/metrics` →
  `blackbox_exporter_build_info{version=...}` matching the tag; `/config`
  shows the loaded modules
- Probes (mounted blackbox.yml with http_2xx / tcp_connect / icmp modules):
  http_2xx against nginx → `probe_success 1` (+ `probe_http_status_code 200`,
  `probe_duration_seconds`, `probe_http_version`); http_2xx against a closed
  port → `probe_success 0` (exporter still answers 200); tcp_connect open →
  1, closed → 0; unknown module → HTTP 400 "Unknown module"; icmp — skipped
  (Known deltas #2)
- Lifecycle: image's default CMD serves the shipped example config
  (no mounts) and reports healthy; GET `/-/reload` → 405; config reload picks
  up a new module via POST `/-/reload` and via SIGHUP (config dir bind-mount,
  file rewritten host-side); invalid config exits nonzero; SIGTERM → graceful
  exit 0; restart keeps serving.

Results per variant: hardened = 18 pass + 1 skip (icmp), vanilla = 17 pass +
2 skips (icmp, non-root) — both versions.

## Class B upstream testing

blackbox_exporter's official suite is unit tests only: probers are exercised
IN-PROCESS against local listeners (httptest servers, local TCP/DNS/gRPC
servers via miekg/dns and grpc-go) — there is no mode that targets an
external binary (and the official image doesn't compile at all: the
`Dockerfile` at the tag copies the promu-built release binary onto
quay.io/prometheus/busybox). Strongest available evidence, implemented as in
nats/caddy/coredns:

1. **Same-stage suite:** the hardened `image/Dockerfile` has a `test` stage
   `FROM builder` — identical source checkout (commit verified), identical
   `GOTOOLCHAIN` (pinned from the official binary's stamp, cross-checked
   against `.promu.yml`), identical CGO_ENABLED=0 — driven by
   `upstream-tests/run.sh` via `docker build --target test
   --no-cache-filter test`.
2. **Binary identity:** run.sh asserts the shipped image's `--version`
   output contains `version <tag>`. (In-Dockerfile assertions additionally
   pin the full `(branch: HEAD, revision: <commit>)` string and the go
   toolchain — both identical to the official binary's stamp.)
3. **Shipped-artifact coverage:** the functional pytest layer (19 tests)
   exercises the actual shipped binary.

Quick mode = `go test -short ./config/... ./prober/...`. The `-short` flag
is upstream's own network-test gate — exactly three tests dial external
endpoints (`TestChooseProtocol` → ipv6.google.com,
`TestRedirectToTLSHostWorks` → prometheus.io, `TestSkipResolvePhase` → proxy
resolution) and all three guard themselves with `testing.Short()`; no
hand-rolled `-run` filter is needed. **Verified offline + deterministic:**
after the gate run, the suite was rerun inside the built test-stage image
with `--network none` and `GOPROXY=off` (2026-07-04) — 0.28.0: 75 PASS / 0 FAIL / 3 skips;
0.27.0: 65 PASS / 0 FAIL / 3 skips (the skips being exactly those three
guards; no module downloads, no external DNS). Full mode = the same packages
without `-short` — needs external network, on-demand, not a
per-commit gate.

## Known deltas vs the official image (sanctioned vanilla-parity exceptions)

1. **User:** official runs as root (upstream kept root so the icmp prober's
   raw sockets work out of the box); ours runs as `blackbox` (uid 10001) via
   our own `passwd`/`group` COPY'd over the distroless base's `nonroot` (65532).
   Gated test: `test_runs_as_nonroot_uid_10001` (skipped on vanilla). Since the
   hardened runtime is distroless (no `id`/shell), that test asserts non-root
   via the image's `Config.User == "10001:10001"` and the host process table
   (`docker top`, UID column not root/0), per the distroless-migration
   test-contract — not `exec_run(["id","-u"])`.
2. **icmp module:** needs raw-socket privileges (CAP_NET_RAW, or unprivileged
   datagram ICMP via ping_group_range — Docker's default sysctl covers root
   but the hardened uid-10001 container holds no effective capabilities).
   `test_icmp_probe` is skipped on both variants;
   http/tcp probes are the exercised surface. Operators who need icmp on the
   hardened image can run it with `--cap-add NET_RAW` only if they also
   arrange ambient caps or file caps — or simply run the official-root
   pattern; documented, not gated.
3. **HEALTHCHECK:** removed on the hardened image. The prior hardened check was
   a bash `/dev/tcp` GET /-/healthy probe; the distroless runtime has no shell,
   and the official image defines no HEALTHCHECK either, so it was dropped.
   Readiness/liveness is proven by the functional suite probing /-/healthy on
   the mapped :9115 externally (`wait_for_http`/`http_get`).
   Dockerfile.vanilla (busybox baseline) keeps its own `wget`-applet
   healthcheck (verified present + healthy) — that is the vanilla-parity delta.
4. **Packaging/base:** official = promu-built release binary on
   quay.io/prometheus/busybox (uclibc, no OS package metadata); ours =
   compiled from the verified tag checkout with the same .promu.yml recipe
   and the official release toolchain, on **distroless static-debian13**
   (digest-pinned
   `gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31…d79c`) — `--version`
   output (version, branch HEAD, revision, go version) is identical on both
   variants, so no version-test relaxation is needed. The distroless/static
   runtime that the initial onboarding left as a follow-up
   is now done (see the dated distroless-migration results below; current numbers: [wiki/results.md](../../wiki/results.md)).
   Shape parity otherwise:
   ENTRYPOINT ["/bin/blackbox_exporter"], CMD
   ["--config.file=/etc/blackbox_exporter/config.yml"], binary at
   /bin/blackbox_exporter (distroless symlinks /bin → /usr/bin), example config
   at /etc/blackbox_exporter/config.yml, EXPOSE 9115.

## Results — 2026-07-04 (initial onboarding)

- Functional: hardened 18/18 PASS + 1 sanctioned skip; vanilla 17/17 PASS +
  2 sanctioned skips — both versions (0.28.0, 0.27.0).
- Upstream quick (Class B): PASS both versions (`ok .../config`,
  `ok .../prober`); offline rerun (`--network none`, `GOPROXY=off`, `-v`)
  75/0/3 (0.28.0) and 65/0/3 (0.27.0) — deterministic, no network.
  Shipped-binary version identity asserted (in-Dockerfile + run.sh): stamps
  byte-identical to the official binaries' for version/branch/revision/
  toolchain (`0.28.0 HEAD 5a059be... go1.25.5` / `0.27.0 HEAD 46ea022...
  go1.24.4`).
- Build-recipe fidelity: `go version -m` diff vs the official 0.28.0 binary —
  dep graph, toolchain, GOAMD64, DefaultGODEBUG, vcs stamps identical;
  ldflags differ only in BuildUser/BuildDate values. Binary sizes within
  0.15% (no `-trimpath` in the promu recipe → build-dir path strings differ).
- Healthcheck: `healthy` on hardened (bash /dev/tcp) and vanilla (wget) —
  verified live.
- Trivy 0.50.0 HIGH/CRITICAL (2026-07-04 DB):

  | Image | OS packages | blackbox_exporter gobinary | Total |
  |---|---|---|---|
  | 0.28.0-hardened | 11 (debian 12.14: gzip, libacl1, libtinfo6, ncurses-base, ncurses-bin, perl-base ×5, zlib1g — the known will_not_fix/fix_deferred base set) | 15 | 26 |
  | 0.28.0-vanilla  | 0 (busybox/uclibc — no OS package metadata) | 15 | 15 |
  | 0.27.0-hardened | 11 (same base set) | 16 | 27 |
  | 0.27.0-vanilla  | 0 | 16 | 16 |

  Reading: the base inversion vs the busybox official is expected (same
  class as nats/scratch and coredns/distroless;
  a distroless/static runtime would flip it). The
  gobinary findings are identical hardened vs vanilla on each line: all are
  dependency CVEs pinned by the tag's go.sum (0.28.0: x/crypto ×9, x/net ×5,
  grpc ×1; 0.27.0 additionally one more x/crypto) — rebuilding cannot remove
  them without an upstream release; pinning the release toolchain (parity
  choice) left zero stdlib findings on either line.
- Sizes: hardened 118/116MB vs vanilla 36.5/34.3MB (bookworm-slim vs
  busybox; same delta class as other Go images).

## Results — 2026-07-04 (distroless-static runtime migration)

Runtime base swapped `debian:bookworm-slim` → digest-pinned
`gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31…d79c` (per
the `distroless-migration` skill). uid 10001
via COPY'd passwd/group; HEALTHCHECK dropped (no shell); the config COPY
materialises /etc/blackbox_exporter (no mkdir/RUN); no writable data-dir
skeleton (the exporter is stateless — config in, metrics out).
`test_runs_as_nonroot_uid_10001` re-expressed as `Config.User` + `docker top`.
No functional/config behavior changed. The icmp module remains a sanctioned
skip on both variants (uid 10001 holds no CAP_NET_RAW — unchanged by this
migration).

- Functional: hardened **18/18 PASS + 1 skip** (icmp), vanilla **17/17 PASS +
  2 skips** (icmp, non-root) — both versions (0.28.0, 0.27.0). 19 tests
  ×2 versions ×2 variants.
- Upstream quick (Class B): PASS both versions (`ok .../config`,
  `ok .../prober`); the `test` stage is `FROM builder` and is untouched by the
  migration. Shipped-binary version identity re-asserted on the distroless
  image (`0.28.0 HEAD 5a059be… go1.25.5`, `0.27.0 HEAD 46ea022… go1.24.4`).
- Filesystem (G4 tar-export triple): `/tmp`, `ca-certificates.crt`, and
  `/usr/share/zoneinfo/` all present on both hardened images; `/etc/passwd`
  = `blackbox:x:10001:10001:blackbox:/:/sbin/nologin`, no shell/apt/id
  binaries, `Config.User=10001:10001`, `Config.Healthcheck=<nil>`,
  ENTRYPOINT/CMD unchanged.
- Trivy 0.50.0 HIGH/CRITICAL (2026-07-04 DB), before → after the migration. The
  gobinary sets are unchanged (byte-identical binary — only the runtime stage
  moved): the VulnerabilityID lists were captured on the pre-migration images
  and diffed identical post-migration.

  | Image | OS pkgs | blackbox_exporter gobinary | Total |
  |---|---|---|---|
  | 0.28.0-hardened | 11 → **0** | 15 → 15 (identical IDs) | 26 → **15** |
  | 0.27.0-hardened | 11 → **0** | 16 → 16 (identical IDs) | 27 → **16** |

  The 11 bookworm-slim base OS findings are eliminated on both lines; hardened
  now matches the busybox official at 0 OS. The gobinary findings are
  go.sum-pinned dependency CVEs, out of scope for (and untouched by) a
  runtime-base swap.
- Image size: 0.28.0 118 MB → **36.0 MB**; 0.27.0 116 MB → **33.8 MB**
  (now within ~MB of the busybox vanilla, at 0 OS findings).
