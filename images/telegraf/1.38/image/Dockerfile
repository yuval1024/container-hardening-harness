# SafeContainers - Telegraf 1.38
#
# Builds telegraf from source at a pinned tag whose commit hash is verified
# (Chainguard melange "expected-commit" practice). Class-B upstream testing:
# the `test` build stage runs the official `go test` suite on the same
# checkout, toolchain, and CGO setting that produced the shipped binary.
#
# Build:
#   docker build --build-arg VERSION=1.38.4 -t localhost/safecontainers/telegraf:1.38.4-hardened .
#
# Upstream quick tests (Class B):
#   docker build --target test \
#     --build-arg TEST_PKGS='./config/... ./internal/... ./plugins/parsers/json/...' .
#
# Note: the official image (Docker Official `telegraf`, Dockerfile in
# influxdata/influxdata-docker) does not compile — it installs the prebuilt
# release .deb from dl.influxdata.com onto debian bookworm. We build from
# source deliberately, mirroring the release recipe from the repo Makefile at
# this tag: `make telegraf` == CGO_ENABLED=0 go build -tags "" -ldflags
# "-X internal.Commit=<short8> -X internal.Branch=<branch> -X
# internal.Version=<tag minus v>" ./cmd/telegraf. In a detached tag checkout
# the Makefile stamps Branch=HEAD and Commit=<short8> — byte-identical to the
# official binary's version string. See BUILD.md for the full receipt.

ARG VERSION=1.38.4
# Peeled commit of annotated tag v${VERSION} (git ls-remote "refs/tags/v${VERSION}^{}")
ARG COMMIT=c79b06d58e912124624d029a88bbe182254f0ff4
# Release toolchain from scripts/installgo_linux.sh at the tag
# (GO_VERSION="1.26.2"; CI image quay.io/influxdb/telegraf-ci:1.26.2 agrees).
# go.mod's `go 1.26.0` is only the minimum.
ARG GO_TOOLCHAIN=1.26.2
ARG GO_IMAGE=golang:1.26-alpine

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM ${GO_IMAGE} AS builder

# make + git: the build runs the repo's own Makefile target. tzdata: named
# time zones for the test stage (alpine golang images ship none).
RUN apk add --no-cache git make tzdata

ARG VERSION
ARG COMMIT
ARG GO_TOOLCHAIN

WORKDIR /src
RUN git clone --depth 1 --branch "v${VERSION}" https://github.com/influxdata/telegraf.git . \
    && test "$(git rev-parse HEAD)" = "${COMMIT}" \
        || (echo "FATAL: tag v${VERSION} resolved to $(git rev-parse HEAD), expected ${COMMIT}" && exit 1) \
    && grep -q "^GO_VERSION=\"${GO_TOOLCHAIN}\"" scripts/installgo_linux.sh \
        || (echo "FATAL: release toolchain at tag is $(grep '^GO_VERSION=' scripts/installgo_linux.sh), Dockerfile pins ${GO_TOOLCHAIN}" && exit 1)

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            git apply "$patch" || exit 1; \
        done; \
    fi

# Complete the go.sum-pinned module cache up front (test-only dependencies included),
# so the `test` stage below downloads no modules. The stage does not cut the network:
# the quick subset was rerun offline (`--network none`, GOPROXY=off; ../../TESTING.md),
# and parts of the full suite probe local services.
RUN export GOTOOLCHAIN="go${GO_TOOLCHAIN}" && go mod download

# Build via the repo's own Makefile target at the tag (`make telegraf`):
#   CGO_ENABLED=0 go build -tags "$(BUILDTAGS)" -ldflags "$(LDFLAGS)" ./cmd/telegraf
# BUILDTAGS is empty at this tag; LDFLAGS starts from the environment and
# appends -X flags stamping github.com/influxdata/telegraf/internal.
# {Version,Branch,Commit} from the checkout (tag exact-match ->
# Version=1.38.4, detached HEAD -> Branch=HEAD, Commit=short8).
# LDFLAGS="-w -s" in the env mirrors the packaging targets
# (`%.deb %.rpm ...: export LDFLAGS = -w -s` in the Makefile) — the release
# .deb binary the official image installs is stripped (verified with file(1)).
# Static-binary gate: the binary must exist, musl ldd must report "Not a valid
# dynamic program" and the Go build info must record CGO_ENABLED=0. All are
# positive matches, so a missing binary or a failing tool fails the build.
# The same RUN generates the default config like the packaging does (Makefile
# `config` target: telegraf config > etc/telegraf.conf; the official image ships it
# as telegraf.conf and telegraf.conf.sample) and creates the /etc/telegraf skeleton
# with its telegraf.d drop-in dir. The runtime stage has no shell, so the skeleton
# is made here and copied with --chown=10001:10001.
RUN export GOTOOLCHAIN="go${GO_TOOLCHAIN}" LDFLAGS="-w -s" \
    && make telegraf \
    && mkdir -p /out \
    && mv telegraf /out/telegraf \
    && test -x /out/telegraf \
    && ldd /out/telegraf 2>&1 | grep -q "Not a valid dynamic program" \
    && go version -m /out/telegraf | grep -q "CGO_ENABLED=0" \
    && /out/telegraf --version \
    && /out/telegraf --version | grep -qx "Telegraf ${VERSION} (git: HEAD@$(git rev-parse --short=8 HEAD))" \
    && /out/telegraf config > /out/telegraf.conf 2>/dev/null \
    && grep -q '^\[agent\]' /out/telegraf.conf \
    && mkdir -p /out/telegraf-skel/telegraf.d

