# SafeContainers - Apache ZooKeeper 3.9.5
#
# Builds ZooKeeper from the Apache source release tarball (SHA512-pinned) with
# maven (`mvn -DskipTests install`, the build documented in the project README).
# The zookeeper-assembly module produces the same apache-zookeeper-<V>-bin
# distribution layout that the official docker-library image installs prebuilt.
#
# Source pin: apache-zookeeper-3.9.5.tar.gz (SHA512 verified in-build);
# git tag release-3.9.5, peeled commit 293c895a8d966a3ecb92872be4a1daf87d725da2
# (annotated tag — recorded here + BUILD.md for provenance; the tarball is the
# pinned build artifact).
#
# Runtime: debian:bookworm-slim + the Temurin 17 JRE copied from
# eclipse-temurin:17-jre-jammy (the same JRE family/version as the official
# image's base) — dropping the official image's wget/gnupg/dirmngr/gosu/netcat.
# Non-root-only model (mirrors images/mariadb|postgresql): USER zookeeper uid
# 10001, no root+gosu step-down.
#
# Layout mirrors the official image: dist at /apache-zookeeper-<V>-bin, config
# in /conf (ZOOCFGDIR), data in /data, txn logs in /datalog, logs in /logs.
#
# Build:
#   docker build -t localhost/safecontainers/zookeeper:3.9.5-hardened .
#
# Upstream test stage (Class B — surefire subset in the same checkout):
#   docker build --target test --no-cache-filter test .

ARG VERSION=3.9.5

