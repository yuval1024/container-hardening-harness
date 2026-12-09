# SafeContainers - NATS Server 2.14
#
# Builds nats-server from source at a pinned tag whose commit hash is verified
# (Chainguard melange "expected-commit" practice). Class-B upstream testing: the
# `test` build stage runs the official `go test` suite on the same checkout,
# toolchain, and flags that produced the shipped binary.
#
# Build:
#   docker build --build-arg VERSION=2.14.3 -t localhost/safecontainers/nats:2.14.3-hardened .
#
# Upstream quick tests (Class B):
#   docker build --target test --build-arg TEST_RUN='TestConfig|TestOptions' .

ARG VERSION=2.14.3
# Full commit hash of tag v${VERSION} — verified during build (supply-chain pin).
ARG COMMIT=9b17a586be69c9ff36e4c84a421ca47da410b561
# Release toolchain line: the official nats:2.14.3 binary is built with go1.26.4
# (`go version -m /nats-server`). It outranks go.mod of the tag (go 1.25.0,
# toolchain go1.25.11), which is only a floor.
ARG GO_VERSION=1.26

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM golang:${GO_VERSION}-alpine AS builder

RUN apk add --no-cache git

ARG VERSION
ARG COMMIT

WORKDIR /src
RUN git clone --depth 1 --branch "v${VERSION}" https://github.com/nats-io/nats-server.git . \
    && test "$(git rev-parse HEAD)" = "${COMMIT}" \
        || (echo "FATAL: tag v${VERSION} resolved to $(git rev-parse HEAD), expected ${COMMIT}" && exit 1)

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            git apply "$patch" || exit 1; \
        done; \
    fi

# Build flags match the official nats release builds: static, stripped, trimmed,
# short-commit stamped into server.gitCommit.
# Static-binary gate: the binary must exist, musl ldd must report "Not a valid
# dynamic program" and the Go build info must record CGO_ENABLED=0. All are
# positive matches, so a missing binary or a failing tool fails the build.
RUN CGO_ENABLED=0 go build \
        -trimpath \
        -ldflags "-s -w -X github.com/nats-io/nats-server/v2/server.gitCommit=$(git rev-parse --short HEAD)" \
        -o /out/nats-server . \
    && test -x /out/nats-server \
    && ldd /out/nats-server 2>&1 | grep -q "Not a valid dynamic program" \
    && go version -m /out/nats-server | grep -q "CGO_ENABLED=0" \
    && /out/nats-server --version \
    && mkdir -p /out/data-skel

# =============================================================================
# Stage: test (Class B upstream tests — not part of the shipped image)
# Same checkout + toolchain + CGO setting as the binary above.
#   TEST_PKGS: packages to test (default ./server/...)
#   TEST_RUN:  -run regex; empty means the full suite (long!)
# =============================================================================
FROM builder AS test
ARG TEST_PKGS=./server/...
ARG TEST_RUN=
ARG TEST_TIMEOUT=30m
RUN set -o pipefail && CGO_ENABLED=0 go test -count=1 -vet=off -timeout "${TEST_TIMEOUT}" \
        ${TEST_RUN:+-run "${TEST_RUN}"} ${TEST_PKGS} 2>&1 | tee /out/go-test.log

# =============================================================================
# Stage 2: Runtime — distroless static (debian13/trixie), digest-pinned.
# No shell: no HEALTHCHECK (official scratch image has none either); tests probe
# externally. uid 10001 via our own passwd/group (distroless nonroot is 65532).
# =============================================================================
FROM gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c

ARG VERSION

LABEL org.opencontainers.image.title="nats"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="nats-server ${VERSION} built from source on minimal base"


COPY passwd /etc/passwd
COPY group /etc/group
COPY --from=builder --chown=10001:10001 /out/data-skel /data
COPY --from=builder /out/nats-server /usr/local/bin/nats-server
COPY nats-server.conf /etc/nats/nats-server.conf

EXPOSE 4222 6222 8222

USER 10001:10001

ENTRYPOINT ["/usr/local/bin/nats-server"]
CMD ["--config", "/etc/nats/nats-server.conf"]