# =============================================================================
# Stage: test (Class B upstream tests — not part of the shipped image)
# Same checkout + toolchain + CGO_ENABLED=0 as the shipped binary. Upstream's
# own `make test` runs `go test -short -race ./...`; we mirror -short but not
# -race (the race detector needs cgo — the shipped binary is CGO_ENABLED=0).
#   TEST_PKGS: packages to test (default = quick subset; ./... = full)
#   TEST_RUN:  -run regex; empty means all tests in TEST_PKGS
# =============================================================================
FROM builder AS test
ARG GO_TOOLCHAIN
ARG TEST_PKGS="./config/... ./internal/... ./plugins/parsers/json/..."
ARG TEST_RUN=
ARG TEST_TIMEOUT=30m
# set -o pipefail: without it, `| tee` masks go test failures (busybox ash
# supports pipefail).
RUN set -o pipefail \
    && export GOTOOLCHAIN="go${GO_TOOLCHAIN}" \
    && CGO_ENABLED=0 go test -short -count=1 -vet=off -timeout "${TEST_TIMEOUT}" \
        ${TEST_RUN:+-run "${TEST_RUN}"} ${TEST_PKGS} 2>&1 | tee /out/go-test.log

# =============================================================================
# Stage 2: Runtime — distroless static (debian13/trixie), digest-pinned.
# The base already ships ca-certificates (TLS roots for HTTPS inputs/outputs)
# and tzdata (named time zones for cron-style collection windows; the pure
# static Go binary reads the OS zoneinfo) — the exact runtime deps we need — so
# no RUN/apt is needed (and no shell exists to run one). The official image
# additionally ships iputils-ping, snmp, procps, lm-sensors, wget, curl, gnupg
# (exec'd by the ping/snmp/sensors plugins) — deliberately not present here;
# documented delta, see ../../TESTING.md. uid 10001 comes from our own
# passwd/group (distroless nonroot is 65532). Base digest recorded/cosign-
# verified in BUILD.md.
# =============================================================================
FROM gcr.io/distroless/static-debian13:nonroot@sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c

ARG VERSION

LABEL org.opencontainers.image.title="telegraf"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="telegraf ${VERSION} built from source on minimal base"

# Same env as the official image.
ENV TELEGRAF_VERSION=${VERSION}

COPY passwd /etc/passwd
COPY group /etc/group

# /etc/telegraf (+ the telegraf.d drop-in dir) owned by uid 10001, built as an
# empty skeleton in the builder since the final stage has no shell to
# mkdir/chown. Same binary + config paths as the official image (which installs
# the .deb): the shipped default config is the generated sample — all plugins
# commented out, so running without a user config exits "no outputs found"
# exactly like the official image does.
COPY --from=builder --chown=10001:10001 /out/telegraf-skel /etc/telegraf
COPY --from=builder /out/telegraf /usr/bin/telegraf
COPY --from=builder /out/telegraf.conf /etc/telegraf/telegraf.conf
COPY --from=builder /out/telegraf.conf /etc/telegraf/telegraf.conf.sample

# Same as the official image: statsd UDP, socket_listener UDP/TCP defaults.
EXPOSE 8092/udp 8094/tcp 8125/udp

# No HEALTHCHECK: distroless has no shell to run a probe, and the official
# image defines none either. Liveness is exercised functionally — the agent must run to
# expose /metrics. See ../../TESTING.md "Known deltas".

# Non-root uid 10001 as PID 1 (the official image is root at image level and
# drops to telegraf uid 999 via setpriv in its entrypoint — documented delta).
USER 10001:10001

# Distroless has no shell, so the official image's bash wrapper (/entrypoint.sh)
# cannot run here; the binary is the entrypoint. A bare run starts the agent on the
# default config, `--flag` runs `telegraf --flag`, a subcommand runs `telegraf <cmd>`.
# No CMD: telegraf rejects a leading `telegraf` argument ("unknown command
# telegraf"). Sanctioned delta: ../../TESTING.md "Known deltas" #5.
ENTRYPOINT ["/usr/bin/telegraf"]
