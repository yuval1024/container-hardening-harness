# SafeContainers - Gitea 1.25
#
# Builds gitea from source at a pinned, commit-verified tag with upstream's own
# build system, mirroring the official image build (the official gitea/gitea
# image is source-built from the Dockerfile at the tag; 1.25 builds frontend +
# backend in one golang:1.25-alpine3.22 stage via `make clean-all build` — the
# same two make targets are split into two stages here):
#   frontend assets: make frontend (node + pnpm; webpack -> public/assets)
#   backend binary:  make backend with
#                    TAGS="bindata timetzdata sqlite sqlite_unlock_notify"
#                    (CGO auto-enabled by the sqlite tag — mattn/go-sqlite3;
#                    version stamped from `git describe` on the checkout,
#                    same mechanism as the official image build)
# Runtime is debian:bookworm-slim + git + ca-certificates, non-root uid 10001,
# direct gitea entrypoint. The official root variant instead runs s6-svscan as
# root with sshd + su-exec'd gitea (uid 1000) — see ../../TESTING.md "Known
# deltas".
#
# Build:
#   docker build --build-arg VERSION=1.25.5 -t localhost/safecontainers/gitea:1.25.5-hardened .
#
# Upstream quick tests (Class B):
#   docker build --target test .

ARG VERSION=1.25.5
# Commit of annotated tag v${VERSION}, peeled: git ls-remote 'refs/tags/v1.25.5^{}'
ARG COMMIT=f913d90ab664c1deccdfbe8c563abb13e897d62b
# Toolchain truth = release config at the tag: the official Dockerfile builds
# with golang:1.25-alpine3.22, go.mod pins `toolchain go1.25.8`, and the
# official 1.25.5 binary stamps go1.25.8. Exact-patch pin for stamp parity.
ARG GO_IMAGE=golang:1.25.8-bookworm
# Frontend: package.json engines requires node >= 22.6.0; pnpm@10.0.0 is
# pinned by the packageManager field and resolved via corepack. (The official
# image uses alpine's nodejs + `npm install -g pnpm@10`.)
ARG NODE_IMAGE=node:22.23.1-bookworm
# git for the runtime and test stage, built from a pinned source tarball:
# bookworm ships git 2.39, but gitea feature-gates SHA-256 repositories on
# git >= 2.42 (modules/git/git.go SupportHashSha256) and the official image
# ships alpine git 2.49.1 — same version pinned here for capability parity.
ARG GIT_VERSION=2.49.1
ARG GIT_SHA256=310831de967f1c8c5e8ff55f92807dea89f83dc3d3d2a5d16c209bd01a31def1

# =============================================================================
# Stage 1: source — pinned, commit-verified checkout (shared by frontend+builder)
# .git is kept: `make backend` stamps main.Version from `git describe`.
# =============================================================================
FROM ${GO_IMAGE} AS source

ARG VERSION
ARG COMMIT

WORKDIR /src
RUN git clone --depth 1 --branch "v${VERSION}" https://github.com/go-gitea/gitea.git . \
    && test "$(git rev-parse HEAD)" = "${COMMIT}" \
        || (echo "FATAL: tag v${VERSION} resolved to $(git rev-parse HEAD), expected ${COMMIT}" && exit 1)

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            git apply "$patch" || exit 1; \
        done; \
    fi

# =============================================================================
# Stage 2: frontend — web assets (embedded into the binary via the bindata tag)
# `make frontend` = pnpm install --frozen-lockfile (node_modules target) +
# webpack -> public/assets (WEBPACK_DEST = js/index.js + css/index.css).
# =============================================================================
FROM ${NODE_IMAGE} AS frontend

ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
RUN corepack enable

WORKDIR /src
COPY --from=source /src/ ./
RUN make frontend \
    && test -f public/assets/js/index.js \
    && test -f public/assets/css/index.css

