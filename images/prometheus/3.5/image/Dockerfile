# SafeContainers - Prometheus 3.5 (LTS line)
#
# Builds prometheus + promtool from source at a pinned tag whose commit hash is
# verified (peeled ^{} form — prometheus tags are annotated). Class-B upstream
# testing: the `test` build stage runs the official `go test` suite on the same
# checkout, toolchain, and build tags that produced the shipped binaries.
#
# Web UI assets: the official release artifact prometheus-web-ui-<ver>.tar.gz
# (SHA256-pinned). This mirrors the release workflow exactly — CI builds the UI
# once (node from web/ui/.nvmrc + pnpm), tars it, and every promu binary build
# consumes it via PREBUILT_ASSETS_STATIC_DIR, skipping the npm build (see
# .github/workflows/ci.yml at the tag). We run the same scripts/compress_assets.sh
# to gzip + embed them (build tag `builtinassets`). No node/npm in this build.
#
# Build:
#   docker build --build-arg VERSION=3.5.4 -t localhost/safecontainers/prometheus:3.5.4-hardened .
#
# Upstream quick tests (Class B):
#   docker build --target test --build-arg TEST_PKGS='./config/... ./promql/parser/...' .
#
# Note: the official image (Dockerfile at the tag) does not compile — it copies
# promu-built release binaries onto quay.io/prometheus/busybox (uclibc). We
# build from source deliberately, mirroring the promu recipe from .promu.yml at
# this tag (tags netgo,builtinassets + common/version ldflags). See BUILD.md.
# Known delta: official 3.5 ships /npm_licenses.tar.bz2 (an npm license-
# compliance archive that requires the full pnpm node_modules tree to
# generate); with the prebuilt-assets path there is no node_modules, so the
# hardened image does not ship it (LICENSE + NOTICE are shipped). See BUILD.md.

ARG VERSION=3.5.4
# Annotated tag v${VERSION}: peeled commit from git ls-remote 'refs/tags/v3.5.4^{}'
ARG COMMIT=9e1e3b5104fff654a84131b9854be18862569bb7
# Exact release toolchain: the official v3.5.4 binary prints "go version: go1.25.11"
# (--version). go.mod's `go 1.25.0` is only the minimum; .promu.yml / CI pin the
# 1.25 line (quay.io/prometheus/golang-builder:1.25-base at the tag).
ARG GO_TOOLCHAIN=1.25.11
ARG GO_IMAGE=golang:1.25-alpine
# Build tags from .promu.yml at this tag (build.tags.all)
ARG GOTAGS=netgo,builtinassets
# Official web-UI release artifact pin (from the release's sha256sums.txt)
ARG WEBUI_SHA256=64fae3db2784af2d55a6064a85890d6864b8cad3fea86a1285ab2235facf67c2

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM ${GO_IMAGE} AS builder

# bash: scripts/compress_assets.sh is a bash script; curl: web-ui artifact fetch
RUN apk add --no-cache git bash curl

ARG VERSION
ARG COMMIT
ARG GO_TOOLCHAIN
ARG GOTAGS
ARG WEBUI_SHA256

WORKDIR /src
RUN git clone --depth 1 --branch "v${VERSION}" https://github.com/prometheus/prometheus.git . \
    && test "$(git rev-parse HEAD)" = "${COMMIT}" \
        || (echo "FATAL: tag v${VERSION} resolved to $(git rev-parse HEAD), expected ${COMMIT}" && exit 1)

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            git apply "$patch" || exit 1; \
        done; \
    fi

# Web UI assets: official release artifact, SHA256-pinned, extracted to
# .prebuilt-ui (exactly what the release workflow does with its CI-built UI
# tarball), then gzipped + registered in web/ui/embed.go by the repo's own
# compress_assets.sh (the `make build` = assets[skipped] + assets-compress path).
RUN curl -fsSL -o /tmp/webui.tar.gz \
        "https://github.com/prometheus/prometheus/releases/download/v${VERSION}/prometheus-web-ui-${VERSION}.tar.gz" \
    && echo "${WEBUI_SHA256}  /tmp/webui.tar.gz" | sha256sum -c - \
    && mkdir -p .prebuilt-ui \
    && tar -xzf /tmp/webui.tar.gz -C .prebuilt-ui \
    && rm /tmp/webui.tar.gz \
    && test -d .prebuilt-ui/static \
    && PREBUILT_ASSETS_STATIC_DIR=.prebuilt-ui/static bash scripts/compress_assets.sh \
    && test -s web/ui/embed.go \
    && grep -q "go:embed" web/ui/embed.go

