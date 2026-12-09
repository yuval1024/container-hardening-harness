# Nginx Testing Guide

Tests are shared across all nginx versions and variants. Each version has its
own Makefile that points to the shared `tests/` and `upstream-tests/` dirs.

## Directory Layout

```
images/nginx/
  1.28/           # VERSION=1.28.3
    Makefile
    BUILD.md      # build receipt
    image/        # Dockerfile, Dockerfile.vanilla
  1.26/           # VERSION=1.26.3 (same layout)
  tests/          # shared pytest tests (9 tests)
  upstream-tests/ # runner for the official nginx-tests Perl suite
```

## Quick Reference

```bash
cd images/nginx/1.28         # or 1.26
make build                   # localhost/safecontainers/nginx:1.28.3-hardened
make build-vanilla           # localhost/safecontainers/nginx:1.28.3-vanilla
make test                    # 9 pytest functional tests (hardened)
make test-vanilla            # the same tests on the vanilla image
make upstream-test           # full nginx-tests suite
make upstream-test-quick     # http_variables.t proxy.t rewrite.t
make scan                    # Trivy scan (HIGH/CRITICAL)
make compare                 # build both, scan both, show sizes
```

Run against any image tag, from the repository root:

```bash
(cd images/nginx/tests && python3 -m pytest test_nginx_deep.py -v -o "addopts=" \
    --image localhost/safecontainers/nginx:1.28.3-hardened)
(cd images/nginx/upstream-tests && ./run.sh localhost/safecontainers/nginx:1.28.3-hardened proxy.t)
```

## Test Types

| Type | Location | What it tests |
|------|----------|---------------|
| pytest functional | `tests/` | HTTP 200 on `/`, `Server` header, 404, custom config mount, SIGHUP reload, SIGTERM shutdown, process uids, HEALTHCHECK command, port 80 without the unprivileged-port sysctl |
| upstream nginx-tests (Class A) | `upstream-tests/` | the official Perl suite (483 test files at the checkout used below): HTTP, proxy, SSL, stream, mail |
| Trivy scan | `make scan` | known HIGH/CRITICAL vulnerabilities in the image |

## How Upstream Tests Work

The upstream test runner does not connect to a running container:

1. `Dockerfile.test` copies `/usr/sbin/nginx` and `/etc/nginx/` out of the image
   under test into a debian:bookworm image with the Perl test dependencies.
2. `prove` runs the suite; each test writes its own `nginx.conf` into a temp
   dir and starts and stops its own nginx process.
3. The runner patches `Test::Nginx.pm` (umask 0000, temp dir mode 0777) because
   the tests start nginx as root inside the runner while the worker processes of
   this build run as uid 10001 and must be able to read the test files.

The suite (`https://github.com/nginx/nginx-tests`) has no release tags and
follows nginx mainline rather than the 1.26 or 1.28 branch. `run.sh` pins it to
commit `4637eacdafc18bc1e806e4b379dc2da748630b1b` (`NGINX_TESTS_COMMIT`), fetches
exactly that commit on first use and refuses to run on any other checkout.

`make upstream-test` exits non-zero while the failures listed below exist; no
expected-failure list is applied to this suite.

## Running as non-root

The image declares `USER 10001:10001`: the nginx master and its workers all run as uid 10001
and nothing runs as root. The binary carries the file capability
`cap_net_bind_service=+ep`, so it can bind ports below 1024.

Measured on 2026-12-08 with Docker 27.4.1 (kernel 5.15), container started with
`-P`, default port 80 probed from the host:

| Start options | Result |
|---------------|--------|
| none | starts, port 80 answers (HTTP 200) |
| `--security-opt no-new-privileges` | starts, port 80 answers |
| `--sysctl net.ipv4.ip_unprivileged_port_start=1024` | starts, port 80 answers (bound through the file capability) |
| that sysctl plus `--security-opt no-new-privileges` | starts, port 80 answers |
| `--cap-drop ALL --cap-add NET_BIND_SERVICE --security-opt no-new-privileges` | starts, port 80 answers |
| `--cap-drop ALL --security-opt no-new-privileges` | **does not start**: `exec /usr/sbin/nginx: operation not permitted` |

