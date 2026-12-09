#!/bin/bash
# Traefik upstream tests (Class B fallback — in-process go test).
#
# Traefik's integration/ suite is A-embedded (it execs ../dist/linux/amd64/
# traefik), but the harness runs testcontainers-go against a host docker
# daemon from the host network namespace on fixed host ports, and upstream CI
# shards it 12 ways with a 90-minute timeout per shard — impractical inside
# one runner (see ../TESTING.md). Fallback: run the
# official unit suite inside the hardened Dockerfile's `test` stage — same
# source checkout (pinned-tag commit verified), same GO_VERSION, same
# CGO_ENABLED=0 as the shipped binary. Then assert the shipped binary's
# version stamp equals the tag (ldflags -X pkg/version.Version).
#
# Usage:
#   ./run.sh <version> <image-dir> [--quick]
#   ./run.sh 3.7.6 ../3.7/image/            # full unit scope (./pkg/... ./cmd/...,
#                                           # upstream `make test-unit`; long)
#   ./run.sh 3.7.6 ../3.7/image/ --quick    # quick subset (config/muxer/headers)
set -euo pipefail
# Registry prefix of the hardened image and of the helper images; `make ... REGISTRY=x`
# exports it. Runs with different REGISTRY values never share a helper tag.
REGISTRY="${REGISTRY:-localhost/safecontainers}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VERSION="${1:?usage: run.sh <version> <image-dir> [--quick]}"
IMAGE_DIR="${2:?usage: run.sh <version> <image-dir> [--quick]}"
MODE="${3:-full}"
case "$MODE" in
    full|--quick) ;;
    *) echo "ERROR: unknown mode '$MODE'; usage: run.sh <version> <image-dir> [--quick]" >&2; exit 2 ;;
esac
if [[ $# -gt 3 ]]; then
    echo "ERROR: unexpected arguments after the mode: ${*:4}; usage: run.sh <version> <image-dir> [--quick]" >&2
    exit 2
fi
if [[ ! "$VERSION" =~ ^[0-9]+(\.[0-9]+)+$ ]]; then
    echo "ERROR: '$VERSION' is not a version (digits and dots, for example 1.2.3)" >&2
    exit 2
fi

# Resolve IMAGE_DIR (absolute, or relative to the caller's working directory)
if [[ -d "$IMAGE_DIR" ]]; then
    IMAGE_DIR="$(cd "$IMAGE_DIR" && pwd)"
else
    echo "ERROR: image dir not found: $IMAGE_DIR" >&2
    exit 2
fi

# A unique directory per run: two runs started in the same second do not share logs.
mkdir -p "$SCRIPT_DIR/results"
RESULTS_DIR="$(mktemp -d "$SCRIPT_DIR/results/$(date -u +%Y%m%d-%H%M%S)-XXXXXX")"

# Quick subset: static/dynamic configuration parsing (./pkg/config/...), the
# routing-rule muxers (./pkg/muxer/...), and the headers middleware
# (./pkg/middlewares/headers/...) — deterministic, no docker, no network.
# Full mode is the upstream unit scope (`make test-unit`): ./pkg/... ./cmd/...
# — long; a handful of packages may need outbound network. On-demand.
QUICK_PKGS='./pkg/config/... ./pkg/muxer/... ./pkg/middlewares/headers/...'
QUICK_RUN=''

TEST_PKGS='./pkg/... ./cmd/...'
TEST_RUN=""
TEST_TIMEOUT="60m"
if [[ "$MODE" == "--quick" ]]; then
    TEST_PKGS="$QUICK_PKGS"
    TEST_RUN="$QUICK_RUN"
    TEST_TIMEOUT="15m"
fi

echo "=== SafeContainers Traefik Upstream Tests (Class B fallback) ==="
echo "Version: $VERSION | Mode: ${MODE#--} | Image dir: $IMAGE_DIR"
echo "Packages: $TEST_PKGS ${TEST_RUN:+(-run $TEST_RUN)}"
echo "Results: $RESULTS_DIR"

echo "--- go test in the hardened Dockerfile test stage ---"
# The suite's failure fails this pipeline; keep going so that the identity check and the
# summary still run, then exit with the suite's status.
set +e
docker build \
    --target test \
    --progress plain \
    --build-arg "VERSION=$VERSION" \
    --build-arg "TEST_PKGS=$TEST_PKGS" \
    --build-arg "TEST_RUN=$TEST_RUN" \
    --build-arg "TEST_TIMEOUT=$TEST_TIMEOUT" \
    --no-cache-filter test \
    -t "$REGISTRY/traefik-upstream-test:$VERSION" \
    "$IMAGE_DIR" 2>&1 | tee "$RESULTS_DIR/go-test.log"
PS=("${PIPESTATUS[@]}"); BUILD_RC=${PS[0]}; [ "$BUILD_RC" -ne 0 ] || BUILD_RC=${PS[1]:-0}  # a failed log write fails the run
set -e

echo ""
echo "--- shipped binary version identity ---"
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
version_identity "^Version:[[:space:]]+${VRE}\$" "${REGISTRY}/traefik:${VERSION}-hardened" traefik version \
    || IDENTITY_RC=1

echo ""
echo "=== go test exit: $BUILD_RC | version identity exit: $IDENTITY_RC ==="
echo "=== Results: $RESULTS_DIR ==="
if [[ $BUILD_RC -ne 0 ]]; then
    exit "$BUILD_RC"
fi
exit "$IDENTITY_RC"
