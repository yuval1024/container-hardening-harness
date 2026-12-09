# NATS Server Testing Guide

Tests are shared across versions; each version dir's Makefile targets them.

## Directory Layout

```
images/nats/
  2.14/            # newer line (VERSION=2.14.3)
    Makefile
    BUILD.md       # exact reproducible build recipe (peeled-tag commit pin)
    image/         # Dockerfile (builder + test + runtime stages), Dockerfile.vanilla,
                   # nats-server.conf, patches/
  2.12/            # previous maintained line (VERSION=2.12.12)
  tests/           # shared pytest functional tests (15 tests, dependency-free
                   # NATS text-protocol client + HTTP monitoring)
  upstream-tests/  # Class B runner: go test in the hardened Dockerfile's test stage
```

## Quick Reference

From the repository root:

```bash
make -C images/nats/2.14 build test           # build + functional (hardened)
make -C images/nats/2.14 test-vanilla         # same suite vs official scratch image
make -C images/nats/2.14 upstream-test-quick  # go test subset, same checkout/toolchain
make -C images/nats/2.14 upstream-test        # FULL ./server/... suite (hours; on-demand)
make -C images/nats/2.14 compare              # trivy hardened vs vanilla
```

## Class B upstream testing (pattern definition)

nats-server's official suite is in-process Go tests — there is no mode that targets
an external binary. Strongest available evidence, implemented here:

1. **Same-stage suite:** the hardened `image/Dockerfile` has a `test` stage
   `FROM builder` — identical source checkout (peeled-tag commit verified),
   identical `GO_VERSION`, identical `CGO_ENABLED` — running
   `go test ./server/...`. `upstream-tests/run.sh` drives it via
   `docker build --target test`.
2. **Binary identity:** run.sh asserts the shipped image's `nats-server --version`
   equals the pinned tag.
3. **Shipped-artifact coverage:** the functional pytest layer (15 tests) exercises
   the actual shipped binary (pub/sub, request-reply, wildcards, max_payload,
   JetStream flag, config mount, monitoring endpoints, lame-duck shutdown).

Full-suite runs are on-demand with a flake budget (upstream itself shards
the suite across CI jobs with retries); the per-commit gate is the quick subset
(`TestConfigReload|TestOptions|TestAuth|TestJetStreamBasic|TestMonitor`).

## Known deltas vs the official image (sanctioned vanilla-parity exceptions)

- Official image is `FROM scratch` with the prebuilt release binary: no shell → no
  in-image HEALTHCHECK, no `exec`-based test assertions. Tests probe from outside;
  the "runs-as-nonroot via id" check is skipped on vanilla (no /usr/bin/id exists).
- Official default conf ships a sample cluster block; ours is single-node
  (port 4222 + http 8222 only).

## Results — 2026-12-08

Images built from the current Dockerfiles, whose runtime stage is
`gcr.io/distroless/static-debian13:nonroot` (digest-pinned), not the
`debian:bookworm-slim` runtime of the 2026-07-04 block below.

- Functional: 15 passed on 2.14.3-hardened and on 2.12.12-hardened.
- Image size (`docker images`): 18.4MB (2.14.3-hardened), 18.2MB (2.12.12-hardened).
- Not run on this date: vanilla, the upstream suite, Trivy.

## Results — 2026-07-04 (initial onboarding, bookworm-slim runtime)

These numbers describe the earlier image with a `debian:bookworm-slim` runtime.
The Trivy and size lines no longer describe the current Dockerfiles.

- Functional: 15/15 PASS on all four variants (2.14.3/2.12.12 × hardened/vanilla).
- Upstream quick (Class B, go test at tag in Dockerfile test stage): PASS both
  versions; shipped-binary version identity asserted (nats-server --version == tag).
- Trivy 0.50.0 HIGH/CRITICAL: hardened 11 vs vanilla 0 (both versions). All 11 findings are
  debian bookworm-slim base packages (will_not_fix class), zero from nats-server
  itself. KNOWN BASE-IMAGE DELTA, not a hardening regression: official image is FROM
  scratch (no OS packages at all). Follow-up: a
  distroless-static/scratch runtime for Go images (done since — see the block above).
- Image size: hardened 91MB (bookworm-slim) vs vanilla 18MB (scratch).