The last row is a property of file capabilities: the kernel refuses to execute a
binary whose file capability is missing from the container's bounding set. A
deployment that drops all capabilities must add `NET_BIND_SERVICE` back, also
when it only listens on a high port. The same holds for a Kubernetes pod
(`capabilities: drop: ["ALL"], add: ["NET_BIND_SERVICE"]`); this was derived from
the Docker runs above and not tested on a cluster.

## Sanctioned deviations (hardened vs vanilla)

The functional suite runs unchanged on both variants except for:

- `test_no_process_runs_as_root` is skipped on vanilla: the official image starts
  the nginx master as root and only the workers drop to the `nginx` user.
- The HEALTHCHECK differs: hardened uses bash `/dev/tcp` (no HTTP client in the
  image), vanilla uses `curl`, which the official image ships.
  `test_healthcheck_command_succeeds` runs whichever command the image defines.

## Results — 2026-12-08 (current Dockerfiles: non-root, no curl)

Images built from the current Dockerfiles: `USER 10001:10001`, file capability
on the binary, no `curl` in the runtime stage, bash `/dev/tcp` HEALTHCHECK.
nginx-tests at the pinned commit `4637eacdafc18bc1e806e4b379dc2da748630b1b`.

| Check | 1.28.3-hardened | 1.26.3-hardened |
|-------|-----------------|-----------------|
| `make test` | 9 passed | 9 passed |
| `make upstream-test` (483 test files) | 358 passed / 115 skipped / 10 failed, exit 2 | 341 passed / 136 skipped / 6 failed, exit 2 |
| subtests run | 5362 | 5073 |
| `docker inspect` health status after 40 s | healthy | healthy |
| process uids (`docker top`) | 10001 only | 10001 only |
| `dpkg-query -W 'libkrb5*' 'libgssapi*' curl 'libcurl*'` | no packages found | no packages found |
| `ldd /usr/sbin/nginx` | all libraries resolve | all libraries resolve |
| installed packages (before → after removing curl) | 104 → 89 | 104 → 89 |

- `make test-vanilla` (1.28.3): 8 passed, 1 skipped (the skip listed under
  "Sanctioned deviations").
- `make upstream-test-quick` (1.28.3; `http_variables.t proxy.t rewrite.t`):
  Files=3, Tests=64, Result: PASS.
- Failed test files, the same set as before the non-root change. On both
  versions: `dav.t` (subtests 18 and 29 of 30), `ssl_certificate.t`,
  `stream_ssl_certificate.t`, `proxy_ssl_certificate_vars.t`,
  `stream_proxy_ssl_certificate_vars.t`, `uwsgi_ssl_certificate_vars.t`.
  On 1.28.3 only (skipped on 1.26.3, which lacks the directive):
  `ssl_certificate_cache.t`, `stream_ssl_certificate_cache.t`,
  `proxy_ssl_certificate_cache.t`, `stream_proxy_ssl_certificate_cache.t`.
  All failures except `dav.t` are in tests that load TLS certificates through
  variables. Their cause has not been investigated; the vanilla image has not
  been run through this suite, so it is not known whether they are specific to
  this build or to the runner.
- Most frequent skip reasons on 1.28.3: no http_v3 (27 files), no
  `proxy_http_version 2` (14), FCGI Perl module not installed in the runner (13), no perl module (8),
  SCGI not installed (7), no sticky upstream (6).
- Not run on this date: 1.26.3 vanilla, Trivy.

## Results — 2026-12-08 (earlier the same day, before the non-root change)

Recorded on images whose master process ran as root and which shipped `curl`;
the source pin (SHA256 check) was already in place.

- Functional: 6 passed on 1.28.3-hardened, 1.26.3-hardened and 1.28.3-vanilla
  (the suite had 6 tests then).
- Upstream quick: Files=3, Tests=64, Result: PASS on both hardened versions.
- Upstream full suite: 1.28.3 → 358 passed / 115 skipped / 10 failed files;
  1.26.3 → 341 / 136 / 6. Same failed files as listed above.