# =============================================================================
# Stage: git-builder — pinned git matching the official image's git capability
# (kernel.org tarball, SHA256-verified). Server-side-minimal build:
# NO_PERL/NO_TCLTK/NO_GETTEXT/NO_EXPAT/NO_PYTHON; the https remote helper is
# kept (libcurl) for gitea mirrors/migrations. The upstream test stage and the
# shipped runtime image both copy this stage's /git-install tree.
# =============================================================================
FROM debian:bookworm AS git-builder

ARG GIT_VERSION
ARG GIT_SHA256

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        gcc \
        libc6-dev \
        libcurl4-openssl-dev \
        libssl-dev \
        make \
        xz-utils \
        zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
RUN curl -fsSL -o git.tar.xz "https://mirrors.edge.kernel.org/pub/software/scm/git/git-${GIT_VERSION}.tar.xz" \
    && echo "${GIT_SHA256}  git.tar.xz" | sha256sum -c - \
    && tar -xf git.tar.xz --strip-components=1 \
    && rm git.tar.xz \
    && make -j"$(nproc)" prefix=/usr/local \
        NO_PERL=1 NO_TCLTK=1 NO_GETTEXT=1 NO_EXPAT=1 NO_PYTHON=1 \
        INSTALL_SYMLINKS=1 \
        DESTDIR=/git-install install \
    && /git-install/usr/local/bin/git --version | grep -qF "git version ${GIT_VERSION}"

# =============================================================================
# Stage 3: builder — backend binary (mirrors the official build-env stage:
# same TAGS, same `make backend`, same contrib environment-to-ini build)
# =============================================================================
FROM ${GO_IMAGE} AS builder

ARG VERSION
ARG TAGS="sqlite sqlite_unlock_notify"
ENV TAGS="bindata timetzdata $TAGS"

WORKDIR /src
COPY --from=source /src/ ./
# Pre-download modules (incl. test-only deps) so the test stage below runs
# with zero network fetches.
RUN go mod download
COPY --from=frontend /src/public/assets/ ./public/assets/

RUN make backend \
    && ./gitea --version \
    && ./gitea --version | grep -qE "^[Gg]itea version ${VERSION} built with" \
    && ./gitea --version | grep -q "sqlite, sqlite_unlock_notify"

# Standalone env-config tool, exactly as the official 1.25 Dockerfile builds it.
RUN go build contrib/environment-to-ini/environment-to-ini.go \
    && ./environment-to-ini --help >/dev/null

# =============================================================================
# Stage: test (Class B upstream tests — not part of the shipped image)
# Same checkout + toolchain + TAGS as the shipped binary. modules/git tests
# exercise the real git binary (present in the golang bookworm builder).
#   TEST_PKGS: quick default = ./modules/setting/... ./modules/git/...
#              'FULL' = upstream unit scope (`make test-backend`) — long,
#              on-demand (see ../../TESTING.md)
# set -o pipefail: without it `| tee` masks go test failures. Note: bookworm's
# /bin/sh is dash, which has no pipefail — the stage must run under bash.
# =============================================================================
FROM builder AS test
SHELL ["/bin/bash", "-c"]

ARG GIT_VERSION
ARG TEST_PKGS='./modules/setting/... ./modules/git/...'
ARG TEST_TIMEOUT=30m

# Same pinned git the runtime ships (/usr/local/bin precedes /usr/bin in PATH,
# shadowing the golang image's distro git 2.39).
COPY --from=git-builder /git-install/usr/local/ /usr/local/

# gitea refuses to load settings as root (modules/setting mustNotRunAsRoot),
# so the suite must run as a normal user — like upstream CI, where tests run
# as the OWNER of the checkout. tester must own /src for the same reason:
# gitcmd tests discover /src/.git, and a mismatched owner trips git's
# "dubious ownership" refusal — which can not be config-exempted here because
# gitea spawns git with GIT_CONFIG_NOSYSTEM=1 and its own HOME.
RUN useradd -m -u 1000 tester && mkdir -p /out \
    && chown tester:tester /out && chown -R tester:tester /src
USER tester
ENV GOCACHE=/tmp/go-build-cache

