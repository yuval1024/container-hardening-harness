# Build and test an image

A walkthrough on one image, nats 2.14. Every command runs from the repository root. The
outputs shown are real, trimmed, from a run on 2026-12-08 (Docker 27.4.1, GNU Make 4.3,
Python 3.10, pytest 8.4). The same steps work for every version directory; replace
`images/nats/2.14` with another one.

## Prerequisites

| Tool | Used by |
|---|---|
| Docker with BuildKit, GNU Make | every step |
| Python 3 with `pytest` and the Docker SDK | `test`, `test-vanilla` |
| Trivy | `scan`, `compare`, `tools/cve_compare.py` |
| Network access to GitHub and Docker Hub | `build` (source clone), `build-vanilla` (pull) |

```bash
python3 -m pip install -r requirements-dev.txt
make -C images/nats/2.14 help
```

Use a current Trivy release: old releases miss whole classes of findings
([cve-comparison.md](../how-it-works/cve-comparison.md#scanner-blind-spots)).

## 1. Build the hardened image

```bash
make -C images/nats/2.14 build
```

```
docker build --build-arg VERSION=2.14.3 -t localhost/safecontainers/nats:2.14.3-hardened image/
...
#19 naming to localhost/safecontainers/nats:2.14.3-hardened done
```

The builder stage clones tag `v2.14.3`, checks the commit hash, compiles, and asserts the
binary is static. A fully cached rebuild took 19 seconds; a first build also downloads
the Go image and the modules.

## 2. Run the functional suite

```bash
make -C images/nats/2.14 test
```

```
collected 15 items
test_nats_deep.py::TestMonitoring::test_healthz_ok PASSED                [  6%]
...
test_nats_deep.py::TestLifecycle::test_restart_keeps_serving PASSED      [100%]
============================= 15 passed in 15.52s ==============================
```

`test` does not build. If the image is missing, run step 1 first.

## 3. Run the same suite on the official image

```bash
make -C images/nats/2.14 test-vanilla
```

This builds `localhost/safecontainers/nats:2.14.3-vanilla` (a pull of `nats:2.14.3` plus labels)
and runs the same 15 tests against it; the run ended with `15 passed in 16.14s`. Both
runs must pass. See [testing.md](../how-it-works/testing.md) for what it means when
they differ.

## 4. Run the quick upstream suite

```bash
make -C images/nats/2.14 upstream-test-quick
```

```
=== SafeContainers NATS Upstream Tests (Class B) ===
Version: 2.14.3 | Mode: quick | Image dir: .../images/nats/2.14/image
...
#12 82.06 ok  	github.com/nats-io/nats-server/v2/server	58.721s
...
shipped: nats-server: v2.14.3 (expected: nats-server: v2.14.3)
=== go test exit: 0 ===
```

This took 1 minute 28 seconds with the builder stage cached. It builds the Dockerfile's
`test` stage, which runs a subset of upstream's `go test ./server/...`, and leaves an
image `localhost/safecontainers/nats-upstream-test:2.14.3` (776 MB) and a log under
`images/nats/upstream-tests/results/`. `upstream-test` runs the whole suite.

## 5. Scan

```bash
make -C images/nats/2.14 scan
```

With Trivy 0.77.0 and the database of 2026-12-08, on the image built on 2026-12-09 (Go 1.26):

```
│ localhost/safecontainers/nats:2.14.3-hardened (debian 13.5) │  debian  │        0        │    -    │
│ usr/local/bin/nats-server                         │ gobinary │        2        │    -    │
...
Total: 2 (HIGH: 2, CRITICAL: 0)
```

The first row is the base image's packages, the second the Go modules compiled into the
binary. The counts are a snapshot: they change when the vulnerability database changes.
`make -C images/nats/2.14 scan-vanilla` scans the official image the same way.

## 6. Compare with the official image

```bash
make -C images/nats/2.14 compare
```

builds both images, prints both scans in full and then both sizes. It exits non-zero
when a scan cannot run; the number of findings does not change its exit status. For a
table that can be kept, use the comparison tool,
`python3 tools/cve_compare.py --out /tmp/scan --images nats`, and read
`/tmp/scan/table.md`:

```
Scanner: Trivy 0.77.0; vulnerability DB updated 2026-12-08T19:09:48.71287982Z. Counts are HIGH+CRITICAL findings (...)

| Image | Version | Upstream image | Hardened H/C (OS + app) | Upstream H/C (OS + app) | Size MB (hardened / upstream) | Shell (hardened / upstream) | Root (hardened / upstream) |
|---|---|---|---|---|---|---|---|
| nats | 2.14.3 | `nats:2.14.3` | 2 (0 + 2) | 15 (0 + 15) | 18.7 / 18.0 | no / no | no / yes |
```

`/tmp/scan/nats/2.14.3/` holds the raw Trivy reports and `summary.json`. Add
`--no-build` to scan tags that already exist. `python3 tools/results_summary.py --out
/tmp/scan` prints a summary of the same run: totals, a table of image properties and a
compact table per image. How to read the columns:
[cve-comparison.md](../how-it-works/cve-comparison.md).

## 7. Clean up

```bash
make -C images/nats/2.14 clean          # removes the -hardened and -vanilla tags
docker rmi localhost/safecontainers/nats-upstream-test:2.14.3    # test-stage image, step 4
```

The root Makefile has shortcuts for the newest version directory of an image:
`make build IMG=nats`, `make image-test IMG=nats`, `make compare IMG=nats`. Add
`BRANCH=2.12` for another directory.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `ModuleNotFoundError: No module named 'docker'` | Install the test dependencies: `python3 -m pip install -r requirements-dev.txt` |
| pytest behaves differently when run by hand | The Makefile targets pass `-o "addopts="` so that pytest settings from elsewhere on the machine do not apply; run the target, or pass the same options |
| `No such image` in `test` | `test` does not build; run `build` first |
| `exec /coredns: operation not permitted` (also nginx, haproxy) when started with `--cap-drop ALL` | The binary carries a file capability; add `--cap-add NET_BIND_SERVICE`. See [image-layout.md](../how-it-works/image-layout.md#runtime-user-and-low-ports) |
| A test asserts a property the local image does not have, right after pulling a change | The tag was built from an older Dockerfile; `test` does not rebuild. Run `build` again |
| `FATAL: tag v2.14.3 resolved to <hash>, expected <hash>` during `build` | Upstream moved the tag. Do not change the pin without checking why |
| A container named `sc-nats-test-...` is left after an interrupted run | `docker ps -a --filter name=sc-nats-test-`, then `docker rm -f` those names only |
| `port is already allocated` | The image suites never bind fixed host ports. The message comes from something else on the host, not from this repository's test suites |
| Disk fills up | Remove what you built (`make clean`, the `*-upstream-test*` images). Do not use `docker system prune` on a shared host: it removes other people's images |
