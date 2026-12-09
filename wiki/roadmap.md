# Roadmap: what is not there yet

This page lists what the repository does not do. Each item says what is missing
and what it would take. Nothing here is a commitment or a date.

## C and C++ images on a distroless base

Nine images (curl, haproxy, mariadb, memcached, mosquitto, nginx, postgresql, redis,
valkey) still end in `debian:bookworm-slim`. They keep a shell and a package manager and
inherit the findings of that base. The plan is to copy only the shared libraries the
binaries need onto a distroless base, each with a package record so that scanners can
still attribute it. The tool that computes and verifies that set is specified in
`.claude/skills/distroless-migration/references/closure-tool.md` and has not been
written. mariadb and postgresql also need their shell entrypoint replaced or kept
deliberately. Background: [distroless-runtime.md](how-it-works/distroless-runtime.md).

## Digest-pinned Debian bases

The 24 `debian:bookworm-slim` final stages and all builder stages reference tags, and
22 of those final stages install packages with `apt-get` at build time. Two builds on
different days can differ. Pinning the base by digest is a small change per Dockerfile;
pinning the installed packages needs a package snapshot source and a routine that moves
both pins forward. Until then the builds are source-pinned, not bit-for-bit
reproducible. Details: [build-receipt.md](how-it-works/build-receipt.md).

## Signed images, SBOMs and attestations

None are produced. No Makefile has a target for signing, SBOM generation or provenance
(`grep -lE 'cosign|syft|sbom|attest' images/*/*/Makefile Makefile` prints nothing), and
no target pushes an image to a registry. The images are built and tagged locally. What
exists instead is the human-readable receipt (`BUILD.md`) and the pin checks inside the
Dockerfiles. Producing an SBOM per image and a signed provenance statement for each
build is the natural next step once images are published.

## Published and multi-architecture images

The Makefiles build for the architecture of the build host. No Dockerfile or Makefile
handles a target platform (`grep -lE -- '--platform|TARGETARCH' images/*/*/Makefile
images/*/*/image/Dockerfile` prints nothing), and no test record in the tree mentions
arm64. Publishing would need a registry, a build pipeline, and the test gates run per
architecture.

## More language families

The catalog covers C, C++, Go, one JVM service (zookeeper) and one Go application with
a Node-built user interface (gitea). There is no pattern image yet for Python, Node,
Rust or Erlang services, and one JVM image is not enough to call that family covered.
Each new family needs a first image worked through by hand, so that the onboarding
skill gains the family's rules: where its build flags come from, how its dependencies
are pinned, and what its runtime needs. See [image-selection.md](image-selection.md).

## End-of-life branch support

Not offered. The repository rebuilds the branches it lists; when upstream stops
patching a branch, a rebuild still refreshes the base image, but the application keeps
its known defects. Supporting such a branch properly means backporting upstream
security fixes as patches in `image/patches/`, testing each one, and tracking which
vulnerabilities each patch closes. That is continuing per-branch engineering work, and
no patch of this kind exists in the tree. See
[versioning.md](how-it-works/versioning.md#end-of-life-branches).

## FIPS builds

Not offered. A FIPS 140-3 validation certifies one exact build of a cryptographic
module, so an image cannot become compliant by recompiling a library with different
options. A FIPS variant of an image would have to link against an already validated
module and use it unmodified, select it at run time, and prove with tests that
non-approved algorithms are refused. None of the images does this, and none should be
described as FIPS-compliant.

## Full-suite runs of the heaviest upstream suites

The routine gate is `upstream-test-quick`, a subset. The full suites are much longer;
`images/nats/TESTING.md`, `images/zookeeper/TESTING.md` and `images/etcd/TESTING.md`
put theirs at hours on one machine. Full runs are made on demand and recorded in the
image's `TESTING.md` with a date. They are not all green: the full nginx suite fails
on both versions and the failures have not been investigated
(`images/nginx/TESTING.md`). Only haproxy has a file of expected failures
(`images/haproxy/upstream-tests/expected-failures.txt`). A scheduled full run of every
suite, with such a file per suite, does not exist yet. See
[testing.md](how-it-works/testing.md#limits-of-this-gate).

## Operating without added capabilities

coredns, nginx and haproxy carry a file capability so that they can bind a low port as
a non-root user. A container of these images does not start with `--cap-drop ALL`
unless `NET_BIND_SERVICE` is added back
([image-layout.md](how-it-works/image-layout.md#runtime-user-and-low-ports)). There is
no variant of these images without the capability for deployments that only use high
ports.

## A scheduled factory

The nightly factory is a procedure an agent executes when asked
([nightly-factory.md](guides/nightly-factory.md)). Nothing runs it on a schedule, and
`factory/ATTENTION.md` and `factory/decision-log.md` have no entries. The latency log
it is designed to keep (how long a finding stays open, by class) does not exist yet.
