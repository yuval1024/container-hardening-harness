# Lessons learned

Engineering lessons from building 21 images from source and testing each against the
official one. Each lesson names the problem, what was observed, the rule adopted, and a
file in this repository where the rule is visible. The full list of failure symptoms and
fixes, by topic, is `.claude/skills/new-image/LEARNINGS.md`; its entries have stable ids
(`PIN-1`, `UP-6`), and each lesson names the entries it comes from.

## Pinning and building

**1. A git tag can have two hashes.**
Observed: a commit check failed although the tag was right. `git ls-remote` prints the
hash of the tag object for an annotated tag; the commit is on the `^{}` line. A
lightweight tag has no such line.
Rule: query both forms and pin the commit.
See `images/nats/2.14/image/Dockerfile` (annotated), `images/coredns/1.14/image/Dockerfile`
(lightweight), and [build-receipt.md](how-it-works/build-receipt.md). Entries `PIN-1`,
`PIN-2`.

**2. `go.mod` does not name the release toolchain.**
Observed: a rebuilt binary reported a different Go version than the official binary of
the same tag. The `go` line in `go.mod` is a minimum.
Rule: take the toolchain from the official binary's own version stamp, then from the
release configuration, and only last from `go.mod`.
See `images/blackbox-exporter/0.28/BUILD.md`. Entry `GO-1`.

**3. The official Dockerfile often contains no build.**
Observed: many official images copy a prebuilt release binary, so their Dockerfile has
no flags to match.
Rule: find where the release binary is really built (`.goreleaser.yml`, `.promu.yml`, a
packaging Makefile target) at the exact tag, and record that file as the origin of the
flags.
See `images/caddy/2.11/BUILD.md`, `images/prometheus/3.13/BUILD.md`. Entries `GO-2`, `C-4`.

**4. An assertion in the builder says nothing about the shipped image.**
Observed: a feature check passed in the builder stage while the runtime image lacked the
feature. In the builder the new binary had loaded a library from the distribution
package instead of the one just built.
Rule: run version and feature assertions in the final stage, after the copy.
See the runtime-stage checks in `images/curl/8.21/image/Dockerfile`. Entry `C-3`.

**5. A size difference between branches is a defect until explained.**
Observed: one branch's image was far larger than its siblings. Upstream had renamed the
test-suite directory, so an exclusion list no longer matched and the whole suite
shipped.
Rule: compare image sizes across branches; exclude both names.
See `images/mariadb/11.8/image/Dockerfile`. Entry `C-5`.

## Testing

**6. A pipe hides a failing test run.**
Observed: `go test ... | tee log` in a `RUN` returned the status of `tee`, so a failing
suite did not fail the build. On Debian and Ubuntu builders `set -o pipefail` is itself
an error, because `/bin/sh` is dash.
Rule: `set -o pipefail` on Alpine builders, a bash `SHELL` directive on Debian ones; and
never pipe a gate's output when running it by hand.
See `images/nats/2.14/image/Dockerfile`, `images/zookeeper/3.9.5/image/Dockerfile`.
Entries `UP-6`, `ENV-1`, `ENV-3`.

**7. Unbounded parallelism makes passing suites hang.**
Observed: on a machine with many cores, a Perl suite run with one job per core
deadlocked, while every test passed alone.
Rule: bounded parallelism, a timeout around the suite, and a serial retry.
See `images/memcached/upstream-tests/entrypoint.sh`. Entry `UP-3`.

**8. Test tools need pins as much as sources do.**
Observed: a test framework cloned from its default branch stopped building, and its
repository later moved to another host.
Rule: pin every cloned test tool and test suite to a commit and take its dependencies
from the project's own CI scripts.
See `VTEST2_COMMIT` in `images/haproxy/upstream-tests/Dockerfile.test` and
`NGINX_TESTS_COMMIT` in `images/nginx/upstream-tests/run.sh`. Entry `UP-1`.

**9. Without a shell, change the test, do not drop it.**
Observed: after the move to a distroless base, checks such as `id -u` inside the
container could not run.
Rule: assert the same property from outside: the configured user plus the process list
from `docker top`.
See `test_runs_as_nonroot_uid_10001` in `images/coredns/tests/test_coredns_deep.py`.
Entry `DL-1`.

