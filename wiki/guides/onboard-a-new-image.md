# Onboard a new image

Adding an image means creating one directory under `images/` that satisfies the
[layout contract](../how-it-works/image-layout.md) and passes every gate. The procedure
is written down as a skill, `.claude/skills/new-image/SKILL.md`, in a form an agent can
execute step by step. This page is the overview for a human reader: what the steps are,
what each must prove, and when the work is done. Follow the skill for the exact
commands.

## Before you start

Read the directory of an existing image of the same kind, and use it as the pattern:

| Kind | Pattern |
|---|---|
| Go, single static binary on distroless | `images/nats/` (the smallest complete example) |
| Go with web UI assets or release-config flags | `images/prometheus/`, `images/traefik/` |
| C from a checksum-pinned tarball, suite drives the binary | `images/memcached/` |
| C database server, suite connects to a running server | `images/postgresql/` |
| C++ with cmake and a large install tree | `images/mariadb/` |
| JVM service | `images/zookeeper/` |
| Command-line tool, not a daemon | `images/curl/` |

Then read the topic of `.claude/skills/new-image/LEARNINGS.md` that matches the step you
are on. It lists failures that already happened once, each with an id, its symptom, its
cause and its fix. The skill refers to them by id (`PIN-1`, `GO-2`).

The skill takes five inputs: the image name, the versions (two: the latest stable
release and the previous maintained branch; three when the project maintains several
long-term branches), the source and its exact tag per version, the default port with a
readiness check, and the reference of the official image.

## The steps

The skill has twelve numbered steps. In outline:

1. **Research.** Read the contract of the official image (`ENTRYPOINT`, `CMD`, user,
   ports, volumes). Find where the official binary is really built: the official
   Dockerfile, or, when that only copies a prebuilt binary, the release configuration
   at the tag. That file is the source of the build flags. Resolve the source pin, the
   commit of the tag or the checksum of the tarball, as described in
   [build-receipt.md](../how-it-works/build-receipt.md). Check that the official tag
   for each version is published.
2. **Find the upstream test suite.** The `upstream-test-discovery` skill
   (`.claude/skills/upstream-test-discovery/SKILL.md`) classifies the suite as Class A
   or Class B and records the evidence in `upstream-tests/DISCOVERY.yaml`. This comes
   before the Dockerfile because a Class B suite needs a `test` stage in it. See
   [testing.md](../how-it-works/testing.md).
3. **Write the hardened Dockerfile.** A builder stage that verifies the pin and builds
   with upstream's own build system and flags; a final stage with only what the
   software needs at run time, a non-root user (uid 10001), and the same `ENTRYPOINT`
   and `CMD` split as the official image. A static Go binary goes on the distroless
   base ([distroless-runtime.md](../how-it-works/distroless-runtime.md)).
4. **Write the vanilla Dockerfile.** `FROM` the official image at the same version, add
   labels, change nothing else.
5. **Write the Makefile** with the ten targets of the
   [layout contract](../how-it-works/image-layout.md#makefile-targets).
6. **Write the functional suite.** 15 to 25 tests that use the software the way its
   users do: protocol round trips, configuration by file and by flag, persistence,
   signals, version identity. Random host ports, unique container names, cleanup in
   fixtures. Four suites of the catalog are smaller than that
   (`grep -c 'def test_' images/*/tests/test_*_deep.py`).
7. **Write the upstream test runner.** The discovery skill writes
   `upstream-tests/run.sh` with a quick subset (and `Dockerfile.test` for Class A) and
   runs the quick gate.
8. **Benchmarks** (optional), only when the software has a standard load tool.
9. **Build and verify.** Run the gates of the next section for every version directory.
10. **Write `BUILD.md`.** The receipt, including the `Version lookup` command that the
    nightly factory uses.
11. **Write `TESTING.md` and register the image.** How to run each gate, the numbered
    list of known deltas from the official image, the dated results; then regenerate
    `catalog.yaml` (`make catalog`) and add the image's row to the table in
    `images/README.md` (`python3 tools/catalog.py --markdown` prints the table).
12. **Record what went wrong.** A failure that the reference did not cover gets one
    entry in `LEARNINGS.md`.

Every version directory gets its own Dockerfile, derived from that branch's own upstream
recipe.

The 21 images of the catalog were onboarded before the discovery record existed: none
of them has a `DISCOVERY.yaml` (`ls images/*/upstream-tests/DISCOVERY.yaml` finds
nothing). The repository contract test does not require the file.

## The gates

Each gate is a command with an exit status. Run them per version directory `<dir>`, in
this order:

| Gate | Command | Must hold |
|---|---|---|
| Build | `make -C <dir> build` | Exit 0; the pin check and the version assertions in the Dockerfile ran |
| Build, vanilla | `make -C <dir> build-vanilla` | Exit 0 |
| Functional, vanilla | `make -C <dir> test-vanilla` | All tests pass; exceptions are listed in `TESTING.md` |
| Functional, hardened | `make -C <dir> test` | The same tests pass |
| Upstream suite | `make -C <dir> upstream-test-quick` | Exit 0; the shipped binary reports the pinned version |
| Scan | `make -C <dir> compare` | Exit 0: both scans ran. The findings are recorded with scanner version and date; their number is not a pass/fail gate |
| Contract | `make test` | The repository tests pass with the new directory present |
| Catalog | `make catalog`, then `python3 tools/catalog.py --check` | `catalog.yaml` regenerated and committed with the image |

For a comparison table that can be kept, use
`python3 tools/cve_compare.py --out <out> --images <name>`
([cve-comparison.md](../how-it-works/cve-comparison.md)).

Do not pipe a gate into `tail` or `grep`: the pipeline's status hides the gate's. Write
the output to a file and read the file.

## Rules that decide most questions

- **Build like upstream.** No invented compiler flags. The value of the image is the
  pinned source build, the small runtime and the non-root user.
- **Vanilla is ground truth.** If a test fails on the official image, the test is wrong.
  If it passes on the official image and fails on the hardened one, the image is wrong.
- **Never weaken a gate.** No deleted test, no loosened assertion, no `|| true` to get to
  green. A real difference from the official image is documented in `TESTING.md` and
  handled as a [sanctioned exception](../how-it-works/testing.md#sanctioned-exceptions).
- **A runner must be able to fail.** `upstream-tests/run.sh` returns the status of the
  suite and exits non-zero for a version it has no pinned sources for.
- **Docker hygiene.** Touch only the containers and images you created. No fixed host
  ports. No pruning.

## Done means

- The image directory has its version directories, `tests/`, `upstream-tests/run.sh`,
  `upstream-tests/DISCOVERY.yaml` and `TESTING.md`; `catalog.yaml` has an entry for the
  image (`python3 tools/catalog.py --check` exits 0) and `images/README.md` has its row.
- Every gate in the table above was run and its result is in `TESTING.md` with the
  date, the versions and the scanner version.
- Every difference from the official image that a user or a test can observe is listed
  under "Known deltas" in `TESTING.md` and in `BUILD.md`.
- `make test` passes and `python3 tools/catalog.py --check` exits 0.
- No container named `sc-<name>-*` is left.

The skill's own "Done means" list gives a command for each of these points.

## What is not covered

The catalog covers Go, C, C++, one JVM service and one Go plus Node application. Other
language families (Python, Node, Rust, Erlang) have no pattern image yet; see the
[roadmap](../roadmap.md). Whether an agent following the skill produces a passing image
is measured by the eval harness: [skills-and-evals.md](../skills-and-evals.md).