# Build recipe mirrors `promu build` per .promu.yml at this tag:
#   tags: netgo, builtinassets (comma-joined for go build; common/version's
#   "tags:" line then matches the official binary's)
#   ldflags: -X github.com/prometheus/common/version.{Version,Revision,Branch,
#   BuildUser,BuildDate} — promu's values reproduced: Version from the tag,
#   Revision = git rev-parse HEAD, Branch = abbrev-ref (HEAD when detached at a
#   tag — the official binary also prints "branch: HEAD"), BuildUser=user@host,
#   BuildDate=UTC 20060102-15:04:05. No -s -w: .promu.yml doesn't strip, and
#   the official binaries are unstripped. plugins/plugins.go is committed at
#   the tag (generated registry) — no `make plugins` step needed.
# Static-binary gate: musl ldd must report "Not a valid dynamic program" (no
# ELF interpreter) and the Go build info must record CGO_ENABLED=0. Both are
# positive matches, so a missing or failing tool fails the build.
RUN export GOTOOLCHAIN="go${GO_TOOLCHAIN}" GOSUMDB=sum.golang.org \
    && REVISION=$(git rev-parse HEAD) \
    && BRANCH=$(git rev-parse --abbrev-ref HEAD) \
    && LDFLAGS="-X github.com/prometheus/common/version.Version=${VERSION} \
                -X github.com/prometheus/common/version.Revision=${REVISION} \
                -X github.com/prometheus/common/version.Branch=${BRANCH} \
                -X github.com/prometheus/common/version.BuildUser=$(id -un)@$(hostname) \
                -X github.com/prometheus/common/version.BuildDate=$(date -u +%Y%m%d-%H:%M:%S)" \
    && CGO_ENABLED=0 go build -tags "${GOTAGS}" -ldflags "${LDFLAGS}" -o /out/prometheus ./cmd/prometheus \
    && CGO_ENABLED=0 go build -tags "${GOTAGS}" -ldflags "${LDFLAGS}" -o /out/promtool ./cmd/promtool \
    && ldd /out/prometheus 2>&1 | grep -q "Not a valid dynamic program" \
    && go version -m /out/prometheus | grep -q "CGO_ENABLED=0" \
    && /out/prometheus --version 2>&1 \
    && /out/prometheus --version 2>&1 | grep -q "version ${VERSION} (branch: HEAD, revision: ${COMMIT})" \
    && /out/prometheus --version 2>&1 | grep -q "netgo,builtinassets" \
    && /out/promtool --version 2>&1 | grep -q "version ${VERSION}" \
    && mkdir -p /out/skel/prometheus

# =============================================================================
# Stage: test (Class B upstream tests — not part of the shipped image)
# Same checkout + toolchain + build tags as the binaries above.
#   TEST_PKGS: packages to test (default quick subset; ./... = full suite)
#   TEST_RUN:  -run regex; empty means all tests in TEST_PKGS
# =============================================================================
FROM builder AS test
ARG GO_TOOLCHAIN
ARG GOTAGS
ARG TEST_PKGS="./config/... ./promql/parser/..."
ARG TEST_RUN=
ARG TEST_TIMEOUT=30m
# set -o pipefail: without it, `| tee` masks go test failures (busybox ash
# supports pipefail).
RUN set -o pipefail \
    && export GOTOOLCHAIN="go${GO_TOOLCHAIN}" GOSUMDB=sum.golang.org \
    && CGO_ENABLED=0 go test -count=1 -vet=off -timeout "${TEST_TIMEOUT}" \
        -tags "${GOTAGS}" \
        ${TEST_RUN:+-run "${TEST_RUN}"} ${TEST_PKGS} 2>&1 | tee /out/go-test.log

# =============================================================================
# Stage 2: Runtime — distroless static (debian13/trixie), digest-pinned.
# uid 10001 via our own passwd/group (distroless nonroot is 65532). The base already ships
# ca-certificates (TLS roots for scraping/remote-write/alertmanager TLS) and
# tzdata — no apt layer, no RUN (no shell exists in the final stage). Binaries
# are static pure-Go, so no shared libs are copied.
# =============================================================================
FROM gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c

ARG VERSION

LABEL org.opencontainers.image.title="prometheus"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="prometheus ${VERSION} built from source on minimal base"

COPY passwd /etc/passwd
COPY group /etc/group

# Same layout as the official image: binaries in /bin, example config at
# /etc/prometheus/prometheus.yml (scrapes itself), LICENSE + NOTICE at /.
COPY --from=builder /out/prometheus /bin/prometheus
COPY --from=builder /out/promtool  /bin/promtool
COPY --from=builder /src/documentation/examples/prometheus.yml /etc/prometheus/prometheus.yml
COPY --from=builder /src/LICENSE /LICENSE
COPY --from=builder /src/NOTICE  /NOTICE
# Writable TSDB dir owned by uid 10001, built empty in the builder because the
# final stage has no shell to mkdir/chown. Mirrors the official image's chowned
# g+w /prometheus (nobody -> our uid 10001); COPY --chown makes anonymous and
# named volumes mounted at /prometheus inherit uid-10001 ownership, which the
# TSDB persistence + named-volume tests depend on.
COPY --from=builder --chown=10001:10001 /out/skel/prometheus /prometheus

WORKDIR /prometheus

EXPOSE 9090
VOLUME ["/prometheus"]

# No HEALTHCHECK: the final stage has no shell to run a probe, and the official
# image defines none. The functional suite probes the mapped port externally.

# Non-root uid 10001 (official uses busybox nobody = 65534)
USER 10001:10001

# ENTRYPOINT + CMD mirror the official image exactly — flag overrides
# (command=[...flags...]) behave identically on hardened and vanilla.
ENTRYPOINT [ "/bin/prometheus" ]
CMD        [ "--config.file=/etc/prometheus/prometheus.yml", \
             "--storage.tsdb.path=/prometheus" ]
