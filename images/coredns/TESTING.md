# CoreDNS Testing Guide

Tests are shared across versions; each version dir's Makefile targets them.

## Directory Layout

```
images/coredns/
  1.14/            # newer line (VERSION=1.14.4)
    Makefile
    BUILD.md       # exact reproducible build recipe (lightweight-tag commit pin)
    image/         # Dockerfile (builder + test + runtime stages),
                   # Dockerfile.vanilla, patches/
  1.13/            # previous stable line (VERSION=1.13.2)
  tests/           # shared pytest functional tests (18 tests; DNS client =
                   # dnspython if installed, else built-in raw-socket client —
                   # both UDP and TCP; docker SDK)
  upstream-tests/  # Class B runner: go test in the hardened Dockerfile's test stage
```

No benchmarks/ — not requested for this unit; `dnsperf` is the ecosystem tool
if added later.

## Quick Reference

From the repository root:

```bash
make -C images/coredns/1.14 build test           # build + functional (hardened)
make -C images/coredns/1.14 test-vanilla         # same suite vs official distroless image
make -C images/coredns/1.14 upstream-test-quick  # go test ./core/... ./plugin/file/...
make -C images/coredns/1.14 upstream-test        # FULL go test ./... (long; on-demand)
make -C images/coredns/1.14 compare              # trivy hardened vs vanilla
```

All host ports are random (docker-assigned); **53/udp and 53/tcp are both
mapped** (docker maps UDP fine). Containers are named `sc-coredns-test-*`.

## Functional test suite (18 tests, hardened AND vanilla)

