# curl Testing Guide

curl is the first NON-DAEMON image in SafeContainers: a CLI tool, not a
service. Tests are shared across versions; each version dir has its own
Makefile pointing at the shared `tests/` and `upstream-tests/`.

## Directory Layout

```
images/curl/
  8.21/            # curl 8.21.0 (latest upstream release line)
    Makefile       # VERSION=8.21.0
    BUILD.md       # exact reproducible build recipe
    image/         # Dockerfile, Dockerfile.vanilla, patches/
  8.20/            # curl 8.20.0 (previous release line)
    Makefile       # VERSION=8.20.0
    BUILD.md
    image/
  tests/           # shared pytest functional tests (container-exec based)
  upstream-tests/  # official runtests.pl suite runner (Class A — embedded)
```

## Quick Reference

From the repository root:

```bash
make -C images/curl/8.21 build test           # build + functional tests (hardened)
make -C images/curl/8.21 test-vanilla         # same suite against curlimages/curl
make -C images/curl/8.21 upstream-test-quick  # official tests 1-200 vs shipped binary
make -C images/curl/8.21 upstream-test        # full official suite
make -C images/curl/8.21 compare              # trivy hardened vs vanilla
```

## Non-daemon adaptations

The onboarding procedure (`.claude/skills/new-image/SKILL.md`) assumes a daemon.
Each daemon-shaped step was adapted:

1. **No default port / EXPOSE** — curl listens on nothing; the Dockerfiles have
   no `EXPOSE`.
2. **No HEALTHCHECK** (hardened and vanilla) — there is no long-running process
   to probe; a healthcheck on a CLI container is meaningless.
3. **No readiness check** — smoke = `curl --version` exits 0 (asserted inside
   the Dockerfile build and by the functional suite).
4. **No CMD** — `ENTRYPOINT ["curl"]`, so a bare `docker run` prints curl's
   "try 'curl --help'" hint and exits 2, matching the official image's
   effective behavior (asserted by a functional test on both variants).
5. **Container fixture** — instead of `ports={...}` + wait-for-port, the pytest
   fixture keeps the image alive via an entrypoint override
   (`sleep infinity`) and drives the shipped binary with `docker exec` on a
   private docker network (zero host ports).
6. **No benchmarks** — nothing to load-test as a service.
7. **Step 5 daemon test categories** (persistence, graceful shutdown, config
   reload) — N/A for a CLI tool; replaced with exit-code/flag semantics tests.

## Known deltas vs the official image (sanctioned vanilla-parity exceptions)

- **Base:** official `curlimages/curl` is built by the curl-container project
  on alpine (squashed single layer); ours is debian bookworm-slim
  (SafeContainers convention). Same upstream configure flags.
- **User:** official runs as `curl_user` (uid 100); we keep the name but use
  the SafeContainers convention uid 10001. Tests assert "non-root", not a uid.
- **Entrypoint:** official uses an `/entrypoint.sh` wrapper (prepends `curl`
  unless `$1` is a resolvable command — so `docker run curlimages/curl sh`
  drops into a shell); ours is a direct `ENTRYPOINT ["curl"]` .
  Behavior differs only for full-command overrides naming another program;
  all flag/URL invocations are identical. Functional tests are exec-based and
  unaffected.
- **CA bundle:** official downloads the Mozilla bundle to `/cacert.pem` and
  sets `CURL_CA_BUNDLE`; ours bakes debian's
  `/etc/ssl/certs/ca-certificates.crt` at configure time (ca-certificates
  package).
- **Shipped artifacts:** the official base layer also ships libcurl headers
  (`/usr/include/curl`) and dev symlinks; we ship only `curl` +
  `libcurl.so.4.*` (CLI image, not a build base).

## Functional tests (`tests/`)

Container-exec based, zero host ports, no external network. A private docker
network hosts two pinned nginx containers: a **backend** (http + https with a
per-session self-signed CA/cert whose SAN matches the backend's DNS name) and
a **proxy target** (answers any request — including absolute-URI proxy-form
requests — with a distinct marker). Covers: version-tag match, `-V` feature
parity, non-root, bare-run exit 2, GET, `-o` file write, `--fail`/404 exit 22
vs plain 404 exit 0, exit 6 on bad host, `-H`, POST `-d`, redirect with and
without `-L`, TLS verify-fail exit 60 / `-k` / `--cacert`, and `http_proxy`
env honored. The single external-net test (https://example.com) is
**skipped by default**; enable with `SC_CURL_EXTERNAL_NET=1`.

## Upstream suite (Class A — embedded)

`upstream-tests/Dockerfile.test` builds the matching source tree from the
SHA256-pinned release tarball with the same configure flags, builds the test
harness (`make -C tests`: sws/socksd/... servers, libtest helpers, test
certs), copies the shipped `curl` + `libcurl.so.4` out of the hardened image,
and runs `runtests.pl -c /usr/local/bin/curl-under-test` — the harness's
native external-binary mode (docs/runtests.md at the tag).

- Flags mirror upstream CI (`tests/Makefile.am` TEST_NF/TEST_CI): `-a -p`
  plus `~flaky ~timing-dependent` (run but ignore — upstream's own policy),
  `-n` (no valgrind), bounded `-j8`, `timeout` wrapped.
- **Quick mode** (`--quick`): test cases `1 to 200` — HTTP/FTP
  curl-tool tests.
- **Scope note:** `-c` overrides the curl *tool*; libtest/unit test programs
  are tree-built (same flags/toolchain by construction). This is the standard
  A-embedded tool-override shape (cf. nginx TEST_NGINX_BINARY).
- Runs as non-root `tester` (uid 1000), mirroring upstream CI.

### Upstream exclusions

| Exclusion | Reason |
|-----------|--------|
| `!SMB` | `smbserver.py` needs python `impacket` (upstream pins it in `tests/requirements.txt`); not installed in the runner |
| `~flaky`, `~timing-dependent` | upstream's own CI ignores these results (TEST_NF) |

In addition the harness auto-skips feature-gated tests: in the 1-200 range,
16 NTLM tests ("curl lacks NTLM support" — correct: upstream dropped NTLM
from default builds and the official image lacks it too) and 1 TrackMemory
test (debug-build-only).

## Results log

(appended per run)

## Results — 2026-07-04 (initial onboarding)

- Functional: **17 passed + 1 skipped (external-net, by design) on all four
  variants** (8.21.0-hardened, 8.21.0-vanilla, 8.20.0-hardened,
  8.20.0-vanilla).
- Upstream runtests.pl quick (tests 1-200, shipped binary via `-c`, Class
  A-embedded): **183/183 OK (100%) on both versions** (~16s at -j8);
  17 harness auto-skips (16 NTLM feature-gated, 1 TrackMemory debug-only).
- Trivy 0.50.0 HIGH/CRITICAL: 8.21.0-hardened **14** (all debian bookworm base
  os-pkgs — gzip, libacl1, libssh2-1 ×3, ncurses ×3, perl-base ×5, zlib1g;
  **0 findings in the shipped curl/libcurl**) vs 8.21.0-vanilla **0**
  (fresh alpine 3.24.1 — the known base-freshness delta, same pattern as
  nats/caddy; a distroless/trixie runtime is the follow-up);
  8.20.0-hardened **14** vs 8.20.0-vanilla **5** (alpine 3.23.4: libssh2 ×3,
  openssl ×2). Note: 3 of our 14 are debian's libssh2 1.10 (runtime dep);
  alpine ships fixed 1.11.x.
- Sizes: hardened 89.8MB (debian bookworm-slim), vanilla 23.8MB (squashed
  alpine single layer).
