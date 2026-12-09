# Caddy Testing Guide

Tests are shared across versions; each version dir's Makefile targets them.

## Directory Layout

```
images/caddy/
  2.11/            # newer line (VERSION=2.11.4)
    Makefile
    BUILD.md       # exact reproducible build recipe (peeled-tag commit pin)
    image/         # Dockerfile (builder + test + runtime stages), Dockerfile.vanilla,
                   # Caddyfile (shipped default), index.html, passwd, group, patches/
                   # (passwd/group = uid-10001 overlay for the distroless runtime)
  2.10/            # previous minor (VERSION=2.10.2, the final 2.10 release)
  tests/           # shared pytest functional tests (22 tests, dependency-free:
                   # urllib/http.client + docker SDK)
  upstream-tests/  # Class B runner: go test in the hardened Dockerfile's test stage
  benchmarks/      # ab (apache2-utils) on a private docker network, no host ports
```

## Quick Reference

From the repository root:

```bash
make -C images/caddy/2.11 build test           # build + functional (hardened)
make -C images/caddy/2.11 test-vanilla         # same suite vs official alpine image
make -C images/caddy/2.11 upstream-test-quick  # go test ./caddyconfig/... in the test stage
make -C images/caddy/2.11 upstream-test        # FULL go test ./... (long; on-demand)
make -C images/caddy/2.11 benchmark            # ab benchmark (also: benchmark-vanilla)
make -C images/caddy/2.11 compare              # trivy hardened vs vanilla
```

## Upstream support reality (why 2.10 exists here)

