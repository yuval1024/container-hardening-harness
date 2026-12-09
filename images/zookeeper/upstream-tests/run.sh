#!/bin/bash
# ZooKeeper upstream tests (Class B — surefire in the hardened Dockerfile's
# `test` stage).
#
# ZooKeeper's own suite is the zookeeper-server maven surefire tree; servers
# are embedded in the JVM tests (Class B, in-process — no external-binary
# harness). The `test` stage runs FROM builder: same SHA512-pinned source
# tarball, same temurin-17 toolchain, same ~/.m2 as the artifacts that ship.
# A prefetch layer (test-compile + one tiny class) makes the quick gate run
# fully offline (-o), so it is deterministic across reruns.
#
# Quick mode (default gate): 5 small deterministic unit classes verified
# present at both tags — PathUtilsTest, PathTrieTest, SerializeUtilsTest,
# DataTreeTest, QuorumPeerConfigTest.
# Full mode (--full): the entire zookeeper-server surefire suite. Upstream CI
# shards this across many executors and it takes hours — on-demand only,
# bounded by a 4h in-stage timeout.
#
# After the suite, asserts the shipped image identifies as the tag
# (`zkServer.sh version`).
#
# Usage:
#   ./run.sh <version> <image-dir> [--quick|--full]
#   ./run.sh 3.9.5 ../3.9.5/image --quick
set -euo pipefail
# Registry prefix of the hardened image and of the helper images; `make ... REGISTRY=x`
# exports it. Runs with different REGISTRY values never share a helper tag.
REGISTRY="${REGISTRY:-localhost/safecontainers}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VERSION="${1:?usage: run.sh <version> <image-dir> [--quick|--full]}"
IMAGE_DIR="${2:?usage: run.sh <version> <image-dir> [--quick|--full]}"
MODE="${3:---quick}"
case "$MODE" in
    --quick|--full) ;;
    *) echo "ERROR: unknown mode '$MODE'; usage: run.sh <version> <image-dir> [--quick|--full]" >&2; exit 2 ;;
esac
if [[ $# -gt 3 ]]; then
    echo "ERROR: unexpected arguments after the mode: ${*:4}; usage: run.sh <version> <image-dir> [--quick|--full]" >&2
    exit 2
fi
if [[ ! "$VERSION" =~ ^[0-9]+(\.[0-9]+)+$ ]]; then
    echo "ERROR: '$VERSION' is not a version (digits and dots, for example 1.2.3)" >&2
    exit 2
fi

# Resolve IMAGE_DIR relative to the caller (Makefile passes ../<ver>/image)
case "$IMAGE_DIR" in
    /*) ;;
    *) IMAGE_DIR="$(cd "$IMAGE_DIR" && pwd)" ;;
esac

# A unique directory per run: two runs started in the same second do not share logs.
mkdir -p "$SCRIPT_DIR/results"
RESULTS_DIR="$(mktemp -d "$SCRIPT_DIR/results/$(date -u +%Y%m%d-%H%M%S)-XXXXXX")"

QUICK_RUN="PathUtilsTest,PathTrieTest,SerializeUtilsTest,DataTreeTest,QuorumPeerConfigTest"

if [[ "$MODE" == "--full" ]]; then
    TEST_RUN=""            # empty selector = whole zookeeper-server suite
    TEST_TIMEOUT=14400     # 4h hard cap (bounded time mandatory)
else
    TEST_RUN="$QUICK_RUN"
    TEST_TIMEOUT=1800
fi

echo "=== SafeContainers ZooKeeper Upstream Tests (Class B) ==="
echo "Version: $VERSION | Mode: ${MODE#--} | Image dir: $IMAGE_DIR"
echo "Selector: ${TEST_RUN:-<full zookeeper-server suite>} | Timeout: ${TEST_TIMEOUT}s"
echo "Results: $RESULTS_DIR"

echo "--- surefire in the hardened Dockerfile test stage ---"
# The suite's failure fails this pipeline; keep going so that the identity check and the
# summary still run, then exit with the suite's status.
set +e
docker build \
    --target test \
    --progress plain \
    --build-arg "VERSION=$VERSION" \
    --build-arg "TEST_RUN=$TEST_RUN" \
    --build-arg "TEST_TIMEOUT=$TEST_TIMEOUT" \
    --no-cache-filter test \
    -t "$REGISTRY/zookeeper-upstream-test:$VERSION" \
    "$IMAGE_DIR" 2>&1 | tee "$RESULTS_DIR/surefire.log"
PS=("${PIPESTATUS[@]}"); BUILD_RC=${PS[0]}; [ "$BUILD_RC" -ne 0 ] || BUILD_RC=${PS[1]:-0}  # a failed log write fails the run
set -e

echo ""
echo "--- shipped image version identity ---"
# version_identity <pattern> <docker run arguments...> runs the shipped binary's version probe.
# It fails when `docker run` fails (the error text can contain the tag) and when no output
# line matches <pattern>: an anchored ERE built from VRE, the version with its dots escaped,
# that ends at a boundary, so 2.14.3 never matches 2.14.30. The output is kept in PROBE_OUT.
PROBE_OUT=""
version_identity() {
    local pattern="$1" rc=0
    shift
    PROBE_OUT=$(docker run --rm --network none "$@" 2>&1) || rc=$?
    printf '%s\n' "$PROBE_OUT"
    if [[ $rc -ne 0 ]]; then
        echo "VERSION PROBE FAILED: docker run exited $rc"
        return 1
    fi
    if ! grep -qE -- "$pattern" <<<"$PROBE_OUT"; then
        echo "VERSION MISMATCH: no output line matches: $pattern"
        return 1
    fi
}
VRE="${VERSION//./[.]}"
IDENTITY_RC=0
version_identity "^Apache ZooKeeper, version ${VRE}([^0-9.]|\$)" \
    "${REGISTRY}/zookeeper:${VERSION}-hardened" zkServer.sh version || IDENTITY_RC=1

echo ""
echo "=== surefire exit: $BUILD_RC | version identity exit: $IDENTITY_RC ==="
echo "=== Results: $RESULTS_DIR ==="
if [[ $BUILD_RC -ne 0 ]]; then
    exit "$BUILD_RC"
fi
exit "$IDENTITY_RC"
