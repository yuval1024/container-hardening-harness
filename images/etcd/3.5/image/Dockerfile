# SafeContainers - etcd 3.5 (maintenance line)
#
# Builds etcd from source at a pinned tag whose commit hash is verified
# (Chainguard melange "expected-commit" practice), driving upstream's own build
# system: `make build` -> GO_BUILD_FLAGS="-v" ./build.sh (release-3.5 keeps the
# build script at the repo root; scripts/release.sh runs the same script).
# Class-B upstream testing: the `test` build stage runs the official per-module
# `go test -short` unit suite on the same checkout and toolchain that produced
# the shipped binaries (etcd is a multi-module repo with no go.work at this tag,
# so packages are tested per module; release-3.5 still carries the deprecated
# client/v2 module).
#
# Build:
#   docker build --build-arg VERSION=3.5.32 -t localhost/safecontainers/etcd:3.5.32-hardened .
#
# Upstream quick tests (Class B):
#   docker build --target test .
#
# Note: there is no Docker Hub library image for etcd. Official images live at
# gcr.io/etcd-development/etcd (primary; mirror quay.io/coreos/etcd) and copy
# prebuilt release binaries onto gcr.io/distroless/static-debian11 (USER 0).
# We build from source deliberately, using the same build script the release
# uses. See BUILD.md for the full delta.

ARG VERSION=3.5.32
# Peeled commit of tag v${VERSION}: git ls-remote 'refs/tags/v3.5.32^{}'
# (etcd tags are annotated — the unpeeled hash is the tag object, not the commit)
ARG COMMIT=32c8992df2e62e8a99decde1e7abcb3cc40cb5e6
# From go.mod of the exact tag: go 1.25.0 (toolchain go1.25.11)
ARG GO_VERSION=1.25

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM golang:${GO_VERSION}-alpine AS builder

# bash: upstream build scripts are bash; git: clone + GitSHA version stamping
RUN apk add --no-cache git bash

ARG VERSION
ARG COMMIT

WORKDIR /src
RUN git clone --depth 1 --branch "v${VERSION}" https://github.com/etcd-io/etcd.git . \
    && test "$(git rev-parse HEAD)" = "${COMMIT}" \
        || (echo "FATAL: tag v${VERSION} resolved to $(git rev-parse HEAD), expected ${COMMIT}" && exit 1)

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            git apply "$patch" || exit 1; \
        done; \
    fi

# Build with upstream's own build system and default flags — exactly the
# Makefile `build` target at this tag (release-3.5: GO_BUILD_FLAGS="-v"
# ./build.sh; no -mod=readonly on this branch). build.sh does, per module
# (server -> bin/etcd, etcdctl -> bin/etcdctl, etcdutl -> bin/etcdutl):
#   CGO_ENABLED=0 go build -v -trimpath -installsuffix=cgo \
#     -ldflags="-X=go.etcd.io/etcd/api/v3/version.GitSHA=<short sha>" -o bin/<b> .
# Static binaries + version/GitSHA stamps are asserted below.
# Static-binary gate: each binary must exist, musl ldd must report "Not a valid
# dynamic program" and the Go build info must record CGO_ENABLED=0. All are
# positive matches, so a missing binary or a failing tool fails the build.
RUN GO_BUILD_FLAGS="-v" ./build.sh \
    && for b in etcd etcdctl etcdutl; do \
           { test -x "bin/$b" \
             && ldd "bin/$b" 2>&1 | grep -q "Not a valid dynamic program" \
             && go version -m "bin/$b" | grep -q "CGO_ENABLED=0"; } || exit 1; \
       done \
    && ./bin/etcd --version \
    && ./bin/etcd --version | grep -q "etcd Version: ${VERSION}" \
    && ./bin/etcd --version | grep -q "Git SHA: $(git rev-parse --short HEAD)" \
    && ./bin/etcdctl version | grep -q "etcdctl version: ${VERSION}" \
    && ./bin/etcdutl version | grep -q "etcdutl version: ${VERSION}" \
    && mkdir -p /out/skel/var/etcd /out/skel/var/lib/etcd \
    && chmod 700 /out/skel/var/lib/etcd

