# HAProxy Testing Guide

## Directory Layout

```
images/haproxy/
  3.2/                    # VERSION=3.2.5
    Makefile
    BUILD.md              # build receipt
    image/Dockerfile      # hardened build
    image/Dockerfile.vanilla
    image/haproxy.cfg     # default config with stats frontend
  3.0/                    # VERSION=3.0.7 (same layout)
  tests/                  # shared pytest functional tests
    conftest.py
    test_haproxy_deep.py  # 18 tests
  upstream-tests/         # official reg-tests, run with VTest2
    Dockerfile.test
    run.sh
    entrypoint.sh
  TESTING.md              # this file
```

## Quick Reference

```bash
cd images/haproxy/3.2      # or 3.0
make build                 # build the hardened image
make build-vanilla         # build the vanilla baseline
make test                  # 18 pytest functional tests (hardened)
make test-vanilla          # the same tests on the vanilla image
make upstream-test         # full reg-tests suite
make upstream-test-quick   # reg-tests/http-rules, checks and connection only
make scan                  # Trivy scan (HIGH/CRITICAL)
make compare               # build both, scan both, show sizes
```

## Test Types

| Type | Where | What it covers |
|------|-------|----------------|
| pytest functional | `tests/` | stats page, `/healthz`, version and feature output, config check, custom config mount, master-worker mode, process uids, HEALTHCHECK command, port 80 without the unprivileged-port sysctl, graceful shutdown, HTTP frontend |
| reg-tests (Class A) | `upstream-tests/` | upstream's protocol and feature regression suite, run against the shipped binary |
| Trivy scan | `make scan` | known HIGH/CRITICAL vulnerabilities in the image |

## How Upstream Tests Work

1. `Dockerfile.test` copies the `haproxy` binary out of the image under test.
2. It builds VTest2 from source at a pinned commit (`VTEST2_COMMIT` in
   `Dockerfile.test`, cloned from `code.vinyl-cache.org`).
3. It clones the haproxy source at the matching `v<version>` tag from the
   per-branch repository on `git.haproxy.org`, for the `reg-tests/` directory.
4. `entrypoint.sh` runs `make reg-tests` with `HAPROXY_PROGRAM` pointing at the
   shipped binary. VTest2 starts its own haproxy instances for each test.

The runner prints a summary line (`N tests failed, N tests skipped, N tests
passed`) and its exit status follows the suite:

- 0 when no test failed, or when every failed test is listed for the branch in
  `upstream-tests/expected-failures.txt`;
- non-zero when a test outside that list failed, when the suite printed no
  summary line, or when the image version has no pinned source commit in `run.sh`.

`expected-failures.txt` lists three tests for the 3.0 branch and none
for 3.2. The reg-test sources are cloned over plain http from `git.haproxy.org`;
`Dockerfile.test` checks that the tag resolves to the commit pinned in `run.sh`.

## Build Features

Both versions are built with OpenSSL, PCRE2, Lua 5.4, zlib and threads
(`USE_OPENSSL=1 USE_PCRE2=1 USE_ZLIB=1 USE_LUA=1 USE_THREAD=1`). Compiler flags
are upstream's Makefile defaults. Neither build has QUIC, the built-in
Prometheus exporter or PCRE2 JIT. The differences from the official image's
build options are listed in each version's `BUILD.md`.

## Running as non-root

The image declares `USER 10001:10001`: the haproxy master and its worker all run as uid 10001
and nothing runs as root. The binary carries the file capability
`cap_net_bind_service=+ep`, so it can bind ports below 1024.

Measured on 2026-12-08 with Docker 27.4.1 (kernel 5.15), container started with
`-P`, default port 80 probed from the host:

| Start options | Result |
|---------------|--------|
| none | starts, port 80 answers (HTTP 503 from the default config, whose backend is not running) |
| `--security-opt no-new-privileges` | starts, port 80 answers |
| `--sysctl net.ipv4.ip_unprivileged_port_start=1024` | starts, port 80 answers (bound through the file capability) |
| that sysctl plus `--security-opt no-new-privileges` | starts, port 80 answers |
| `--cap-drop ALL --cap-add NET_BIND_SERVICE --security-opt no-new-privileges` | starts, port 80 answers |
| `--cap-drop ALL --security-opt no-new-privileges` | **does not start**: `exec /usr/local/sbin/haproxy: operation not permitted` |

