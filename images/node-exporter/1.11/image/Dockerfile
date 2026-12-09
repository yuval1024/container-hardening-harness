# SafeContainers - node_exporter 1.11
#
# Builds prometheus/node_exporter from source at a pinned tag whose commit hash
# is verified (tags are annotated: the pin below is the peeled `^{}` commit).
# Class-B upstream testing: the `test` build stage runs the official `go test`
# suite (make-test semantics: ttar fixtures extracted, -short) on the same
# checkout and toolchain that produced the shipped binary; the shipped binary
# is also installed into GOPATH/bin so the root-package tests
# (node_exporter_test.go) exercise the exact shipped artifact when included.
#
# Build:
#   docker build --build-arg VERSION=1.11.1 -t localhost/safecontainers/node-exporter:1.11.1-hardened .
#
# Upstream quick tests (Class B):
#   docker build --target test .
#
# Note: the official image (Dockerfile at the tag) does not compile — it copies
# the prebuilt promu release binary onto quay.io/prometheus/busybox. We build
# from source deliberately, mirroring the release recipe from .promu.yml at
# this tag (plain `go build`, CGO off, prometheus/common version ldflags, no
# extra flags, unstripped). See BUILD.md for the full delta.
#
# Production usage note: node_exporter reads /proc and /sys. In a container
# that is the CONTAINER's view; for host metrics run with the host filesystems
# mounted (e.g. -v /:/host:ro,rslave --pid=host) and --path.rootfs=/host.

ARG VERSION=1.11.1
# Annotated tag v${VERSION}: peeled commit from `git ls-remote 'refs/tags/v1.11.1^{}'`
ARG COMMIT=0dd664dece3f8319f6bec5a221acd2c7ad13a23d
# Release toolchain: .promu.yml at the tag pins `go: version: 1.26`; the exact
# patch level is taken from the official v1.11.1 binary's own stamp
# (`--version` prints "go version: go1.26.1"). go.mod's `go 1.25.0` is only
# the minimum (coredns .go-version lesson: go.mod is a floor).
ARG GO_TOOLCHAIN=1.26.1
ARG GO_IMAGE=golang:1.26-alpine

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM ${GO_IMAGE} AS builder

# bash + GNU sed: needed by ./ttar (fixture extractor) in the test stage —
# busybox sed cannot handle the NUL bytes inside the ttar archives.
RUN apk add --no-cache git bash sed

ARG VERSION
ARG COMMIT
ARG GO_TOOLCHAIN

WORKDIR /src
RUN git clone --depth 1 --branch "v${VERSION}" https://github.com/prometheus/node_exporter.git . \
    && test "$(git rev-parse HEAD)" = "${COMMIT}" \
        || (echo "FATAL: tag v${VERSION} resolved to $(git rev-parse HEAD), expected ${COMMIT}" && exit 1)

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            git apply "$patch" || exit 1; \
        done; \
    fi

# Build recipe mirrors promu (`make build` -> promu build with .promu.yml):
# plain `go build` (no extra flags, promu default CGO_ENABLED=0, unstripped)
# with the prometheus/common version ldflags from .promu.yml at this tag.
# Branch resolves to "HEAD" (detached tag checkout) exactly like the official
# release binary; BuildUser/BuildDate necessarily differ (documented delta).
# Static-binary gate: the binary must exist, musl ldd must report "Not a valid
# dynamic program" and the Go build info must record CGO_ENABLED=0. All are
# positive matches, so a missing binary or a failing tool fails the build.
RUN export GOTOOLCHAIN="go${GO_TOOLCHAIN}" GOSUMDB=sum.golang.org \
    && BRANCH="$(git rev-parse --abbrev-ref HEAD)" \
    && CGO_ENABLED=0 go build -v \
        -ldflags "-X github.com/prometheus/common/version.Version=${VERSION} \
                  -X github.com/prometheus/common/version.Revision=${COMMIT} \
                  -X github.com/prometheus/common/version.Branch=${BRANCH} \
                  -X github.com/prometheus/common/version.BuildUser=root@safecontainers \
                  -X github.com/prometheus/common/version.BuildDate=$(date -u +%Y%m%d-%H:%M:%S)" \
        -o /out/node_exporter . \
    && test -x /out/node_exporter \
    && ldd /out/node_exporter 2>&1 | grep -q "Not a valid dynamic program" \
    && go version -m /out/node_exporter | grep -q "CGO_ENABLED=0" \
    && /out/node_exporter --version 2>&1 \
    && /out/node_exporter --version 2>&1 \
        | grep -q "version ${VERSION} (branch: HEAD, revision: ${COMMIT})" \
    && mkdir -p /out/skel/var/lib/node_exporter/textfile_collector