# =============================================================================
# Stage 1: Builder — maven build from the Apache source tarball
# =============================================================================
FROM eclipse-temurin:17-jdk-jammy AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    maven \
    && rm -rf /var/lib/apt/lists/*

ARG VERSION
# archive.apache.org keeps every release, current and superseded.
# downloads.apache.org and dlcdn.apache.org drop a release when a newer one ships.
ARG SOURCE_URL="https://archive.apache.org/dist/zookeeper/zookeeper-${VERSION}/apache-zookeeper-${VERSION}.tar.gz"
ARG SOURCE_SHA512=65beaebcb6ef7f69b844c2f0a59dc4d92f42845bdc3a9ca9fd31fe5927d37bab4e99e7009effd833a833e33e4fc81ba5ca0d23ee3a9cdc1990be8b6fc8fb79b7

WORKDIR /build

RUN curl -fsSL -o src.tar.gz "${SOURCE_URL}" \
    && echo "${SOURCE_SHA512} *src.tar.gz" | sha512sum -c - \
    && mkdir -p src \
    && tar -xzf src.tar.gz -C src --strip-components=1 \
    && rm src.tar.gz

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        cd src && for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            patch -p1 < "$patch" || exit 1; \
        done; \
    fi

# Upstream's own documented build (README.md at the tag): maven, tests skipped
# here (the upstream suite runs in the `test` stage below). `install` (not
# `package`) so reactor artifacts land in ~/.m2 for the per-module test stage.
# No custom compiler/assembly flags — jar bytecode is defined by the pom.
RUN cd src && mvn -B -DskipTests install

# Test-dep prefetch (used by the `test` stage): compile the test tree and run
# one tiny test class so maven caches surefire + its providers + all
# test-scope deps in ~/.m2. The test stage's gate layer then runs fully
# offline (-o) — deterministic even under `--no-cache-filter test` reruns
# (prefetch lives here so the no-cache filter never re-downloads it).
RUN cd src && mvn -B -DskipTests -pl zookeeper-server test-compile \
    && mvn -B -pl zookeeper-server test -Dtest=PathUtilsTest

# Unpack the assembly the build just produced (identical layout to the Apache
# -bin release tarball the official image installs). Drop docs/ (~7MB of
# static HTML, never served) and Windows .cmd scripts.
RUN mkdir /dist \
    && tar -xzf "src/zookeeper-assembly/target/apache-zookeeper-${VERSION}-bin.tar.gz" \
        -C /dist --strip-components=1 \
    && rm -rf /dist/docs \
    && rm -f /dist/bin/*.cmd

# =============================================================================
# Stage 2: test — upstream surefire subset (Class B: same checkout, same
# toolchain, same ~/.m2 as the artifacts that ship). Driven by
# ../../upstream-tests/run.sh via `docker build --target test`.
# =============================================================================
FROM builder AS test

# The temurin-jammy builder's /bin/sh is dash, which has no `set -o pipefail`
# (exit 2), unlike busybox ash. Run the gate under
# bash with pipefail so a surefire failure is not masked by `| tee`.
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# Quick subset (default): small, deterministic, network-free unit classes
# verified present at this tag. Empty TEST_RUN = full zookeeper-server
# surefire suite (hours — on-demand only, see ../../upstream-tests/run.sh).
ARG TEST_RUN="PathUtilsTest,PathTrieTest,SerializeUtilsTest,DataTreeTest,QuorumPeerConfigTest"
ARG TEST_TIMEOUT=1800
RUN mkdir -p /out \
    && cd src \
    && if [ -n "${TEST_RUN}" ]; then \
           timeout "${TEST_TIMEOUT}" mvn -B -o -pl zookeeper-server test \
               -Dtest="${TEST_RUN}" 2>&1 | tee /out/surefire.log; \
       else \
           timeout "${TEST_TIMEOUT}" mvn -B -pl zookeeper-server test \
               2>&1 | tee /out/surefire.log; \
       fi

# =============================================================================
# Stage 3: jre — Temurin 17 JRE donor (same JRE family as the official image)
# =============================================================================
FROM eclipse-temurin:17-jre-jammy AS jre

# =============================================================================
# Stage 4: Runtime
# =============================================================================
FROM debian:bookworm-slim

ARG VERSION

LABEL org.opencontainers.image.title="zookeeper"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="Apache ZooKeeper ${VERSION} built from source on minimal base"

# Same ZOO_* environment contract as the official image (docker-entrypoint.sh
# consumes these to generate zoo.cfg on first start).
ENV ZOO_CONF_DIR=/conf \
    ZOO_DATA_DIR=/data \
    ZOO_DATA_LOG_DIR=/datalog \
    ZOO_LOG_DIR=/logs \
    ZOO_TICK_TIME=2000 \
    ZOO_INIT_LIMIT=5 \
    ZOO_SYNC_LIMIT=2 \
    ZOO_AUTOPURGE_PURGEINTERVAL=0 \
    ZOO_AUTOPURGE_SNAPRETAINCOUNT=3 \
    ZOO_MAX_CLIENT_CNXNS=60 \
    ZOO_STANDALONE_ENABLED=true \
    ZOO_ADMINSERVER_ENABLED=true

# No extra apt packages: the JRE is self-contained (bundled zlib deps satisfied
# by bookworm-slim's zlib1g; TLS roots come from the JRE's own cacerts), bash
# for bin/zk*.sh ships with the base. The official image's wget/gnupg/dirmngr/
# gosu/netcat are deliberately not installed.
RUN set -eux; \
    groupadd -r zookeeper --gid=10001; \
    useradd -r -g zookeeper --uid=10001 zookeeper; \
    mkdir -p /data /datalog /logs /conf; \
    chown zookeeper:zookeeper /data /datalog /logs /conf

# Temurin 17 JRE — same JAVA_HOME layout as the official eclipse-temurin base.
ENV JAVA_HOME=/opt/java/openjdk
COPY --from=jre ${JAVA_HOME} ${JAVA_HOME}

COPY --from=builder --chown=zookeeper:zookeeper /dist /apache-zookeeper-${VERSION}-bin

# Mirror the official image: conf/* moved to /conf (ZOOCFGDIR), dist bin on
# PATH, WORKDIR at the dist root.
RUN mv /apache-zookeeper-${VERSION}-bin/conf/* /conf/ \
    && chown zookeeper:zookeeper /conf/*

ENV PATH=${JAVA_HOME}/bin:${PATH}:/apache-zookeeper-${VERSION}-bin/bin \
    ZOOCFGDIR=/conf

# Run-the-binary assertions in the runtime stage:
# the JVM must start on this base and the shipped build must identify as the
# pinned version.
RUN java -version \
    && zkServer.sh version \
    && zkServer.sh version 2>/dev/null | grep -F "version ${VERSION}"

WORKDIR /apache-zookeeper-${VERSION}-bin

VOLUME ["/data", "/datalog", "/logs"]

EXPOSE 2181 2888 3888 8080

# TCP-connect liveness probe on the client port (bash /dev/tcp — no netcat in
# this image). 4lw `ruok` is not probed: it requires 4lw.commands.whitelist.
# The official image defines no HEALTHCHECK (documented delta).
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/2181"]

# --chmod: executable bit set at COPY time (host checkout modes vary)
COPY --chmod=755 docker-entrypoint.sh /docker-entrypoint.sh

USER zookeeper:zookeeper

ENTRYPOINT ["/docker-entrypoint.sh"]
CMD ["zkServer.sh", "start-foreground"]