- Binary identity: `-version` vs image tag; non-root uid 10001 (hardened-only,
  see Known deltas #1)
- Default config (no Corefile): whoami on `.:53` responds NOERROR over UDP
  and TCP
- file-plugin zone serving (Corefile + zone file mounted at /etc/coredns,
  `-conf /etc/coredns/Corefile`): A over UDP, A over TCP, AAAA, TXT, SOA, NS,
  NXDOMAIN with SOA in authority
- Endpoints: `health :8080` → 200 OK; `prometheus :9153` → coredns_build_info
  with the right version; coredns_dns_requests_total increments after queries
- forward plugin: front coredns forwards `.` to a second coredns (file-plugin
  zone) on a private docker network — answers and NXDOMAIN propagate. Note:
  `forward` TO must be an IP (container IP fetched at runtime), not a hostname.
- Lifecycle: invalid Corefile (unknown directive) exits nonzero; SIGTERM →
  graceful exit 0; restart keeps serving.
  Gotcha (verified): brace/zone-name garbage like `foo {{{ bar` PARSES —
  Corefile treats the tokens as zone names; only an unknown directive
  reliably fails startup.

## Class B upstream testing

CoreDNS's official suite — including the `test/` integration dir — starts
servers IN-PROCESS from library code; there is no mode that targets an
external binary (and the official image doesn't compile at all: the
`Dockerfile` at the tag copies the prebuilt release binary onto
gcr.io/distroless/static-debian12:nonroot). Strongest available evidence,
implemented as in nats/caddy:

1. **Same-stage suite:** the hardened `image/Dockerfile` has a `test` stage
   `FROM builder` — identical source checkout (lightweight-tag commit
   verified), identical `GOTOOLCHAIN` (pinned from the tag's `.go-version`),
   identical CGO_ENABLED=0 and build tags (`grpcnotrace` on 1.14, none on
   1.13) — driven by `upstream-tests/run.sh` via
   `docker build --target test --no-cache-filter test`.
2. **Binary identity:** run.sh asserts the shipped image's `-version` output
   equals `CoreDNS-<tag>`. (Bonus: lightweight tags mean our
   `git describe` commit stamp is byte-identical to the official binary's.)
3. **Shipped-artifact coverage:** the functional pytest layer (18 tests)
   exercises the actual shipped binary.

Quick mode = `go test ./core/... ./plugin/file/...` (server core config/
registration + file-plugin zone parsing/lookup/tree). **Verified offline +
deterministic (2026-07-04):** passed twice per version, the second run inside the test-
stage image with `--network none` and `GOPROXY=off` (no module downloads, no
external DNS). Full mode = `go test ./...`, which includes `./test/`
integration and plugins that reach external endpoints — on-demand,
not a per-commit gate.

## Running as non-root: port 53 and `--cap-drop ALL`

The image declares `USER 10001:10001` and `/coredns` carries the file capability
`cap_net_bind_service=+ep`, so uid 10001 can bind port 53.

Measured on 2026-12-09 with Docker 27.4.1 (kernel 5.15) on
`localhost/safecontainers/coredns:1.14.4-hardened` and `1.13.2-hardened`, container started
with `-P` and no Corefile, one `A` query sent from the host to the published UDP
port:

| Start options | Result |
|---------------|--------|
| none | starts, the query is answered (`NOERROR`) |
| `--sysctl net.ipv4.ip_unprivileged_port_start=1024` | starts, the query is answered (bound through the file capability) |
| `--cap-drop ALL --cap-add NET_BIND_SERVICE --security-opt no-new-privileges` | starts, the query is answered |
| that sysctl plus `--cap-drop ALL --cap-add NET_BIND_SERVICE` | starts, the query is answered |
| `--cap-drop ALL`, with or without `--security-opt no-new-privileges` | **does not start**: `exec /coredns: operation not permitted` |

The last row is a property of file capabilities: the kernel refuses to execute a
binary whose file capability is missing from the container's bounding set. A
deployment that drops all capabilities must add `NET_BIND_SERVICE` back, also when
the Corefile only listens on a port of 1024 or higher. The same is expected for a
Kubernetes pod (`capabilities: drop: ["ALL"], add: ["NET_BIND_SERVICE"]`); that
was derived from the Docker runs above and not tested on a cluster. The last row
was measured on 1.14.4 with both forms and on 1.13.2 with
`no-new-privileges`. The vanilla image was not measured.

## Known deltas vs the official image (sanctioned vanilla-parity exceptions)

1. **User + exec surface:** both images are now distroless (no shell, no
   coreutils, no `id`). Official runs as `nonroot` (uid 65532); ours uses our
   uid 10001 convention via COPY'd `passwd`/`group`. Gated test:
   `test_runs_as_nonroot_uid_10001` asserts `Config.User == "10001:10001"` plus
   the live process uid via `docker top` (the old `exec_run(["id","-u"])` no
   longer works — distroless has no `id`); skipped on vanilla (65532, not our
   10001). Both images run non-root and both binaries carry
   `cap_net_bind_service=+ep` (we mirror the official Dockerfile's setcap;
   verified to survive `COPY --from` into distroless — `getcap /coredns` →
   `cap_net_bind_service=ep`, uid 10001 binds :53 under
   `--sysctl net.ipv4.ip_unprivileged_port_start=1024`).
2. **HEALTHCHECK:** none on either variant — both are distroless (no shell).
   The distroless migration removed the hardened image's previous bash
   `/dev/tcp` :53 probe (matching the official image, which has none); tests
   probe :53 externally over UDP+TCP.
3. **Packaging:** official = prebuilt release binary; ours = compiled from the
   verified tag checkout with the same Makefile recipe and the same
   `.go-version` toolchain — `-version` output (version, go toolchain, short
   commit) is identical on both variants, so no version-test relaxation is
   needed.
4. **Base:** ours = `gcr.io/distroless/static-debian13:nonroot` (digest-pinned
   `sha256:dfadf314…`, verified 2026-07-04); official =
   distroless/static-debian12. Both are distroless/static now — the
   distroless runtime migration is done here (2026-07-04); the only residual
   base delta is debian13 (ours) vs debian12 (official), both scanning 0 OS
   findings on 2026-07-04. Shape parity otherwise: ENTRYPOINT ["/coredns"], no CMD, binary at
   /coredns, WORKDIR /, EXPOSE 53 53/udp, SSL_CERT_FILE env.

## Results — 2026-07-04 (initial onboarding)

- Functional: hardened 18/18 PASS, vanilla 17 PASS + 1 skip (sanctioned
  exception #1) — both versions (1.14.4, 1.13.2).
- Raw-socket DNS fallback client: verified against a live hardened container
  (A/AAAA/TXT/SOA/NS, UDP+TCP, NXDOMAIN+authority) — the suite normally runs
  with dnspython, the fallback is proven equivalent for these assertions.
- Upstream quick (Class B): PASS both versions ×2 runs each
  (`ok core/dnsserver`, `ok plugin/file`, `ok plugin/file/tree`); second run
  fully offline (`--network none`, `GOPROXY=off`). Shipped-binary version
  identity asserted (`CoreDNS-1.14.4` go1.26.3 232d7ca / `CoreDNS-1.13.2`
  go1.25.5 0233f3e — identical to the official binaries' stamps).
- Trivy 0.50.0 HIGH/CRITICAL (2026-07-04 DB):

  | Image | OS packages | coredns gobinary | Total |
  |---|---|---|---|
  | 1.14.4-hardened | 11 (debian 12.14; the known will_not_fix/fix_deferred base set: gzip, libacl1, ncurses ×3, perl-base ×5, zlib1g) | 0 | 11 |
  | 1.14.4-vanilla  | 0 (distroless/static) | 0 | 0 |
  | 1.13.2-hardened | 11 (same base set) | 19 | 30 |
  | 1.13.2-vanilla  | 0 (distroless/static) | 19 | 19 |

  Reading: the official distroless base wins on OS packages (the same
  bookworm-slim will_not_fix set as nats/caddy — an argument for a
  distroless/static runtime for Go images). The 19 gobinary findings on the
  1.13 line are identical hardened vs vanilla: all are dependency CVEs pinned
  by the tag's go.sum (x/crypto ×9, x/net ×5, otel ×3, grpc, expr) — 1.14.4
  fixed every one by upgrading those deps (x/crypto 0.52.0, x/net 0.55.0 are
  exactly the "fixed" versions trivy reports). Zero stdlib findings on either
  line: we pin the release toolchain from `.go-version` for exact official
  parity, and both release toolchains are recent. If the 1.13 line ages
  without upstream releases, switching its builder to a newer patch toolchain
  (caddy-2.10 precedent) would trade stamp parity for stdlib CVE removal —
  not needed today.
- Sizes: hardened 159/160MB vs vanilla 77/78MB (bookworm-slim vs distroless;
  same delta class as other Go images).

## Results — 2026-07-04 (distroless runtime migration)

Runtime migrated debian:bookworm-slim → `gcr.io/distroless/static-debian13:nonroot`
`@sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c`.
Runtime-only change: the builder + `test` stages are untouched, so the shipped
binary is byte-identical and upstream/functional coverage is unchanged.

- Functional: hardened 18/18, vanilla 17 + 1 sanctioned skip — both versions
  (UDP+TCP DNS, file-plugin zone, endpoints, forward, lifecycle).
- **setcap gate (coredns key risk):** `cap_net_bind_service=ep` present on the
  copied `/coredns` (`getcap` on the tar-exported binary), and a uid-10001
  container started with `--sysctl net.ipv4.ip_unprivileged_port_start=1024`
  (Docker's default port-0 allowance disabled) binds and serves `.:53` on both
  versions — the security.capability xattr survived `COPY --from` into
  distroless. `docker top` UID column = 10001; container ExitCode 0.
- G4 filesystem triple present in the base: `/tmp`, `ca-certificates.crt`,
  `zoneinfo` (all 3 confirmed via `docker export | tar -tf`).
- Upstream quick (Class B): PASS both versions (`test` stage `FROM builder`).
- Trivy 0.50.0 HIGH/CRITICAL (2026-07-04 DB), before → after:

  | Image | OS pkgs was | OS pkgs now | gobinary | Total now |
  |---|---|---|---|---|
  | 1.14.4-hardened | 11 (bookworm-slim) | 0 (distroless/static) | 0 (unchanged) | 0 |
  | 1.13.2-hardened | 11 (bookworm-slim) | 0 (distroless/static) | 19 (unchanged) | 19 |
  | 1.14.4-vanilla  | 0 | 0 | 0 | 0 |
  | 1.13.2-vanilla  | 0 | 0 | 19 | 19 |

  The ~11-finding bookworm-slim base tax is eliminated (0 OS findings on both
  hardened images). The gobinary set is identical to pre-migration (diffed the
  exact VulnerabilityID lists): 0 on 1.14, and the same 19 go.sum-pinned dep
  CVEs on 1.13 (x/crypto ×9, x/net ×5, otel ×3, grpc, expr) — the builder stage
  that produces the binary is unchanged, so nothing gobinary-side can move.
- Sizes: hardened 159→77.5MB (1.14), 160→78.3MB (1.13) — now on par with the
  official distroless vanilla (77/78MB).
