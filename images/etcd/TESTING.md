# etcd Testing Guide

Tests are shared across versions; each version dir's Makefile targets them.

## Directory Layout

```
images/etcd/
  3.6/             # newer line (VERSION=3.6.13)
    Makefile
    BUILD.md       # exact reproducible build recipe (peeled-tag commit pin)
    image/         # Dockerfile (builder + test + runtime stages), Dockerfile.vanilla,
                   # passwd, group, patches/
                   # (passwd/group = uid-10001 overlay for the distroless runtime)
  3.5/             # maintenance line (VERSION=3.5.32)
  tests/           # shared pytest functional tests (17 tests; etcdctl exec +
                   # HTTP /health, /version and /v3 gRPC-gateway probes)
  upstream-tests/  # Class B runner: per-module go test in the hardened
                   # Dockerfile's test stage
```

## Quick Reference

From the repository root:

```bash
make -C images/etcd/3.6 build test           # build + functional (hardened)
make -C images/etcd/3.6 test-vanilla         # same suite vs official gcr.io image
make -C images/etcd/3.6 upstream-test-quick  # per-module go test subset, same checkout/toolchain
make -C images/etcd/3.6 upstream-test        # full unit pass, all modules (long; on-demand)
make -C images/etcd/3.6 compare              # trivy hardened vs vanilla
```

## Vanilla baseline (no Docker Hub library image)

There is no `library/etcd` on Docker Hub. The official images are published to
`gcr.io/etcd-development/etcd` (primary — used by
`Dockerfile.vanilla`) and mirrored at `quay.io/coreos/etcd`. The official image
copies prebuilt release binaries onto `gcr.io/distroless/static`
(debian12 base for 3.6.x, debian11 for 3.5.x; pinned by digest in the etcd
repo's release Dockerfile at each tag) and runs as USER 0.

## Upstream testing (Class B pattern + on-demand Class A suites)

etcd's e2e suite is A-embedded (`make test-e2e`
runs the real etcd binary via tests/e2e). That suite — and tests/integration —
is heavy (upstream shards it across CI jobs with retries, hours of wall time),
so the per-commit gate here is the Class B pattern instead:

