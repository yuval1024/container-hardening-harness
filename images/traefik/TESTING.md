# Traefik Testing Guide

Tests are shared across versions; each version dir's Makefile targets them.

## Directory Layout

```
images/traefik/
  3.7/             # newer line (VERSION=3.7.6, codename langres)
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

From the repository root:

```bash
make -C images/traefik/3.7 build test           # build + functional (hardened)
make -C images/traefik/3.7 test-vanilla         # same suite vs official alpine image
make -C images/traefik/3.7 upstream-test-quick  # go test pkg/config+muxer+middlewares/headers
make -C images/traefik/3.7 upstream-test        # FULL unit scope ./pkg/... ./cmd/... (long)
make -C images/traefik/3.7 compare              # trivy hardened vs vanilla
```

Pytest flags: `-o "addopts="` (already baked into the Makefile
targets). All containers use random host ports and `sc-traefik-test-*` names;
whoami backends sit on a private docker network with zero host ports.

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
`go test ./pkg/... ./cmd/...` — long, on-demand.

## Running as non-root: port 80 and the unprivileged-port sysctl

The image declares `USER 10001:10001` and the `traefik` binary carries **no**
file capability. Without a configuration traefik opens its default entry point
on `:80`; uid 10001 can bind it only because Docker sets
`net.ipv4.ip_unprivileged_port_start=0` in a container's own network namespace.

Measured on 2026-12-09 with Docker 27.4.1 (kernel 5.15) on
`localhost/safecontainers/traefik:3.7.6-hardened` and `3.6.22-hardened`, container started
with `-P`, `GET /` sent from the host to the published port 80:

| Start options | Result |
|---------------|--------|
| none | starts, HTTP 404 (no router is configured) |
| `--cap-drop ALL --security-opt no-new-privileges` | starts, HTTP 404 |
| `--sysctl net.ipv4.ip_unprivileged_port_start=1024` | **does not start**: `listen tcp :80: bind: permission denied` |
| that sysctl plus `--cap-drop ALL --cap-add NET_BIND_SERVICE` | **does not start**: the same error |

Where the sysctl is 1024 (the Linux default outside Docker's network namespaces,
for example with `--network host`, and what the third row sets), adding
`NET_BIND_SERVICE` does not help: a non-root process gets a capability only from
a file capability, and this binary has none. Configure entry points on ports of
1024 or higher there (for example `--entrypoints.web.address=:8080`), or set the
sysctl to 0 for the container or pod. `--network host` and Kubernetes were not
tested; the sysctl row stands in for them.

## Known deltas vs the official image (sanctioned vanilla-parity exceptions)

1. **User/privilege model:** official image runs as **root**; ours runs as
   **uid 10001** (`traefik`, via our own `image/passwd`+`image/group` COPY'd
   over the distroless base's uid-65532 `nonroot`) and relies on Docker's
   default `net.ipv4.ip_unprivileged_port_start=0` for :80. Gated test:
   `test_runs_as_nonroot_uid_10001` (skipped on vanilla). On the hardened
   (distroless) image there is no `id`/shell to exec, so the test asserts
   `Config.User == "10001:10001"` and that `docker top` shows no root process
   (distroless test adaptation) instead of `exec_run(["id","-u"])`. Ours
   also sets `WORKDIR /etc/traefik` (traefik-owned skeleton COPY'd
   `--chown=10001:10001`) so relative default paths (e.g. ACME `acme.json`) are
   writable; official uses `/` as root.
2. **Packaging:** official (traefik/traefik-library-image) copies the
   prebuilt release binary onto alpine 3.24; ours compiles the pinned-tag
   checkout (including the dashboard webui assets, built with the same
   node:24-alpine3.22 + corepack yarn pins upstream uses). Shipped binary
   sizes are identical to the byte count (180,138,168 B for 3.7.6;
   181,244,088 B for 3.6.22) — same toolchain, same flags.
3. **Base/runtime:** alpine 3.24 vs **distroless static-debian13** (digest-pinned
   `sha256:dfadf314…a42d79c`; distroless-migrated from debian:bookworm-slim on
   2026-07-04). Both images serve the same binary at
   `/usr/local/bin/traefik`, keep `CMD ["traefik"]`, and `EXPOSE 80`. The
   ENTRYPOINT mechanism differs by necessity — see delta #5.
4. **Healthcheck:** official image defines none. The hardened (distroless) image
   defines **none either** — the previous parity probe was bash `/dev/tcp`, and
   distroless has no shell to run it (healthcheck-policy: bash `/dev/tcp` probe →
   remove). Tests probe :80 externally (TCP connect / HTTP). `Dockerfile.vanilla`
   still ships a busybox `nc` probe against the official alpine image.
5. **ENTRYPOINT (distroless sanctioned delta):** the official Docker Hub image
   and our former bookworm-slim image used `/entrypoint.sh` (a POSIX shell
   wrapper) as ENTRYPOINT. Distroless has **no shell**, so that file cannot
   exist; the hardened image uses the traefik binary directly:
   `ENTRYPOINT ["/usr/local/bin/traefik"]` (exec form), keeping `CMD ["traefik"]`.
   traefik's own CLI absorbs every command shape the wrapper forwarded, verified
   identical on hardened and vanilla: flags (`traefik --api.insecure …`),
   subcommands (`traefik version`), and — because the binary is invoked directly
   — a redundant leading `traefik` positional (`traefik traefik` / `traefik
   traefik version` behave exactly as `traefik` / `traefik version`). Net effect:
   default run, `command=["version"]` / `["--flag", …]` overrides, and the
   upstream `run.sh` `docker run <img> traefik version` version-identity check are
   all unchanged. The only dropped behaviour is the wrapper's "assume shell
   execution" fallback for a non-traefik first arg — unreachable on distroless
   (no shell) and untested. Gated by `test_entrypoint_forwards_subcommand`
   (hardened + vanilla).

## Results — 2026-07-04 (initial onboarding)

- Functional: hardened 21/21 PASS, vanilla 20 PASS + 1 skip (sanctioned
  exception #1) — both versions (3.7.6, 3.6.22).
- Upstream quick (Class B fallback): PASS both versions — 8 packages `ok`
  (`pkg/config/{dynamic,kv,label,runtime,static}`, `pkg/muxer/{http,tcp}`,
  `pkg/middlewares/headers`), 0 FAIL; shipped-binary version identity
  asserted (`Version: 3.7.6` / `Version: 3.6.22`).
- Healthchecks: `healthy` on both hardened and vanilla default runs.
- Trivy 0.50.0 HIGH/CRITICAL (2026-07-04 DB, `--scanners vuln`):

  | Image | OS packages | traefik gobinary | Total |
  |---|---|---|---|
  | 3.7.6-hardened  | 11 (debian 12.14) | 0 | 11 |
  | 3.7.6-vanilla   | 0 (alpine 3.24.1) | 0 | 0 |
  | 3.6.22-hardened | 11 (debian 12.14) | 0 | 11 |
  | 3.6.22-vanilla  | 0 (alpine 3.24.1) | 0 | 0 |

  Reading: the same picture as the other Go images (nats, caddy 2.11) —
  zero findings in the traefik binary itself on both variants; the hardened
  total is entirely the bookworm-slim will_not_fix base-package set, and the
  fresh-alpine official wins the base compare. This is the documented known
  base delta, not a hardening
  regression; the planned follow-up (distroless/static runtime for
  static Go binaries) applies to traefik verbatim.

- Sizes: hardened 264 MB (3.7.6) / 265 MB (3.6.22) vs vanilla 189 / 191 MB —
  the delta is exactly the debian-vs-alpine base; the binary is size-identical.

## Results — 2026-07-04 (distroless-static runtime migration)

Runtime migrated bookworm-slim → `gcr.io/distroless/static-debian13:nonroot`
(digest `sha256:dfadf314…a42d79c`). uid 10001 via COPY'd passwd/group;
`/etc/traefik` skeleton COPY'd `--chown=10001:10001`; `/entrypoint.sh` dropped
(direct binary ENTRYPOINT — Known deltas #5); HEALTHCHECK removed (#4). Vanilla
untouched.

- G4 filesystem triple-check (tar-export): `/tmp`, `/etc/ssl/certs/ca-certificates.crt`,
  `/usr/share/zoneinfo/` all present on both versions; no `/bin/sh`, `/bin/bash`,
  or `/usr/bin/id` in the image. `Config.User=10001:10001`, `Entrypoint=
  ["/usr/local/bin/traefik"]`, `Cmd=["traefik"]`, `Healthcheck=null` on both.
- Functional: hardened **21/21** on both versions (3.7.6, 3.6.22), including the
  whoami-backend routing suite on private networks (host rules, stripPrefix,
  headers, basicAuth, redirectRegex, round-robin load balancing, file-provider
  router listing). Vanilla parity **20 pass + 1 skip** (sanctioned exception #1)
  on both versions.
- Upstream quick (Class B, unchanged runner): PASS both versions — 8 packages
  `ok` (config/muxer/headers), shipped-binary version identity asserted via
  `docker run <img> traefik version` (`traefik traefik version` → `Version:
  3.7.6` / `3.6.22`, exit 0 — confirms the direct-ENTRYPOINT change does not
  break run.sh).
- Trivy 0.50.0 HIGH/CRITICAL (2026-07-04 DB, `--scanners vuln`): hardened **0** OS
  findings (debian 13.5) on both versions — down from 11 on bookworm-slim — and
  0 in the traefik gobinary. The base CVE tax is eliminated; hardened now beats
  the alpine vanilla on the base compare.
- Sizes: hardened **264 → 182 MB** (3.7.6) / **265 → 183 MB** (3.6.22) — now
  smaller than the 189/191 MB alpine vanilla. The ~180 MB traefik binary
  dominates; the ~82 MB drop is the bookworm-slim → static-debian13 base swap.

### Environmental note — inotify exhaustion on saturated hosts (not a regression)

During this migration's vanilla runs on a heavily loaded host (several hundred
concurrent containers),
the vanilla (root) file-provider tests failed with traefik logging
`Cannot start the provider *file.Provider error="error adding file watcher for
/etc/traefik: no space left on device"`. Root cause: `fs.inotify.max_user_watches`
is a **per-UID** limit, and root's pool (uid 0) was exhausted by the other
root-owned containers. The hardened image runs as **uid 10001** (a rare uid whose
inotify pool is empty) and passed **21/21 deterministically** throughout,
including under the exhausted root condition — i.e. the non-root migration is
strictly *more* robust here. Vanilla parity (20+1skip ×2) was reconfirmed after
temporarily raising `fs.inotify.max_user_watches` (host sysctl, reverted after
the run); this is a property of the saturated host, not of either image. If
a test host hits this, raise `fs.inotify.max_user_watches`/`max_user_instances` or reduce
concurrent-container pressure — do not change the images.
