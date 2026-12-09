# SafeContainers - blackbox_exporter 0.27
#
# Builds prometheus/blackbox_exporter from source at a pinned tag whose commit
# hash is verified (Chainguard melange "expected-commit" practice; v0.27.0 is
# an annotated tag — the pin below is the peeled commit from
# `git ls-remote 'refs/tags/v0.27.0^{}'`, which is what the clone checks out).
# Class-B upstream testing: the `test` build stage runs the official `go test`
# suite on the same checkout, toolchain, and CGO setting that produced the
# shipped binary.
#
# Build:
#   docker build --build-arg VERSION=0.27.0 -t localhost/safecontainers/blackbox-exporter:0.27.0-hardened .
#
# Upstream quick tests (Class B):
#   docker build --target test .
#
# Note: the official image (Dockerfile at the tag) does not compile — it copies
# the promu-built release binary onto quay.io/prometheus/busybox. We build from
# source deliberately, mirroring the promu build recipe (.promu.yml ldflags,
# CGO_ENABLED=0). See BUILD.md for the full delta.

ARG VERSION=0.27.0
# Annotated tag v${VERSION}: peeled commit from git ls-remote 'refs/tags/v0.27.0^{}'
ARG COMMIT=46ea0224f57b708fdff317f8872765a77ef64034
# Exact release toolchain from the official v0.27.0 binary's stamp
# (`--version` → "go version: go1.24.4"); .promu.yml at the tag pins only the
# major.minor ("version: 1.24", asserted below). go.mod's `go 1.23.0` is only
# the minimum (coredns lesson: go.mod is a floor, not the release toolchain).
ARG GO_TOOLCHAIN=1.24.4
ARG GO_IMAGE=golang:1.24-alpine

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM ${GO_IMAGE} AS builder

RUN apk add --no-cache git

ARG VERSION
ARG COMMIT
ARG GO_TOOLCHAIN

WORKDIR /src
RUN git clone --depth 1 --branch "v${VERSION}" https://github.com/prometheus/blackbox_exporter.git . \
    && test "$(git rev-parse HEAD)" = "${COMMIT}" \
        || (echo "FATAL: tag v${VERSION} resolved to $(git rev-parse HEAD), expected ${COMMIT}" && exit 1) \
    && grep -q "version: ${GO_TOOLCHAIN%.*}\$" .promu.yml \
        || (echo "FATAL: .promu.yml Go version does not match pinned toolchain ${GO_TOOLCHAIN}" && exit 1)

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            git apply "$patch" || exit 1; \
        done; \
    fi

# Build recipe mirrors the promu release build (.promu.yml at this tag):
# CGO_ENABLED=0 + `-extldflags '-static'` (promu defaults; verified against
# the official binary's embedded ldflags via `go version -m` — dep graph,
# toolchain, and DefaultGODEBUG come out identical) + the exact
# prometheus/common version ldflags. Branch resolves to "HEAD" (detached tag
# checkout — identical to the official stamp); BuildUser/BuildDate match the
# official FORMAT but not the historical values. Version+revision+toolchain
# are asserted to be identical to the official binary's stamp.
# Static-binary gate: the binary must exist, musl ldd must report "Not a valid
# dynamic program" and the Go build info must record CGO_ENABLED=0. All are
# positive matches, so a missing binary or a failing tool fails the build.
RUN mkdir -p /out \
    && export GOTOOLCHAIN="go${GO_TOOLCHAIN}" GOSUMDB=sum.golang.org \
    && VPKG=github.com/prometheus/common/version \
    && REVISION="$(git rev-parse HEAD)" \
    && BRANCH="$(git rev-parse --abbrev-ref HEAD)" \
    && CGO_ENABLED=0 go build -v \
        -ldflags "-X ${VPKG}.Version=${VERSION} -X ${VPKG}.Revision=${REVISION} -X ${VPKG}.Branch=${BRANCH} -X ${VPKG}.BuildUser=root@$(hostname) -X ${VPKG}.BuildDate=$(date +%Y%m%d-%H:%M:%S)  -extldflags '-static'" \
        -o /out/blackbox_exporter . \
    && test -x /out/blackbox_exporter \
    && ldd /out/blackbox_exporter 2>&1 | grep -q "Not a valid dynamic program" \
    && go version -m /out/blackbox_exporter | grep -q "CGO_ENABLED=0" \
    && /out/blackbox_exporter --version 2>&1 | tee /tmp/version.out \
    && grep -q "version ${VERSION} (branch: HEAD, revision: ${COMMIT})" /tmp/version.out \
    && grep -q "go version:       go${GO_TOOLCHAIN}" /tmp/version.out

