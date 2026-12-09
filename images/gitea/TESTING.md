# Gitea Image Testing

How the SafeContainers gitea images (1.26, 1.25) are tested, and the evidence
from the onboarding run (2026-07-04).

## Directory layout

```
images/gitea/
  1.26/                  # newer line
    Makefile             # build/test/scan targets (VERSION=1.26.4)
    BUILD.md             # exact reproducible build receipt
    image/
      Dockerfile         # source -> frontend -> git-builder -> builder -> (test) -> runtime
      Dockerfile.vanilla # thin wrapper around official gitea/gitea:<tag> (ROOT variant)
      docker-entrypoint.sh
      environment-to-ini # wrapper for `gitea config edit-ini` (official 1.26 shape)
      patches/           # empty (future use)
  1.25/                  # previous stable line (VERSION=1.25.5); env-to-ini is
                         # the compiled contrib tool, like the official 1.25 image
  tests/                 # pytest functional suite (15 tests, shared conftest)
  upstream-tests/        # Class-B runner: drives the Dockerfile `test` stage
  TESTING.md             # this file
```

## Quick reference

```bash
cd images/gitea/1.26          # or 1.25

make build                    # hardened image (commit-verified source build)
make build-vanilla            # official gitea/gitea:<tag> baseline wrapper
make test                     # 15 pytest functional tests vs hardened
make test-vanilla             # same 15 tests vs vanilla (parity gate)
make upstream-test-quick      # upstream go test quick subset 
make upstream-test            # upstream unit scope (`make test-backend`; long)
make compare                  # trivy H/C + size comparison
```

Pytest flags used by the Makefile: `-o "addopts="`.

## Variant semantics (IMPORTANT)

This repo pins the **unsuffixed official tag `gitea/gitea:<version>` =
root variant** as the vanilla baseline: alpine + s6-svscan as PID 1 (root)
supervising sshd and su-exec'd gitea (user `git`, uid 1000). Upstream also
publishes a `-rootless` variant; it is not the baseline here.

The hardened image intentionally has no s6/sshd/su-exec: gitea runs directly
as PID 1, uid 10001. Both variants honor the same first-run env config
(`INSTALL_LOCK=true` + `GITEA__SECTION__KEY` vars) — verified against the
official image before any test was written.

## Test layers

### 1. Upstream tests (Class B — in-process go test)

Gitea's own suites run the server **in-process** (`make test-backend` unit
scope; `make test-sqlite` integration suite compiles the server from library
code) — there is no official harness that drives an external gitea binary.
Per the Class-B pattern the upstream suite runs in the `test` stage of the
hardened Dockerfile: same commit-verified checkout, same toolchain, same
TAGS, and the **same pinned from-source git** as the shipped runtime.
`upstream-tests/run.sh` additionally asserts the shipped binary's version
stamp and build-tags list.

Quick subset : `go test ./modules/setting/... ./modules/git/...`
- modules/setting: config-system unit tests
- modules/git: drives the real git binary — the exact git build the runtime
  image ships (copied from the same `git-builder` stage)

