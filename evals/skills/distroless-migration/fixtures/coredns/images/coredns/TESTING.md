# CoreDNS Testing Guide

Tests are shared across versions; each version dir's Makefile targets them.

## Directory Layout

```
images/coredns/
  1.14/            # latest stable line (VERSION=1.14.4)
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

```bash
cd 1.14 && make build && make test     # build + functional (hardened)
cd 1.14 && make test-vanilla           # same suite vs official distroless image
cd 1.14 && make upstream-test-quick    # go test ./core/... ./plugin/file/...
cd 1.14 && make upstream-test          # FULL go test ./... (long; on-demand)
cd 1.14 && make compare                # trivy hardened vs vanilla
```

All host ports are random (docker-assigned); **53/udp AND 53/tcp are both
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
  zone) on a private docker network — answers and NXDOMAIN propagate. NOTE:
  forward TO must be an IP (container IP fetched at runtime), not a hostname.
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
deterministic:** passed twice per version, the second run inside the test-
stage image with `--network none` and `GOPROXY=off` (no module downloads, no
external DNS). Full mode = `go test ./...`, which includes `./test/`
integration and plugins that reach external endpoints — on-demand/nightly,
not a per-commit gate.

## Known deltas vs the official image (sanctioned vanilla-parity exceptions)

1. **User + exec surface:** official is distroless (`nonroot` = uid 65532, no
   shell, no coreutils); ours is bookworm-slim with user `coredns` (uid
   10001). Gated test: `test_runs_as_nonroot_uid_10001` (skipped on vanilla —
   distroless has no `id` binary and a different uid). Both images run
   non-root and both binaries carry `cap_net_bind_service=+ep` (we mirror the
   official Dockerfile's setcap; verified to survive BuildKit COPY --from).
2. **HEALTHCHECK:** ours probes TCP :53 via bash /dev/tcp; the official base
   has no shell → Dockerfile.vanilla defines none (tests probe from outside).
3. **Packaging:** official = prebuilt release binary; ours = compiled from the
   verified tag checkout with the same Makefile recipe and the same
   `.go-version` toolchain — `-version` output (version, go toolchain, short
   commit) is IDENTICAL on both variants, so no version-test relaxation is
   needed.
4. **Base:** debian bookworm-slim vs distroless/static-debian12 — see the
   trivy inversion below (known Go-image base delta;
   distroless/static runtime variant is the committed follow-up, NOT
   done here). Shape parity otherwise: ENTRYPOINT ["/coredns"], no CMD,
   binary at /coredns, WORKDIR /, EXPOSE 53 53/udp, SSL_CERT_FILE env.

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
- Trivy HIGH/CRITICAL (2026-07-04 DB):

  | Image | OS packages | coredns gobinary | Total |
  |---|---|---|---|
  | 1.14.4-hardened | 11 (debian 12.14; the known will_not_fix/fix_deferred base set: gzip, libacl1, ncurses ×3, perl-base ×5, zlib1g) | 0 | 11 |
  | 1.14.4-vanilla  | 0 (distroless/static) | 0 | 0 |
  | 1.13.2-hardened | 11 (same base set) | 19 | 30 |
  | 1.13.2-vanilla  | 0 (distroless/static) | 19 | 19 |

  Reading: the official distroless base wins on OS packages (the same
  bookworm-slim will_not_fix set as nats/caddy — more weight for a
  distroless/static runtime for Go images). The 19 gobinary findings on the
  1.13 line are IDENTICAL hardened vs vanilla: all are dependency CVEs pinned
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