1. **Same-stage suite:** the hardened `image/Dockerfile` has a `test` stage
   `FROM builder` — identical source checkout (peeled-tag commit verified),
   identical `GO_VERSION`, identical CGO setting — running the official
   per-module unit tests exactly the way upstream's `scripts/test.sh` unit pass
   does (`GOLANG_TEST_SHORT=true go test -short` per module; etcd is a
   multi-module repo with no go.work at these tags, so `./client/...` etc. are
   expressed as per-module runs). `upstream-tests/run.sh` drives it via
   `docker build --target test --no-cache-filter test`.
   - quick subset : `server=./etcdserver/...`,
     `client/v3=./...`, `client/pkg=./...` (+ `client/v2=./...` on 3.5, which
     still carries the deprecated module). Verified deterministic and
     offline at test runtime: unit tests only touch localhost/in-process
     fixtures (module downloads happen in earlier build layers).
   - full mode: upstream's whole unit-pass module set
     (api, pkg, client/*, server, etcdutl, etcdctl).
2. **Binary identity:** run.sh asserts the shipped image's `etcd --version`
   and `etcdctl version` equal the pinned tag; the Dockerfile builder stage
   additionally asserts `Git SHA:` equals the pinned commit's short hash.
3. **Shipped-artifact coverage:** the functional pytest layer (17 tests)
   exercises the actual shipped binaries.
4. **On-demand Class A suites:** `tests/e2e` (`make test-e2e`) and
   `tests/integration` (`make test-integration`) from the pinned checkout are
   the full-strength suites that drive the real binary; run them via upstream's
   own Makefile when needed, not per-commit.

## Functional test suite (tests/)

17 tests, all run against both hardened and vanilla (`--image`); the official
image is ground truth. Coverage: single-node startup + /health, /version and
binary-version identity vs the image tag, put/get/del roundtrip, prefix range,
watch fires on put (started at next revision — race-free), lease grant + TTL
expiry, member list, endpoint status (leader/dbSize), txn compare-and-swap via
the /v3 gRPC gateway (success and failure branches), snapshot save + etcdutl
snapshot status, persistence across restart on a named volume (graceful stop,
new container, same data-dir), shipped default CMD (localhost listeners,
default data dir under /var/lib/etcd), SIGTERM graceful shutdown (exit 0),
non-root uid (hardened-only, delta #1).

Conventions: random host ports everywhere (`ports={...: None}`), containers
named `sc-etcd-test-*`, no ETCDCTL_API env (v3 is the default in >= 3.5; the
v2 HTTP API no longer exists).

Because the vanilla base is distroless/static (no shell, no coreutils), every
exec-based assertion invokes only `etcd`/`etcdctl`/`etcdutl`; everything else
probes the mapped client port from outside.

## Known deltas vs the official image (sanctioned vanilla-parity exceptions)

1. **User:** official runs as USER 0; hardened runs as `etcd` (uid/gid 10001)
   via COPY'd `image/passwd`+`image/group` (the distroless base's `nonroot`
   65532 overwritten), with `/var/lib/etcd` (0700) and `/var/etcd` owned 10001.
   `test_runs_as_nonroot_uid` stays **hardened-only** (the official image runs
   as root by design, sanctioned skip). Because the hardened runtime is now
   distroless too (no `grep`/shell to read `/proc/1/status` via exec), the test
   asserts non-root via `Config.User == "10001:10001"` + the host process table
   (`docker top`, UID column not root/0), per the distroless-migration
   test-contract. The etcdctl/etcdutl exec-based tests are unchanged — argv[0]
   is a shipped binary, which distroless execs fine.
2. **HEALTHCHECK:** hardened previously shipped a bash `/dev/tcp` GET /health
   probe; it is now **removed** — distroless has no shell to run it, and the
   official distroless image ships none either. Readiness is proven by the
   functional suite probing the mapped client port externally.
3. **Base image:** hardened = **distroless static-debian13** (digest-pinned
   `gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31…d79c`), migrated
   from debian bookworm-slim; official = distroless/static (debian12 for 3.6,
   debian11 for 3.5). Same base family (see the dated distroless results
   section; current numbers: [wiki/results.md](../../wiki/results.md)).
4. **Binary provenance:** official ADDs prebuilt release binaries; hardened
   compiles the pinned tag with upstream's own build script. Same flags by
   construction (the release pipeline runs the same script).

## Results — 2026-07-04 (initial onboarding)

- Functional: 17/17 PASS hardened (3.6.13, 3.5.32); 16 PASS + 1 sanctioned
  skip (delta #1) vanilla (3.6.13, 3.5.32).
- Upstream quick (Class B, per-module `go test -short` at tag in the
  Dockerfile test stage): PASS both versions — 3.6.13: 30 package `ok` lines,
  0 FAIL (server/etcdserver, client/v3, client/pkg); 3.5.32: 32 package `ok`
  lines, 0 FAIL (+ client/v2). Shipped-binary version identity asserted
  (`etcd --version` / `etcdctl version` == tag).
- Trivy 0.50.0 HIGH/CRITICAL (expected inversion vs distroless officials — known
  base-image delta, not a hardening
  regression):
  - 3.6.13: hardened 23 (11 debian bookworm-slim base packages, will_not_fix
    class + 4 Go dependency CVEs × 3 binaries) vs vanilla 12 (0 OS + the same
    4 × 3 gobinary findings: CVE-2026-25681, CVE-2026-27136, CVE-2026-39821,
    CVE-2026-42502). Identical gobinary sets on both variants — the findings
    are pinned by the tag's go.sum, not introduced by our build.
  - 3.5.32: hardened 11 (all 11 = the same debian base set; zero findings in
    the shipped binaries) vs vanilla 0.
  - The +11 debian base delta is the same set seen on nats/caddy/valkey; the
    planned follow-up (distroless/static or scratch runtime for
    static Go binaries) applies squarely to etcd — all three shipped binaries
    are static.
- Image size: hardened 173MB (3.6.13) / 175MB (3.5.32) vs vanilla 63.9MB /
  65.9MB (distroless + prebuilt binaries).
- Benchmarks: not applicable (DB-class precedent:
  postgresql/mariadb/valkey). Ecosystem tool if added later: upstream's own
  `tools/benchmark` (built via `make tools`).

## Results — 2026-07-04 (distroless-static runtime migration)

Runtime base swapped `debian:bookworm-slim` → digest-pinned
`gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31…d79c` (per
the `distroless-migration` skill). uid 10001 via COPY'd
passwd/group; the writable data dirs `/var/lib/etcd` (mode 0700) + legacy
`/var/etcd` are empty builder skeletons COPY'd `--chown=10001:10001`; HEALTHCHECK
dropped (no shell); `test_runs_as_nonroot_uid` re-expressed for the hardened
variant as `Config.User` + `docker top` (still hardened-only — vanilla runs as
root). The builder + `test` stages are untouched, so the shipped binaries and
their gobinary findings are invariant by construction. No functional behavior
changed.

- Functional: hardened **17/17 PASS**, vanilla **16/16 PASS + 1 sanctioned
  skip** (non-root uid, delta #1) — both versions (3.6.13, 3.5.32). Includes
  persistence across restart on a named volume (proves the uid-10001 `/var/lib/
  etcd` skeleton lets named volumes be writable at 10001), `etcdctl snapshot
  save` + `etcdutl snapshot status` (shipped-binary execs to `/tmp`, which the
  base ships world-writable 1777), watch/lease/txn, and SIGTERM graceful exit 0.
- Upstream quick (Class B): PASS both versions — 3.6.13: 30 pkg `ok`, 0 FAIL
  (server/etcdserver, client/v3, client/pkg); 3.5.32: 32 pkg `ok`, 0 FAIL
  (+ client/v2). Shipped-binary `etcd --version` (Git SHA `b0f9ef1` on 3.6.13)
  and `etcdctl version` identity re-asserted on the distroless image.
  `upstream-tests/run.sh` unchanged.
- Filesystem (G4 tar-export triple): `/tmp`, `ca-certificates.crt`, and
  `/usr/share/zoneinfo/` all present on both hardened images; `/etc/passwd` =
  `etcd:x:10001:10001:etcd:/var/lib/etcd:/sbin/nologin`; `/var/lib/etcd` owned
  `10001:10001` mode `0700` (`drwx------`), `/var/etcd` `10001:10001` `0755`,
  parent `/var/lib` unchanged (root `0755`); `/usr/local/bin/{etcd,etcdctl,
  etcdutl}` present; no shell/apt/id/grep binaries; `Config.User=10001:10001`,
  `Config.Healthcheck=<nil>`, CMD `["/usr/local/bin/etcd"]`, WORKDIR
  `/var/lib/etcd` — all unchanged.
- Trivy 0.50.0 HIGH/CRITICAL (2026-07-04 DB), before → after the migration:

  | Image | OS pkgs | gobinary (etcd + etcdctl + etcdutl) | Total |
  |---|---|---|---|
  | 3.6.13-hardened | 11 → **0** | 4+4+4 → 4+4+4 (identical IDs) | 23 → **12** |
  | 3.5.32-hardened | 11 → **0** | 0+0+0 → 0+0+0 | 11 → **0** |

  The 11 bookworm-slim base OS findings are eliminated on both lines — hardened
  now matches the distroless official at 0 OS. The 3.6 line's 4+4+4 gobinary
  findings are the same VulnerabilityID set before → after (diffed)
  (CVE-2026-25681, CVE-2026-27136, CVE-2026-39821, CVE-2026-42502 — go.sum
  dependency CVEs, out of scope for a runtime-base swap), leaving hardened total
  12 = vanilla's 12. 3.5 ships zero gobinary findings → hardened total 0.
- Image size: 3.6.13 173 MB → **90.9 MB**; 3.5.32 175 MB → **93.4 MB** (−48%
  each). Both are now peer-for-peer with the distroless-based official vanilla
  (63.9 / 65.9 MB; the ~27 MB gap is the three-binary etcd/etcdctl/etcdutl set
  vs the official's leaner packaging), at 0 OS findings.