# =============================================================================
# Stage: test (Class B upstream tests — not part of the shipped image)
# Same checkout + toolchain as the binary above. Mirrors upstream `make test`:
# extract sys/udev ttar fixtures, then `go test -short`.
#   TEST_PKGS: packages to test (default quick pkg; ./... = full make-test scope)
#   TEST_RUN:  -run regex; empty means all tests in TEST_PKGS
# The shipped binary is installed at GOPATH/bin so the root-package tests
# (skipped otherwise) run against the exact artifact when TEST_PKGS covers ./.
# =============================================================================
FROM builder AS test
ARG GO_TOOLCHAIN
ARG TEST_PKGS="./collector/..."
ARG TEST_RUN=
ARG TEST_TIMEOUT=30m
# set -o pipefail: without it, `| tee` masks go test failures (busybox ash
# supports pipefail).
RUN set -o pipefail \
    && export GOTOOLCHAIN="go${GO_TOOLCHAIN}" GOSUMDB=sum.golang.org \
    && for f in sys udev; do \
           rm -rf "collector/fixtures/$f"; \
           ./ttar -C collector/fixtures -x -f "collector/fixtures/$f.ttar"; \
           touch "collector/fixtures/$f/.unpacked"; \
       done \
    && mkdir -p "$(go env GOPATH)/bin" \
    && cp /out/node_exporter "$(go env GOPATH)/bin/node_exporter" \
    && CGO_ENABLED=0 go test -short -count=1 -vet=off -timeout "${TEST_TIMEOUT}" \
        ${TEST_RUN:+-run "${TEST_RUN}"} ${TEST_PKGS} 2>&1 | tee /out/go-test.log

# =============================================================================
# Stage 2: Runtime — distroless static (debian13/trixie), digest-pinned.
# The node_exporter binary is static and dials nothing out (exporter-toolkit
# TLS reads local files only), so the base needs no extra packages and the
# final stage has no RUN (no shell exists in distroless). uid 10001 via our own
# passwd/group over the base's nonroot (65532). No HEALTHCHECK: distroless
# cannot run a shell probe, and the official busybox image ships none either —
# tests probe :9100 externally. The writable
# textfile-collector directory is a builder-staged skeleton COPY'd with
# uid-10001 ownership (no RUN mkdir/chown — no shell).
# =============================================================================
FROM gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c

ARG VERSION

LABEL org.opencontainers.image.title="node-exporter"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="node_exporter ${VERSION} built from source on minimal base"

# uid/gid 10001 via our own passwd/group over the base's nonroot (65532).
COPY passwd /etc/passwd
COPY group /etc/group

# Binary at /bin/node_exporter, exactly like the official image.
COPY --from=builder /out/node_exporter /bin/node_exporter

# Default textfile-collector directory, writable by uid 10001. On bookworm it
# was implicit (root-writable /var/lib); distroless has no shell to mkdir/chown,
# so it ships as a builder-staged skeleton (nats /data-skel, caddy XDG pattern).
COPY --from=builder --chown=10001:10001 /out/skel/var/lib/node_exporter /var/lib/node_exporter

EXPOSE 9100

# No HEALTHCHECK: distroless has no shell to run a probe,
# and the official busybox image defines none — tests probe :9100 externally.

# Non-root uid 10001 (official uses busybox `nobody` 65534).
USER 10001:10001

# ENTRYPOINT-only with no CMD, mirroring the official image exactly — flags
# (e.g. --collector.textfile.directory=...) append identically on both.
ENTRYPOINT ["/bin/node_exporter"]