# =============================================================================
# Stage: test (Class B upstream tests — not part of the shipped image)
# Same checkout + toolchain as the binaries above. Mirrors upstream's unit pass
# (scripts/test.sh run_unit_tests): GOLANG_TEST_SHORT=true go test -short per
# module. TEST_MODULES entries are "<module-dir>=<package-pattern>".
# =============================================================================
FROM builder AS test
ARG TEST_MODULES="server=./etcdserver/... client/v3=./... client/pkg=./... client/v2=./..."
ARG TEST_TIMEOUT=15m
# set -o pipefail: without it, `| tee` masks go test failures (busybox ash
# supports pipefail; verified).
RUN mkdir -p /out \
    && set -o pipefail \
    && ( for spec in ${TEST_MODULES}; do \
             mod="${spec%%=*}"; pkgs="${spec#*=}"; \
             echo "=== go test [module ${mod}] ${pkgs} ==="; \
             (cd "${mod}" && GOLANG_TEST_SHORT=true go test -short -count=1 \
                 -timeout "${TEST_TIMEOUT}" ${pkgs}) || exit 1; \
         done ) 2>&1 | tee /out/go-test.log

# =============================================================================
# Stage 2: Runtime — distroless static (debian13/trixie), digest-pinned.
# The official image is itself distroless/static (USER 0) — this is the parity
# target. No shell exists: no RUN, no HEALTHCHECK (the functional suite probes
# the mapped port externally, exactly as the official image forces). uid 10001 via our own
# passwd/group (distroless nonroot is 65532). The base already ships
# ca-certificates (peer/client TLS roots) and tzdata (zoneinfo) and sets
# SSL_CERT_FILE to the bundle path — so no apt layer is needed. All three
# binaries are static pure-Go, so no shared libs are copied.
# =============================================================================
FROM gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c

ARG VERSION

LABEL org.opencontainers.image.title="etcd"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="etcd ${VERSION} built from source on minimal base"

COPY passwd /etc/passwd
COPY group /etc/group

COPY --from=builder /src/bin/etcd /usr/local/bin/etcd
COPY --from=builder /src/bin/etcdctl /usr/local/bin/etcdctl
COPY --from=builder /src/bin/etcdutl /usr/local/bin/etcdutl

# Writable data dirs owned by uid 10001, built empty in the builder because the
# final stage has no shell to mkdir/chown/chmod. Equivalent to
# `mkdir -p /var/etcd /var/lib/etcd && chown etcd && chmod 700 /var/lib/etcd`.
# COPY --chown makes anonymous and named volumes mounted at /var/lib/etcd
# inherit uid-10001 ownership — the persistence-on-named-volume and default-CMD
# tests depend on it. /var/lib/etcd is copied as an entry of its parent
# (/out/skel/var/lib -> /var/lib, which pre-exists in the base) so the skeleton's
# mode 0700 survives — a directory-contents COPY would reset it to 0755 and etcd
# would log a "recommended permission -rwx------" warning on every start.
COPY --from=builder --chown=10001:10001 /out/skel/var/etcd /var/etcd
COPY --from=builder --chown=10001:10001 /out/skel/var/lib /var/lib

# Redundant with the base (distroless sets the same value) but kept explicit to
# document the peer/client TLS root path, mirroring the official image's env.
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt

EXPOSE 2379 2380

# No HEALTHCHECK: distroless has no shell to run a probe; the official
# distroless image ships none either. Readiness is
# proven by the functional suite probing the mapped client port externally.

# Non-root delta: the official image runs as USER 0; we run as uid 10001 via the
# COPY'd passwd/group, with /var/lib/etcd (WORKDIR = parent of the default data
# dir) owned 10001:10001 mode 700.
USER 10001:10001

# Mirror the official image: WORKDIR /var/lib/etcd (created 10001-owned above);
# a bare `etcd` therefore writes ./default.etcd under /var/lib/etcd.
WORKDIR /var/lib/etcd

# CMD-only (no ENTRYPOINT) to mirror the official image exactly — tests and
# users override the whole command the same way on hardened and vanilla.
CMD ["/usr/local/bin/etcd"]
