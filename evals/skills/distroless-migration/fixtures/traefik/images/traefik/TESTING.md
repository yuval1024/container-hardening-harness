# Traefik Testing Guide

Tests are shared across versions; each version dir's Makefile targets them.

## Directory Layout

```
images/traefik/
  3.7/             # latest stable line (VERSION=3.7.6, codename langres)
    Makefile
    BUILD.md       # exact reproducible build recipe (pinned-tag commit)
    image/         # Dockerfile (source + webui + builder + test + runtime stages),
                   # Dockerfile.vanilla, entrypoint.sh (official semantics), patches/
  3.6/             # previous minor (VERSION=3.6.22, codename ramequin) — still
                   # co-patched upstream (3.6.22 and 3.7.6 released the same day)
  tests/           # shared pytest functional tests (21 tests, dependency-free:
                   # http.client + docker SDK; whoami backends on a private network)
  upstream-tests/  # Class B fallback runner: go test in the hardened Dockerfile's
                   # test stage + shipped-binary version-stamp assertion
```

## Quick Reference

```bash
cd 3.7 && make build && make test      # build + functional (hardened)
cd 3.7 && make test-vanilla            # same suite vs official alpine image
cd 3.7 && make upstream-test-quick     # go test pkg/config+muxer+middlewares/headers
cd 3.7 && make upstream-test           # FULL unit scope ./pkg/... ./cmd/... (long)
cd 3.7 && make compare                 # trivy hardened vs vanilla
```

Pytest flags: `-o "addopts="` (already baked into the Makefile
targets). All containers use random host ports and `sc-traefik-test-*` names;
whoami backends sit on a private docker network with ZERO host ports.

## Upstream suite: verified A-embedded, run as Class B (sanctioned fallback)

Traefik's upstream suite is **A-embedded**, and that classification is
correct: `integration/integration_test.go` (`cmdTraefik`) execs an external
binary at `../dist/linux/amd64/traefik`, which could be substituted with our
shipped binary. Verified at both tags. However, running that harness inside
one runner container is impractical:

- The harness drives **testcontainers-go against the host docker daemon**
  (fixtures spin up whoami/consul/etcd/k3s… containers) and reaches them by
  container IP — only routable from the **host network namespace**, not from
  a bridged runner container.
- The spawned traefik binds **fixed host ports** from the fixtures (e.g.
  `:8000`, `:8080`) — collides with services on a shared host and violates
  this repo's zero-fixed-host-ports rule.
- Upstream itself runs the suite as **12 parallel CI shards with a 90-minute
  timeout each** (`.github/workflows/test-integration.yaml`) on VM runners
  with host docker; k8s suites pull `rancher/k3s:v1.34.2-k3s1`.

Fallback:
the **Class-B test-stage pattern** (nats/caddy precedent):

1. **Same-stage suite:** the hardened `image/Dockerfile` has a `test` stage
   `FROM builder` — identical source checkout (pinned-tag commit verified),
   identical `GO_VERSION`, identical `CGO_ENABLED=0` — driven by
   `upstream-tests/run.sh` via `docker build --target test
   --no-cache-filter test`.
2. **Binary identity:** run.sh asserts the shipped image's `traefik version`
   reports `Version: <tag>` (stamped via ldflags
   `-X github.com/traefik/traefik/v3/pkg/version.Version`, the release
   mechanism verified in `.goreleaser.yml.tmpl` at the tag).
3. **Shipped-artifact coverage:** the functional pytest layer (21 tests)
   exercises the actual shipped binary end-to-end, including the routing
   datapath to real whoami backends (host rules, middlewares, load
   balancing) — a miniature of what the integration suite covers.

Quick mode = `go test ./pkg/config/... ./pkg/muxer/... ./pkg/middlewares/headers/...`
(static/dynamic config parsing, routing-rule muxers, headers middleware;
deterministic, no docker, no network; 8 packages, ~2 min including compile).
Full mode = upstream's own unit scope (`make test-unit`):
`go test ./pkg/... ./cmd/...` — long, on-demand/nightly.

## Known deltas vs the official image (sanctioned vanilla-parity exceptions)

1. **User/privilege model:** official image runs as **root**; ours runs as
   **uid 10001** (`traefik`) and relies on Docker's default
   `net.ipv4.ip_unprivileged_port_start=0` for :80. Gated test:
   `test_runs_as_nonroot_uid_10001` (skipped on vanilla). Ours also sets
   `WORKDIR /etc/traefik` (traefik-owned) so relative default paths (e.g.
   ACME `acme.json`) are writable; official uses `/` as root.
2. **Packaging:** official (traefik/traefik-library-image) copies the
   prebuilt release binary onto alpine 3.24; ours compiles the pinned-tag
   checkout (including the dashboard webui assets, built with the same
   node:24-alpine3.22 + corepack yarn pins upstream uses). Shipped binary
   sizes are identical to the byte count (180,138,168 B for 3.7.6;
   181,244,088 B for 3.6.22) — same toolchain, same flags.
3. **Base/runtime:** alpine 3.24 vs debian bookworm-slim. Both images share
   the same `/entrypoint.sh` semantics, `CMD ["traefik"]`, binary at
   `/usr/local/bin/traefik`, and `EXPOSE 80`.
4. **Healthcheck:** official image defines none; ours probes TCP :80
   (bash `/dev/tcp` on debian; busybox `nc` in Dockerfile.vanilla). Connect
   success only — traefik's default entrypoint answers 404 on `/`.

## Results — 2026-07-04 (initial onboarding)

- Functional: hardened 21/21 PASS, vanilla 20 PASS + 1 skip (sanctioned
  exception #1) — both versions (3.7.6, 3.6.22).
- Upstream quick (Class B fallback): PASS both versions — 8 packages `ok`
  (`pkg/config/{dynamic,kv,label,runtime,static}`, `pkg/muxer/{http,tcp}`,
  `pkg/middlewares/headers`), 0 FAIL; shipped-binary version identity
  asserted (`Version: 3.7.6` / `Version: 3.6.22`).
- Healthchecks: `healthy` on both hardened and vanilla default runs.
- Trivy HIGH/CRITICAL (2026-07-04 DB, `--scanners vuln`):

  | Image | OS packages | traefik gobinary | Total |
  |---|---|---|---|
  | 3.7.6-hardened  | 11 (debian 12.14) | 0 | 11 |
  | 3.7.6-vanilla   | 0 (alpine 3.24.1) | 0 | 0 |
  | 3.6.22-hardened | 11 (debian 12.14) | 0 | 11 |
  | 3.6.22-vanilla  | 0 (alpine 3.24.1) | 0 | 0 |

  Reading: the same picture as the other Go images (nats, caddy 2.11) —
  ZERO findings in the traefik binary itself on both variants; the hardened
  total is entirely the bookworm-slim will_not_fix base-package set, and the
  fresh-alpine official wins the base compare. This is the documented known
  base delta, NOT a hardening
  regression; the committed follow-up (distroless/static runtime for
  static Go binaries) applies to traefik verbatim.

- Sizes: hardened 264 MB (3.7.6) / 265 MB (3.6.22) vs vanilla 189 / 191 MB —
  the delta is exactly the debian-vs-alpine base; the binary is size-identical.