Verified **offline-deterministic** on both versions: rerun inside the built
test-stage image with `--network none` + `GOPROXY=off` — all packages `ok`
(`go mod download` in the builder pre-fetches test-only deps; the
`docker build --network=none` trick does not work — network mode is part of
BuildKit's cache key).

Test-stage requirements:
- must run as a **non-root user that owns /src** — gitea refuses to load
  settings as root (`mustNotRunAsRoot`), and gitcmd tests trip git's
  "dubious ownership" check otherwise (gitea spawns git with
  `GIT_CONFIG_NOSYSTEM=1`, so a safe.directory config cannot exempt it);
- the stage must run under **bash** (`SHELL ["/bin/bash","-c"]`) — bookworm's
  /bin/sh is dash, which has no `set -o pipefail`, and without pipefail the
  `| tee` masks go test failures.

On-demand (documented, not wired as gates):
- `make upstream-test` → upstream unit scope (`make test-backend`, all
  packages minus models/migrations + tests/integration); long.
- full integration suite: `make test-sqlite` in a checkout at the tag
  (tests/integration with a real sqlite-backed server in-process); very long,
  run upstream as multiple CI shards.

### 2. Pytest functional tests (15, identical set on hardened AND vanilla)

`tests/test_gitea_deep.py` — all 15 run on all four images, **zero skips**
(per-variant asserts instead of skips where the variants legitimately differ):

1. first-run with `INSTALL_LOCK=true` + env auto-config (no install wizard)
2. web UI `/` returns 200 with Gitea content
3. `/api/healthz` returns 200 "pass"
4. `/api/v1/version` matches the image tag version
5. `gitea --version` CLI matches tag + build tags include sqlite
6. `GITEA__server__HTTP_PORT` env override moves the listener
7. `gitea admin user create` via docker exec (as the per-variant server user)
8. repo create via REST API (+ GET back)
9. git clone over http from a helper container (private network)
10. git push over http + pushed content verified via API
11. SHA-256 object-format repo create + clone (capability-parity test — see
    "Known deltas" #4)
12. private-repo clone with bad credentials is rejected
13. persistence across full container replacement with a named volume on /data
14. SIGTERM graceful shutdown (exit code 0, well inside timeout)
15. server process identity (per-variant: hardened gitea PID 1 uid 10001;
    vanilla s6-svscan PID 1 root + gitea uid 1000)

Conventions: random host ports only; containers named `sc-gitea-test-*`;
git traffic runs on a private docker network from the pinned helper image
`alpine/git:v2.47.2`; every cleanup removes anonymous volumes
(`remove(v=True)` — both images declare `VOLUME /data`).

CLI execs run as the per-variant server user (`git` on vanilla — the root
image's `gitea` wrapper does not su-exec, and running the CLI as root would
create root-owned sqlite WAL files the git-owned server can't write).

### 3. Benchmarks

Not wired — no single ecosystem-standard load tool for
a git forge. `git clone --mirror` timing against both variants is the obvious
candidate if added later.

## Known deltas (sanctioned exceptions)

1. **Process model**: official root variant runs s6-svscan as PID 1 (root)
   with sshd and su-exec'd gitea (uid 1000). Hardened runs gitea directly as
   PID 1, uid 10001, no s6/su-exec. Test 15 asserts each variant's expected
   identity instead of skipping.
2. **No sshd / SSH disabled by default**: hardened ships no openssh and
   EXPOSEs 3000 only (official EXPOSEs 22 3000). The entrypoint's app.ini
   template defaults `DISABLE_SSH=true` (official defaults false). Override:
   `DISABLE_SSH=false` + `GITEA__server__START_SSH_SERVER=true` (gitea's
   builtin SSH server, runs as uid 10001).
3. **HEALTHCHECK added on both wrappers**: upstream deliberately defines none
   (hint `HEALTH-CHECK-ENDPOINT`: "no clear definition of health"); we add a
   neutral TCP-connect probe on the configured HTTP port to both hardened and
   vanilla wrapper (bash `/dev/tcp`; the official base ships bash). Verified
   `healthy` on all four images.
4. **git ships from source, pinned to the official image's version**:
   bookworm's git 2.39 would silently disable SHA-256 repository support
   (gitea feature-gates on git >= 2.42, `modules/git/git.go`) and drag in the
   perl stack. The hardened image builds git 2.52.0 (1.26) / 2.49.1 (1.25)
   from SHA256-verified kernel.org tarballs — the same versions the official
   alpine images ship — with NO_PERL/NO_TCLTK/NO_GETTEXT/NO_EXPAT/NO_PYTHON
   (https remote helper kept via libcurl for mirrors/migrations). Test 11
   proves the parity.
5. **Missing optional tooling vs official**: no gnupg (commit-signing
   verification display), no sqlite CLI (driver is compiled into gitea), no
   curl/gettext/linux-pam. Core forge functionality is unaffected (tests 1-15).
6. **Config bootstrap**: hardened renders the same app.ini template with bash
   defaults instead of gettext envsubst, then applies `GITEA__*` env via
   environment-to-ini on every start — the same key set and the
   same official semantics (SECRET_KEY implies INSTALL_LOCK, etc.).

## Results (2026-07-04 onboarding run)

- Build: hardened x2 green with all in-Dockerfile assertions firing
  (peeled-tag commit check; `gitea --version` == tag; build-tags list;
  `git --version` == pin; git-remote-https ldd clean). Vanilla x2 green.
- Binary stamp parity: hardened 1.26.4 stamps
  `gitea version 1.26.4 built with go1.26.4-X:jsonv2 : bindata, timetzdata,
  sqlite, sqlite_unlock_notify` — identical to the official binary (incl. the
  GOEXPERIMENT=jsonv2 suffix; the repo Makefile exports it). 1.25.5 differs
  only in the GNU Make version cosmetic (`GNU Make 4.3` vs `4.4.1`), go
  toolchain identical (go1.25.8).
- Functional: 15/15 on all four images (hardened + vanilla, both versions),
  zero skips.
- Upstream quick gate: exit 0 on both versions (8 pkgs ok on 1.26, 7 on 1.25
  — modules/git/pipeline exists only in 1.26); offline rerun (`--network
  none`, `GOPROXY=off`) all ok on both.
- Healthcheck: `healthy` reached on all four images.

### Trivy 0.50.0 HIGH/CRITICAL (2026-07-04)

| Image | os-pkgs | gobinary | total | size |
|---|---|---|---|---|
| gitea:1.26.4-hardened | 17 (debian 12.14) | 0 | **17** | 310MB |
| gitea:1.26.4-vanilla  | 3 (alpine 3.23.4) | 0 | **3**  | 173MB |
| gitea:1.25.5-hardened | 17 (debian 12.14) | 26 | **43** | 320MB |
| gitea:1.25.5-vanilla  | 24 (alpine 3.22.3) | 26 | **50** | 181MB |

Reading:
- **gobinary counts are identical hardened vs vanilla at both tags** (1.26.4:
  0; 1.25.5: 17 in gitea + 9 in environment-to-ini, all go.sum-pinned
  dependency CVEs fixed upstream by 1.26) — our build introduces nothing.
- The os-pkgs delta is the known **base-freshness pattern** (the runtime base
  decides the outcome): fresh-alpine officials beat bookworm-slim's
  will_not_fix backlog on the latest line (3 vs 17), while on the older line
  the aging alpine 3.22 flips it (**hardened 43 beats vanilla 50**).
- Building git from source instead of `apt install git` cut the hardened base
  set from 35 to 17 (perl stack, libexpat, libcurl3-gnutls chain gone); the
  remaining 17 = the usual bookworm base set + libcurl4/libssh2/libldap
  pulled by git's https remote helper.

## Support reality

- Upstream actively patches the latest two minors (1.26.x, 1.25.x); both tags
  here were the newest patch of each line at onboarding time.

