# Redis Testing Guide

Tests are shared across all Redis versions. Each version has its own Makefile
that points to the shared `tests/`, `upstream-tests/` and `benchmarks/` dirs.

## Directory Layout

```
images/redis/
  7.4/             # VERSION=7.4.8
    Makefile
    BUILD.md       # build receipt
    image/         # Dockerfile, Dockerfile.vanilla
  7.2/             # VERSION=7.2.13 (same layout)
  tests/           # shared pytest functional tests (20 tests)
  upstream-tests/  # official Redis TCL test suite
  benchmarks/      # memtier_benchmark + redis-benchmark
```

## Quick Reference

```bash
cd images/redis/7.4            # or 7.2
make build                     # localhost/safecontainers/redis:7.4.8-hardened
make build-vanilla             # localhost/safecontainers/redis:7.4.8-vanilla
make test                      # 20 pytest functional tests (hardened)
make test-vanilla              # the same tests on the vanilla image
make upstream-test             # full upstream TCL suite
make upstream-test-quick       # 11 unit suites
make benchmark                 # memtier_benchmark + redis-benchmark
make scan                      # Trivy scan (HIGH/CRITICAL)
make compare                   # build both, scan both, show sizes
```

## Test Types

| Type | Location | What it tests | Connects to |
|------|----------|---------------|-------------|
| pytest functional | `tests/` | SET/GET/DEL, lists, hashes, sets, server info, AOF persistence, custom config | running container |
| upstream TCL | `upstream-tests/` | the official Redis test suite | its own servers, started from the shipped binary |
| memtier_benchmark | `benchmarks/` | throughput and latency percentiles under a mixed workload | running container |
| redis-benchmark | `benchmarks/` | per-command throughput | running container |

`benchmarks/run.sh` runs the server and the load generator on a private docker
network (no host port is published) and uses `redislabs/memtier_benchmark`
pinned by digest. It is a manual tool, not part of the test gates.

## How Upstream Tests Work

The upstream suite needs the Redis source tree. The test runner
(`upstream-tests/Dockerfile.test`):

1. clones the Redis repository at the tag that matches the image version and
   checks that the tag resolves to the commit pinned in `run.sh`,
2. links the binaries of the image under test into `src/`, where the suite
   expects them,
3. runs `tclsh tests/test_helper.tcl`, which starts and stops its own Redis
   instances from those binaries.

`--quick` runs 11 unit suites: `unit/auth`, `unit/protocol`, `unit/keyspace`,
`unit/scan`, `unit/type/{string,list,set,zset,hash}`, `unit/expire`,
`unit/pubsub`.

## Results — 2026-12-08

Images built from the current Dockerfiles (the tag's commit is now verified in
the build).

| Version | Functional (`make test`) | Upstream quick (`make upstream-test-quick`) |
|---------|--------------------------|---------------------------------------------|
| 7.4.8-hardened | 20 passed | All tests passed without errors (1136 `[ok]` lines) |
| 7.2.13-hardened | 20 passed | All tests passed without errors (1086 `[ok]` lines) |

Not run on this date: the vanilla images, the full upstream suite, the
benchmarks.