# =============================================================================
# Stage: test (Class B upstream tests — not part of the shipped image)
# Same checkout + toolchain + CGO_ENABLED=0 as the binary above.
#   TEST_PKGS:  packages to test (default: the config + prober suites)
#   TEST_SHORT: upstream's own network-test gate; TestChooseProtocol and two
#               http tests dial ipv6.google.com / prometheus.io and guard
#               themselves with testing.Short() — "-short" (default) skips
#               exactly those. Set to "" for the full networked run.
#   TEST_RUN:   optional -run regex; empty means all tests in TEST_PKGS
# =============================================================================
FROM builder AS test
ARG GO_TOOLCHAIN
ARG TEST_PKGS="./config/... ./prober/..."
ARG TEST_SHORT="-short"
ARG TEST_RUN=
ARG TEST_TIMEOUT=20m
# set -o pipefail: without it, `| tee` masks go test failures (busybox ash
# supports pipefail).
RUN set -o pipefail \
    && export GOTOOLCHAIN="go${GO_TOOLCHAIN}" GOSUMDB=sum.golang.org \
    && CGO_ENABLED=0 go test -count=1 -vet=off -timeout "${TEST_TIMEOUT}" \
        ${TEST_SHORT} ${TEST_RUN:+-run "${TEST_RUN}"} ${TEST_PKGS} 2>&1 | tee /out/go-test.log

# =============================================================================
# Stage 2: Runtime — distroless static (debian13/trixie), digest-pinned.
# No shell: no HEALTHCHECK (distroless cannot run a shell probe; the official
# busybox image ships none either — tests probe :9115 externally). uid 10001 via our own passwd/group (distroless
# nonroot is 65532). The base already ships ca-certificates
# (/etc/ssl/certs/ca-certificates.crt — TLS roots for https probes), so no
# apt install or useradd/mkdir RUN is needed (no RUN can run — no shell). The /etc/blackbox_exporter dir is materialised
# by the config COPY below (no mkdir needed).
# =============================================================================
FROM gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c

ARG VERSION

LABEL org.opencontainers.image.title="blackbox-exporter"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="blackbox_exporter ${VERSION} built from source on minimal base"

# uid/gid 10001 via our own passwd/group over the base's nonroot (65532).
COPY passwd /etc/passwd
COPY group /etc/group

# Binary and example config at the official image's exact paths (the config
# COPY creates /etc/blackbox_exporter on the way in).
COPY --from=builder /out/blackbox_exporter /bin/blackbox_exporter
COPY --from=builder /src/blackbox.yml /etc/blackbox_exporter/config.yml

EXPOSE 9115

# No HEALTHCHECK: distroless has no shell to run a probe,
# and the official busybox image defines none — tests probe /-/healthy on the
# mapped :9115 externally.

# Non-root uid 10001. The official image runs as root (it kept root for the
# icmp prober's raw sockets); our hardened image drops that — the icmp module
# consequently needs CAP_NET_RAW/ping_group_range and is a documented,
# sanctioned skip (see ../../TESTING.md Known deltas), unchanged by this
# migration.
USER 10001:10001

# ENTRYPOINT + CMD mirror the official image exactly — flag overrides
# (e.g. --config.file=/config/blackbox.yml) behave identically on both.
ENTRYPOINT ["/bin/blackbox_exporter"]
CMD ["--config.file=/etc/blackbox_exporter/config.yml"]
