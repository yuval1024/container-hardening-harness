# SafeContainers - Alertmanager 0.32
#
# Builds alertmanager + amtool from source at a pinned tag whose commit hash is
# verified (Chainguard melange "expected-commit" practice). Class-B upstream
# testing: the `test` build stage runs the official `go test` suite on the same
# checkout, toolchain, and build tags that produced the shipped binaries; the
# acceptance suites (test/with_api_v2, test/cli) spawn the exact binaries we
# ship (they exec ../../../alertmanager and ../../../amtool from the repo root).
#
# Build:
#   docker build --build-arg VERSION=0.32.2 -t localhost/safecontainers/alertmanager:0.32.2-hardened .
#
# Upstream quick tests (Class B):
#   docker build --target test --build-arg TEST_PKGS='./config/... ./dispatch/... ./silence/...' .
#
# Note: the official image (prom/alertmanager, Dockerfile in the source repo)
# does not compile — it copies promu-crossbuilt release binaries onto
# quay.io/prometheus/busybox. We build from source deliberately, mirroring the
# release build: ldflags + `netgo` tag from .promu.yml at this tag, CGO
# disabled (promu default), Go 1.26 (.promu.yml `go: version`), and the web UI
# (compiled Elm, not checked into git) built exactly as the release CI does:
# `npm ci && npm run build` (vite) in ui/app with the Node from .nvmrc.
# See BUILD.md for the full receipt.

ARG VERSION=0.32.2
# Peeled commit of tag v${VERSION}: git ls-remote 'refs/tags/v0.32.2^{}'
ARG COMMIT=ce33c591ba11d7687c810f41304e3885713211a6
# Release toolchain from .promu.yml at the tag ("go: version: 1.26").
# go.mod of the tag requires >= 1.25.0.
ARG GO_VERSION=1.26
# UI build Node from .nvmrc at the tag (v24.3.0).
ARG NODE_VERSION=24.3.0

# =============================================================================
# Stage 1: source checkout (shared by the UI and Go builders)
# =============================================================================
FROM golang:${GO_VERSION}-alpine AS src

RUN apk add --no-cache git

ARG VERSION
ARG COMMIT

WORKDIR /src
RUN git clone --depth 1 --branch "v${VERSION}" https://github.com/prometheus/alertmanager.git . \
    && test "$(git rev-parse HEAD)" = "${COMMIT}" \
        || (echo "FATAL: tag v${VERSION} resolved to $(git rev-parse HEAD), expected ${COMMIT}" && exit 1) \
    && test "$(cat VERSION)" = "${VERSION}" \
        || (echo "FATAL: VERSION file says $(cat VERSION), expected ${VERSION}" && exit 1)

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            git apply "$patch" || exit 1; \
        done; \
    fi

# =============================================================================
# Stage 2: web UI assets (compiled Elm — ui/app/dist is not in git)
# Mirrors the release CI's test_frontend job (.github/workflows/ci.yml):
# `npm ci && npm run build` (vite; elm 0.19.1 pinned via package-lock.json),
# artifact = ui/app/dist, later embedded via `//go:embed app/dist` (ui/web.go).
# =============================================================================
FROM node:${NODE_VERSION}-bookworm-slim AS ui

# The elm compiler (Haskell binary fetched by npm ci) verifies TLS against the
# SYSTEM CA store, which node slim images do not ship — npm alone works because
# node bundles its own CA list.
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=src /src/ui/app /build/ui/app
WORKDIR /build/ui/app
# npm ci downloads the pinned elm binary; the elm compiler then fetches the
# Elm packages pinned in elm.json. `vite build` emits dist/ (pre-compressed
# .gz/.br assets per vite.config.mjs).
RUN npm ci && npm run build && test -e dist/index.html.gz

# =============================================================================
# Stage 3: Go builder
# =============================================================================
FROM golang:${GO_VERSION}-alpine AS builder

ARG VERSION
ARG COMMIT

COPY --from=src /src /src
COPY --from=ui /build/ui/app/dist /src/ui/app/dist
WORKDIR /src

# Complete the go.sum-pinned module cache up front (includes test-only deps)
# so the `test` stage below runs the upstream suite with zero network access.
RUN go mod download

