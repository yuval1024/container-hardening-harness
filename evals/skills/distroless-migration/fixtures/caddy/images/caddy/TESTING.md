# Caddy Testing Guide

Tests are shared across versions; each version dir's Makefile targets them.

## Directory Layout

```
images/caddy/
  2.11/            # latest stable line (VERSION=2.11.4) — the only line upstream patches
    Makefile
    BUILD.md       # exact reproducible build recipe (peeled-tag commit pin)
    image/         # Dockerfile (builder + test + runtime stages), Dockerfile.vanilla,
                   # Caddyfile (shipped default), index.html, patches/
  2.10/            # previous minor (VERSION=2.10.2) — upstream no longer patches it
  tests/           # shared pytest functional tests (22 tests, dependency-free:
                   # urllib/http.client + docker SDK)
  upstream-tests/  # Class B runner: go test in the hardened Dockerfile's test stage
  benchmarks/      # ab (apache2-utils) on a private docker network, no host ports
```

## Quick Reference

```bash
cd 2.11 && make build && make test     # build + functional (hardened)
cd 2.11 && make test-vanilla           # same suite vs official alpine image
cd 2.11 && make upstream-test-quick    # go test ./caddyconfig/... in the test stage
cd 2.11 && make upstream-test          # FULL go test ./... (long; on-demand)
cd 2.11 && make benchmark              # ab benchmark (also: benchmark-vanilla)
cd 2.11 && make compare                # trivy hardened vs vanilla
```

## Upstream support reality (why 2.10 exists here)

Upstream only patches the NEWEST minor: when 2.11.0 shipped, the 2.10.x line
stopped receiving releases (2.10.2 is final). The official image repo
(caddyserver/caddy-docker) correspondingly contains only a `2.11/` directory;
`caddy:2.10.2` stays published on Docker Hub but is frozen as-built (alpine
3.22 base, binary compiled with the Go toolchain of its release day). Our
2.10 hardened image rebuilds that tag from source on a CURRENT base and
CURRENT Go toolchain — see the trivy numbers below for what that buys (and
what it cannot buy: dependency CVEs are pinned by the tag's go.sum).

## Class B upstream testing

Caddy's official suite is in-process Go tests — there is no mode that targets
an external binary (and the official image doesn't compile at all: it copies
the prebuilt goreleaser release binary onto alpine). Strongest available
evidence, implemented as in nats:

1. **Same-stage suite:** the hardened `image/Dockerfile` has a `test` stage
   `FROM builder` — identical source checkout (peeled-tag commit verified),
   identical `GO_VERSION`, identical `CGO_ENABLED=0` and build tags
   (`nobadger,nomysql,nopgx`) — driven by `upstream-tests/run.sh` via
   `docker build --target test --no-cache-filter test`.
2. **Binary identity:** run.sh asserts the shipped image's `caddy version`
   starts with the pinned tag (`v2.11.4 <commit> (<date>)`).
3. **Shipped-artifact coverage:** the functional pytest layer (22 tests)
   exercises the actual shipped binary (static serving, Caddyfile/JSON config,
   admin API, reverse proxy, gzip, redirects, env placeholders, signals).

Quick mode = `go test ./caddyconfig/...` (Caddyfile lexer/parser/formatter +
httpcaddyfile directives; deterministic, no listeners, no network, ~20s).
Full mode = `go test ./...`, which includes `./caddytest` integration tests
(in-process servers, local CA provisioning) — on-demand/nightly, not a
per-commit gate.

## Known deltas vs the official image (sanctioned vanilla-parity exceptions)

1. **User/privilege model:** official image runs as **root** with
   `setcap cap_net_bind_service` on the binary; ours runs as **uid 10001**
   (`caddy`) and relies on Docker's default
   `net.ipv4.ip_unprivileged_port_start=0`. Gated test:
   `test_runs_as_nonroot_uid_10001` (skipped on vanilla).
2. **Default page + admin default:** official serves the Caddy welcome page
   from `/usr/share/caddy` and leaves admin on `localhost:2019`
   (unreachable externally); ours serves `/var/www/html/index.html` and sets
   `admin off` + `persist_config off`. Externally observable behavior is
   identical (200 on `/`, :2019 unreachable), so shared tests assert only the
   common behavior; tests that need the admin API enable it via a mounted
   Caddyfile (`{ admin 0.0.0.0:2019 }`) — works on both variants.
3. **Packaging:** official = prebuilt goreleaser binary on alpine
   (`caddy version` → `v2.11.4 h1:<module checksum>`); ours = compiled from the
   verified tag checkout (`caddy version` → `v2.11.4 <commit> (<date>)`).
   Version tests compare only the first token.
4. Base/runtime: alpine 3.23 vs debian bookworm-slim; both are CMD-only
   (no ENTRYPOINT) with the same `caddy run --config /etc/caddy/Caddyfile
   --adapter caddyfile` command, same `XDG_CONFIG_HOME=/config` /
   `XDG_DATA_HOME=/data` conventions. Official also EXPOSEs 443/udp (HTTP/3);
   ours EXPOSEs 80 443 2019.

## Results — 2026-07-04 (initial onboarding)

- Functional: hardened 22/22 PASS, vanilla 21 PASS + 1 skip (sanctioned
  exception #1) — both versions (2.11.4, 2.10.2).
- Upstream quick (Class B): PASS both versions
  (`ok caddyconfig/caddyfile`, `ok caddyconfig/httpcaddyfile`); shipped-binary
  version identity asserted.
- Benchmark (ab -n 20000 -c 50 -k, identical mounted config, 2.11.4):
  hardened 88,936 req/s vs vanilla 88,576 req/s (+0.4% — parity, within noise).
- Trivy HIGH/CRITICAL (2026-07-04 DB):

  | Image | OS packages | caddy gobinary | Total |
  |---|---|---|---|
  | 2.11.4-hardened | 11 (debian 12.14; same will_not_fix base set as nats) | 0 | 11 |
  | 2.11.4-vanilla  | 0 (alpine 3.23.5) | 0 | 0 |
  | 2.10.2-hardened | 11 (debian 12.14) | 25 | 36 |
  | 2.10.2-vanilla  | 21 (alpine 3.22.3, frozen) | 32 | 53 |

  Reading: on the maintained line the alpine official wins on base packages
  (bookworm-slim's will_not_fix backlog; known Go-image delta — distroless/
  static runtime is the committed follow-up, NOT done here). On the
  EOL 2.10 line our rebuild wins overall (-32%): a current base beats the
  frozen alpine 3.22, and rebuilding with the current Go toolchain removes 7
  stdlib CVEs from the binary (32 → 25). The 25 remaining are Go *dependency*
  CVEs pinned by the tag's go.sum — no rebuild can fix those; that is what
  "upstream only patches the newest minor" costs.