The last row is a property of file capabilities: the kernel refuses to execute a
binary whose file capability is missing from the container's bounding set. A
deployment that drops all capabilities must add `NET_BIND_SERVICE` back, also
when it only listens on a high port. The same holds for a Kubernetes pod
(`capabilities: drop: ["ALL"], add: ["NET_BIND_SERVICE"]`); this was derived from
the Docker runs above and not tested on a cluster.

## Sanctioned deviations (hardened vs vanilla)

The functional suite runs on both variants with these differences:

- The official image ships no config file, so vanilla runs mount this repo's
  default `haproxy.cfg`.
- `test_master_worker_mode` is skipped on vanilla: the official default command is
  `haproxy -f <cfg>`, without `-W`.
- `test_binds_port_80_without_unprivileged_port_sysctl` is skipped on vanilla: the
  official image runs as a non-root user without a file capability.
- `test_healthcheck_command_succeeds` is skipped on vanilla: the official image
  defines no HEALTHCHECK.
- `test_runs_as_nonroot` requires "no process runs as root" on both variants and
  uid 10001 on hardened only (the official image uses uid 99).

Readiness is probed from the host through the published stats port; no test
runs `curl` inside the container.

## Results — 2026-12-08 (current Dockerfiles: non-root, no curl)

Images built from the current Dockerfiles: `USER 10001:10001`, file capability
on the binary, no `curl` in the runtime stage, bash `/dev/tcp` HEALTHCHECK.

| Check | 3.2.5-hardened | 3.0.7-hardened |
|-------|----------------|----------------|
| `make test` | 18 passed | 18 passed |
| `make upstream-test` (full reg-tests) | 215 passed / 1 skipped / 0 failed, exit 0 | 205 passed / 1 skipped / 3 failed, all three on the expected-failure list, exit 0 |
| `docker inspect` health status after 40 s | healthy | healthy |
| process uids (`docker top`) | 10001 only | 10001 only |
| `dpkg-query -W 'libkrb5*' 'libgssapi*' curl 'libcurl*'` | no packages found | no packages found |
| `ldd /usr/local/sbin/haproxy` | all libraries resolve | all libraries resolve |
| installed packages (before → after removing curl) | 105 → 90 | 105 → 90 |

- `make test-vanilla` (3.2.5): 15 passed, 3 skipped (the three skips listed under
  "Sanctioned deviations"). Before this date the vanilla run could not start: the
  official image ships no config and no `curl`, which the old readiness probe used.
- `make upstream-test-quick` (3.2.5): 58 passed / 0 skipped / 0 failed.
- The three expected failures on 3.0.7 are `reg-tests/ssl/ocsp_compat_check.vtc`,
  `reg-tests/lua/close_wait_lf.vtc` and `reg-tests/sample_fetches/cond_set_var.vtc`,
  the same three as on 2026-07-04. Their cause has not been investigated.
- Runner exit status: the 3.0.7 full run with an empty expected-failure list
  exits 1 and prints the three tests as "UNEXPECTED failure";
  `./run.sh localhost/safecontainers/haproxy:0.0.0-hardened` exits 1.
- Not run on this date: 3.0.7 vanilla, Trivy.

## Results — 2026-12-08 (earlier the same day, before the non-root change)

Recorded on images that still started as root and shipped `curl`; the source
pin (SHA256 check) was already in place.

- Functional: 16 passed on 3.2.5-hardened and on 3.0.7-hardened (the suite had
  16 tests then).
- Upstream reg-tests, full suite: 3.2.5 → 215 passed / 1 skipped / 0 failed;
  3.0.7 → 205 passed / 1 skipped / 3 failed (the three tests named above).
- Upstream quick mode after fixing `entrypoint.sh` to pass the directory list as
  `REG_TEST_FILES` (before the fix `--quick` ran the full suite): 3.2.5 → 58
  passed; 3.0.7 → 57 passed; no failures.

## Results — 2026-07-04 (runner moved to VTest2)

The runner was changed from VTest v1 to VTest2 at a pinned commit, python3,
libpcre2-dev and zlib1g-dev were added as build dependencies, and the haproxy
source is cloned from the per-branch repositories on `git.haproxy.org` (the
GitHub mirror has no stable-release tags).

- 3.2.5-hardened: 215 passed / 1 skipped / 0 failed
- 3.0.7-hardened: 205 passed / 1 skipped / 3 failed (the three tests named above)