Upstream only patches the newest minor: when 2.11.0 shipped, the 2.10.x line
stopped receiving releases (2.10.2 is final). The official image repo
(caddyserver/caddy-docker) correspondingly contains only a `2.11/` directory;
`caddy:2.10.2` stays published on Docker Hub but is frozen as-built (alpine
3.22 base, binary compiled with the Go toolchain of its release day). Our
2.10 hardened image rebuilds that tag from source on a current base and
current Go toolchain — see the trivy numbers below for what that buys (and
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
(in-process servers, local CA provisioning) — on-demand, not a
per-commit gate.

## Running as non-root: port 80 and the unprivileged-port sysctl

The image declares `USER 10001:10001` and the `caddy` binary carries **no** file
capability. The default Caddyfile listens on `:80`; uid 10001 can bind it only
because Docker sets `net.ipv4.ip_unprivileged_port_start=0` in a container's own
network namespace.

Measured on 2026-12-09 with Docker 27.4.1 (kernel 5.15) on
`localhost/safecontainers/caddy:2.11.4-hardened` and `2.10.2-hardened`, container started
with `-P`, `GET /` sent from the host to the published port 80:

| Start options | Result |
|---------------|--------|
| none | starts, HTTP 200 |
| `--cap-drop ALL --security-opt no-new-privileges` | starts, HTTP 200 |
| `--sysctl net.ipv4.ip_unprivileged_port_start=1024` | **does not start**: `listen tcp :80: bind: permission denied` |
| that sysctl plus `--cap-drop ALL --cap-add NET_BIND_SERVICE` | **does not start**: the same error |

Where the sysctl is 1024 (the Linux default outside Docker's network namespaces,
for example with `--network host`, and what the third row sets), adding
`NET_BIND_SERVICE` does not help: a non-root process gets a capability only from
a file capability, and this binary has none. Use a Caddyfile that listens on a
port of 1024 or higher there, or set the sysctl to 0 for the container or pod.
`--network host` and Kubernetes were not tested; the sysctl row stands in for
them.

## Known deltas vs the official image (sanctioned vanilla-parity exceptions)

1. **User/privilege model:** official image runs as **root** with
   `setcap cap_net_bind_service` on the binary; ours runs as **uid 10001**
   (`caddy`) and relies on Docker's default
   `net.ipv4.ip_unprivileged_port_start=0`. Gated test:
   `test_runs_as_nonroot_uid_10001` (skipped on vanilla). Since the hardened
   runtime is distroless (no `id`/shell), that test asserts non-root via the
   image's `Config.User == "10001:10001"` and the host process table
   (`docker top`, UID column not root), per the distroless-migration
   test-contract — not `exec_run(["id","-u"])`.
2. **Default page + admin default:** official serves the Caddy welcome page
   from `/usr/share/caddy` and leaves admin on `localhost:2019`
   (unreachable externally); ours serves `/var/www/html/index.html` and sets
   `admin off` + `persist_config off`. Externally observable behavior is
   identical (200 on `/`, :2019 unreachable), so shared tests assert only the
   common behavior; tests that need the admin API enable it via a mounted
   Caddyfile whose global block is `admin 0.0.0.0:2019` on its own line between
   `{` and `}` (a one-line `{ admin … }` block does not parse) — works on both
   variants. The admin API has no authentication; the tests publish it on a
   random host port for the life of one test container.
3. **Packaging:** official = prebuilt goreleaser binary on alpine
   (`caddy version` → `v2.11.4 h1:<module checksum>`); ours = compiled from the
   verified tag checkout (`caddy version` → `v2.11.4 <commit> (<date>)`).
   Version tests compare only the first token.
4. Base/runtime: alpine 3.23 vs **distroless static-debian13** (digest-pinned
   `gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31…d79c`); both are
   CMD-only (no ENTRYPOINT) with the same `caddy run --config
   /etc/caddy/Caddyfile --adapter caddyfile` command, same
   `XDG_CONFIG_HOME=/config` / `XDG_DATA_HOME=/data` conventions. Official also
   EXPOSEs 443/udp (HTTP/3); ours EXPOSEs 80 443 2019 per the current runtime
   spec.
5. **HEALTHCHECK removed:** the hardened image previously shipped a `bash`
   `/dev/tcp` HTTP probe; distroless has no shell so it was dropped (the
   official image ships no healthcheck either). Readiness/liveness is proven by
   the functional suite probing the mapped port externally
   (`wait_for_http` / `http_get`).

## Results — 2026-07-04 (initial onboarding)

- Functional: hardened 22/22 PASS, vanilla 21 PASS + 1 skip (sanctioned
  exception #1) — both versions (2.11.4, 2.10.2).
- Upstream quick (Class B): PASS both versions
  (`ok caddyconfig/caddyfile`, `ok caddyconfig/httpcaddyfile`); shipped-binary
  version identity asserted.
- Benchmark (ab -n 20000 -c 50 -k, identical mounted config, 2.11.4):
  hardened 88,936 req/s vs vanilla 88,576 req/s (+0.4% — parity, within noise).
- Trivy 0.50.0 HIGH/CRITICAL (2026-07-04 DB):

  | Image | OS packages | caddy gobinary | Total |
  |---|---|---|---|
  | 2.11.4-hardened | 11 (debian 12.14; same will_not_fix base set as nats) | 0 | 11 |
  | 2.11.4-vanilla  | 0 (alpine 3.23.5) | 0 | 0 |
  | 2.10.2-hardened | 11 (debian 12.14) | 25 | 36 |
  | 2.10.2-vanilla  | 21 (alpine 3.22.3, frozen) | 32 | 53 |

  Reading: on the maintained line the alpine official wins on base packages
  (bookworm-slim's will_not_fix backlog; known Go-image delta — distroless/
  static runtime is the planned follow-up, not done in this run). On the
  EOL 2.10 line our rebuild wins overall (-32%): a current base beats the
  frozen alpine 3.22, and rebuilding with the current Go toolchain removes 7
  stdlib CVEs from the binary (32 → 25). The 25 remaining are Go *dependency*
  CVEs pinned by the tag's go.sum — no rebuild can fix those; that is what
  "upstream only patches the newest minor" costs.

## Results — 2026-07-04 (distroless-static runtime migration)

Runtime base swapped `debian:bookworm-slim` → digest-pinned
`gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31…d79c` (per
the `distroless-migration` skill). uid 10001 via COPY'd passwd/group;
`/config`+`/data` writable XDG skeletons COPY'd `--chown` from the builder;
HEALTHCHECK dropped (no shell); `test_runs_as_nonroot_uid_10001` re-expressed as
`Config.User` + `docker top`. No functional/config behavior changed.

- Functional: hardened **22/22 PASS**, vanilla **21 PASS + 1 skip** (sanctioned
  exception #1) — both versions (2.11.4, 2.10.2).
- Upstream quick (Class B): PASS both versions (`ok caddyconfig/caddyfile`,
  `ok caddyconfig/httpcaddyfile`); shipped-binary version identity re-asserted
  on the distroless image (`v2.11.4 <commit>`, `v2.10.2 <commit>`).
- Filesystem (G4 tar-export triple): `/tmp`, `ca-certificates.crt`, and
  `/usr/share/zoneinfo/` all present on both hardened images; `/etc/passwd`
  = `caddy:x:10001:…`, `/config`+`/data` owned `10001:10001`, no shell/apt/id
  binaries, `Config.User=10001:10001`, `Config.Healthcheck=<nil>`. Base also
  ships `/etc/mime.types` (media-types), so `file_server` Content-Types are
  unchanged.
- Trivy 0.50.0 HIGH/CRITICAL (2026-07-04 DB), before → after the migration:

  | Image | OS pkgs | caddy gobinary | Total |
  |---|---|---|---|
  | 2.11.4-hardened | 11 → **0** | 0 → 0 | 11 → **0** |
  | 2.10.2-hardened | 11 → **0** | 25 → 25 | 36 → **25** |

  The 11 bookworm-slim base OS findings are eliminated on both lines; 2.11
  hardened now matches the alpine official at 0. The 2.10 gobinary 25 are
  go.sum-pinned dependency CVEs, untouched by (and out of scope for) a
  runtime-base swap.
- Image size: 2.11.4 132 MB → **50.4 MB**; 2.10.2 129 MB → **46.6 MB**.