RUN set -o pipefail \
    && git --version | grep -qF "git version ${GIT_VERSION}" \
    && if [ "$TEST_PKGS" = "FULL" ]; then \
           make test-backend GOTESTFLAGS='-count=1' 2>&1 | tee /out/go-test.log; \
       else \
           go test -count=1 -vet=off -timeout "$TEST_TIMEOUT" \
               -tags "$(echo $TAGS | tr ' ' ',')" $TEST_PKGS 2>&1 | tee /out/go-test.log; \
       fi

# =============================================================================
# Stage 4: Runtime
# =============================================================================
FROM debian:bookworm-slim

ARG VERSION

LABEL org.opencontainers.image.title="gitea"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="Gitea ${VERSION} built from source on minimal base"

# Runtime deps: ca-certificates (webhooks/mirrors/OAuth over TLS) + libcurl4
# (linked by the from-source git's https remote helper, used for
# mirrors/migrations). git itself is the pinned from-source build below —
# bookworm's git 2.39 would silently disable SHA-256 repository support and
# drag in the perl stack. The official image adds bash curl gettext linux-pam
# openssh s6 sqlite su-exec gnupg on alpine — all either s6/sshd machinery or
# optional tooling this image does not ship (bookworm-slim already provides
# bash; the sqlite driver is compiled into the gitea binary).
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        libcurl4 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r -g 10001 gitea \
    && useradd -r -u 10001 -g gitea -d /data/git -s /bin/bash gitea \
    && mkdir -p /data/gitea/conf /data/gitea/log /data/git \
    && chown -R gitea:gitea /data

# Pinned from-source git: the git-builder tree the upstream test stage also uses.
COPY --from=git-builder /git-install/usr/local/ /usr/local/
COPY --from=builder /src/gitea /usr/local/bin/gitea
# Standalone tool, same name/location as the official image ships.
COPY --from=builder /src/environment-to-ini /usr/local/bin/environment-to-ini
COPY --chmod=0755 docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

# Run-the-binary assertions in the runtime stage (only shipped libs present):
# gitea version stamp, git version, and the https remote helper's linkage.
ARG GIT_VERSION
# Linkage gate: the binary must exist, ldd must succeed on it and no shared
# library may be reported "not found", so a missing binary or a failing ldd
# fails the build.
RUN /usr/local/bin/gitea --version \
    && /usr/local/bin/gitea --version | grep -qE "^[Gg]itea version ${VERSION} built with" \
    && git --version | grep -qF "git version ${GIT_VERSION}" \
    && test -x /usr/local/libexec/git-core/git-remote-https \
    && libs="$(ldd /usr/local/libexec/git-core/git-remote-https)" \
    && case "$libs" in *"not found"*) false ;; esac

# Same docker defaults as the official root variant's /usr/local/bin/gitea
# wrapper (GITEA_WORK_DIR/GITEA_CUSTOM=/data/gitea), set as ENV so the server
# and `docker exec ... gitea <cmd>` CLI calls resolve the same app.ini.
# HOME=/data/git mirrors the official git user home (gitea writes ~/.gitconfig).
ENV GITEA_WORK_DIR=/data/gitea \
    GITEA_CUSTOM=/data/gitea \
    GITEA_APP_INI=/data/gitea/conf/app.ini \
    HOME=/data/git

# Official image EXPOSEs 22 3000; this image ships no sshd -> 3000 only (delta).
EXPOSE 3000

# Mirrors the official image (VOLUME ["/data"]). Tests/cleanup must remove
# anonymous volumes (docker rm -v).
VOLUME ["/data"]

# The official image defines no HEALTHCHECK (upstream hint
# HEALTH-CHECK-ENDPOINT: "no clear definition of health"); we add a neutral
# TCP-connect probe on the configured HTTP port (documented delta).
HEALTHCHECK --interval=30s --timeout=3s --start-period=15s --retries=3 \
    CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/${GITEA__server__HTTP_PORT:-${HTTP_PORT:-3000}}"]

USER gitea:gitea
WORKDIR /data/gitea

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["gitea", "web"]