# Build flags mirror the official release builds (promu + .promu.yml at this
# tag): CGO_ENABLED=0 (promu default `go.cgo: false`), tags `netgo`, ldflags
# stamping github.com/prometheus/common/version from the VERSION file, the
# commit, and branch HEAD (release CI builds from a detached tag checkout, so
# official binaries also report "branch: HEAD"). promu adds no other flags.
# BuildUser/BuildDate differ from the release hosts by nature (documented in
# BUILD.md); version tests assert version + revision only.
# Static-binary gate: the binary must exist, musl ldd must report "Not a valid
# dynamic program" and the Go build info must record CGO_ENABLED=0. All are
# positive matches, so a missing binary or a failing tool fails the build.
RUN CGO_ENABLED=0 go build -tags netgo \
        -ldflags "-X github.com/prometheus/common/version.Version=${VERSION} \
                  -X github.com/prometheus/common/version.Revision=${COMMIT} \
                  -X github.com/prometheus/common/version.Branch=HEAD \
                  -X github.com/prometheus/common/version.BuildUser=safecontainers@docker \
                  -X github.com/prometheus/common/version.BuildDate=$(date -u '+%Y%m%d-%H:%M:%S')" \
        -o /out/alertmanager ./cmd/alertmanager \
    && CGO_ENABLED=0 go build -tags netgo \
        -ldflags "-X github.com/prometheus/common/version.Version=${VERSION} \
                  -X github.com/prometheus/common/version.Revision=${COMMIT} \
                  -X github.com/prometheus/common/version.Branch=HEAD \
                  -X github.com/prometheus/common/version.BuildUser=safecontainers@docker \
                  -X github.com/prometheus/common/version.BuildDate=$(date -u '+%Y%m%d-%H:%M:%S')" \
        -o /out/amtool ./cmd/amtool \
    && test -x /out/alertmanager \
    && ldd /out/alertmanager 2>&1 | grep -q "Not a valid dynamic program" \
    && go version -m /out/alertmanager | grep -q "CGO_ENABLED=0" \
    && /out/alertmanager --version \
    && /out/alertmanager --version 2>&1 | grep -q "version ${VERSION} " \
    && /out/alertmanager --version 2>&1 | grep -q "revision: ${COMMIT}" \
    && /out/amtool --version 2>&1 | grep -q "version ${VERSION} " \
    && mkdir -p /out/skel/alertmanager

# =============================================================================
# Stage: test (Class B upstream tests — not part of the shipped image)
# Same checkout + toolchain + build tags as the binaries above. The acceptance
# suites (test/with_api_v2/acceptance, test/cli/acceptance) exec the binaries
# at the repo root (../../../alertmanager, ../../../amtool) — linked to the
# exact /out binaries that the runtime stage ships, so full mode is embedded
# Class-A coverage of the shipped bits.
#   TEST_PKGS: packages to test (default ./... = full suite, long)
#   TEST_RUN:  -run regex; empty means all tests in TEST_PKGS
# =============================================================================
FROM builder AS test
ARG TEST_PKGS=./...
ARG TEST_RUN=
ARG TEST_TIMEOUT=30m
# set -o pipefail: without it, `| tee` masks go test failures (busybox ash
# supports pipefail).
RUN ln -sf /out/alertmanager /src/alertmanager \
    && ln -sf /out/amtool /src/amtool \
    && set -o pipefail \
    && CGO_ENABLED=0 go test -count=1 -vet=off -timeout "${TEST_TIMEOUT}" \
        -tags netgo \
        ${TEST_RUN:+-run "${TEST_RUN}"} ${TEST_PKGS} 2>&1 | tee /out/go-test.log

# =============================================================================
# Stage 4: Runtime — distroless static (debian13/trixie), digest-pinned.
# No shell: no HEALTHCHECK (distroless cannot run a shell probe; the official
# image ships none — tests probe the mapped port externally). uid 10001 via our own passwd/group (distroless nonroot is
# 65532). The base already ships ca-certificates (receiver TLS roots, exported
# as SSL_CERT_FILE) and tzdata (named time_intervals zones), so no apt layer is
# needed; the final stage has no RUN (no shell exists here).
# =============================================================================
FROM gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c

ARG VERSION

LABEL org.opencontainers.image.title="alertmanager"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="alertmanager ${VERSION} built from source on minimal base"

COPY passwd /etc/passwd
COPY group /etc/group
# Writable data skeleton owned by uid 10001: /alertmanager holds the silence +
# nflog snapshots (the VOLUME below; silence persistence across restart depends
# on this ownership — the anon volume inherits it). Built empty in the builder
# because the final stage has no shell to mkdir/chown; the runtime uid owns it,
# so no g+w is needed (unlike the official nobody-owned dir).
COPY --from=builder --chown=10001:10001 /out/skel/alertmanager /alertmanager

# Same binary paths and default config as the official image (its Dockerfile
# copies examples/ha/alertmanager.yml — we take it from the verified checkout).
COPY --from=builder /out/amtool /bin/amtool
COPY --from=builder /out/alertmanager /bin/alertmanager
COPY --from=src --chown=10001:10001 /src/examples/ha/alertmanager.yml /etc/alertmanager/alertmanager.yml

EXPOSE 9093

# Non-root uid 10001 (official runs as nobody/65534 — documented delta).
USER 10001:10001

VOLUME [ "/alertmanager" ]
WORKDIR /alertmanager

# ENTRYPOINT+CMD mirrors the official image exactly — `command=` overrides
# replace the flag list only, never repeat the binary name.
ENTRYPOINT [ "/bin/alertmanager" ]
CMD [ "--config.file=/etc/alertmanager/alertmanager.yml", \
      "--storage.path=/alertmanager" ]