**10. The official image is not always there on release day.**
Observed: the hardened image of a new release could be built before the official image
for that version was published.
Rule: a separate `VANILLA_VERSION`, pinned to the newest published official tag, and
version tests that read the expected version from the image tag.
See `images/memcached/1.6.43/Makefile`. Entry `PIN-4`.

**11. Offline proof needs the right command.**
Observed: `docker build --network=none` did not prove that a test stage runs offline;
the network mode is part of the cache key, so every stage reran and failed at package
installation.
Rule: build normally, then rerun the suite inside the built test-stage image with
`docker run --network none`.
See the upstream-suite section of `images/coredns/TESTING.md`. Entries `ENV-2`, `UP-7`.

**12. A gate must be able to fail.**
Observed: the haproxy upstream runner ended its test command with `|| true`, so it
exited 0 whatever the suite did; its quick mode ran the full suite because the subset
was passed in a variable the upstream Makefile does not read. Neither defect showed
in the exit status.
Rule: a runner returns the status of the suite. Known failures are named one by one in
a file, and any failure outside that file fails the run. Prove the gate by making it
fail once: an empty expected-failure list, a version that does not exist.
See `images/haproxy/upstream-tests/entrypoint.sh`,
`images/haproxy/upstream-tests/expected-failures.txt` and the "Runner exit status" line
in `images/haproxy/TESTING.md`. The eval scorers apply the same rule to themselves
([skills-and-evals.md](skills-and-evals.md#scorer-validation)), and the CVE runner has a
negative control ([cve-reproduction.md](cve-reproduction.md#running-the-cases)).

## Runtime and scanning

**13. `COPY` decides directory modes.**
Observed: a data directory that must be mode 0700 arrived as 0755 in a final stage that
has no shell to fix it.
Rule: build a skeleton tree in the builder and copy the parent directory, so the
directory arrives as a copied entry with its mode.
See the skeleton comments in `images/etcd/3.6/image/Dockerfile`. Entry `DL-3`.

**14. An entrypoint must not initialise on `--version`.**
Observed: `docker run <image> mariadbd --version` created a data directory, because the
first-run guard did not exclude help and version arguments.
Rule: list the informational arguments and skip initialisation for them.
See `images/mariadb/11.8/image/docker-entrypoint.sh`. Entry `EP-4`.

**15. A scanner's zero is not a clean result.**
Observed: an official image showed no Go dependency findings although it shipped the
same binary as the hardened image. The scanner in use skipped a binary owned by an OS
package.
Rule: when one side has a Go section and the other has none, extract the binary and
scan it alone; state the scanner version with every number.
See `extracted_go_scan` in `tools/cve_compare.py`, and
[cve-comparison.md](how-it-works/cve-comparison.md#scanner-blind-spots). Entries `TV-2`,
`TV-3`.

**16. The base image decides the comparison more than the build does.**
Observed: hardened images on `debian:bookworm-slim` showed more OS findings than
official images built from scratch or on Alpine, with no fault in the build.
Rule: report OS and application findings separately, and move what can be moved to a
base with fewer packages.
See [cve-comparison.md](how-it-works/cve-comparison.md#base-image-economics) and the
final stage of `images/nats/2.14/image/Dockerfile`. Entry `TV-6`.

**17. A file capability changes how the container may be started.**
Observed: nginx and haproxy were made to run as uid 10001 with
`cap_net_bind_service` on the binary. They then no longer started under
`--cap-drop ALL`, also when configured for a high port: the kernel refuses to execute a
binary whose file capability is outside the container's bounding set.
Rule: when a file capability is added, test the start options an operator will use and
document the one that fails next to the one that works.
See the "Running as non-root" tables in `images/nginx/TESTING.md` and
`images/haproxy/TESTING.md`, and
[image-layout.md](how-it-works/image-layout.md#runtime-user-and-low-ports). Entry
`RT-1` covers the other direction: binding a low port without the capability.
