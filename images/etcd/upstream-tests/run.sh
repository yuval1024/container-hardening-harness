#!/bin/bash
# etcd upstream tests (Class B — in-process go test).
#
# Runs the official per-module `go test -short` unit suite inside the hardened
# Dockerfile's `test` stage: same source checkout (peeled-tag commit verified),
# same GO_VERSION, same CGO setting as the shipped binaries. etcd is a
# multi-module repo (no go.work at either tag), so packages are tested per
# module, mirroring upstream's unit pass (scripts/test.sh run_unit_tests:
# GOLANG_TEST_SHORT=true go test -short). Then asserts the shipped binaries'
# version stamps equal the tag.
#
# etcd also has Class-A harnesses that drive the real binary
# (`make test-e2e` in tests/e2e); those suites are heavy (hours, flake budget)
# and are documented as on-demand in ../TESTING.md — run them via upstream's
# own Makefile against the pinned checkout when needed.
#
# Usage:
#   ./run.sh <version> <image-dir> [--quick]
#   ./run.sh 3.6.13 ../3.6/image/            # full unit pass (all modules)
#   ./run.sh 3.6.13 ../3.6/image/ --quick    # quick subset (server/etcdserver + client)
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

# Quick subset : the server's etcdserver tree plus
# the client modules — deterministic unit tests, no external services.
# Full mode = upstream's whole unit pass module set (api, pkg, client/*,
# server, etcdutl, etcdctl — everything scripts/test.sh unit_pass covers except
# the tests/ and tools/ modules, which host integration/e2e harnesses).
QUICK_MODULES="server=./etcdserver/... client/v3=./... client/pkg=./..."
FULL_MODULES="api=./... pkg=./... client/pkg=./... client/v3=./... server=./... etcdutl=./... etcdctl=./..."
case "$VERSION" in
    3.5.*)  # release-3.5 still carries the deprecated client/v2 module
        QUICK_MODULES="$QUICK_MODULES client/v2=./..."
        FULL_MODULES="$FULL_MODULES client/v2=./..."
        ;;
esac

TEST_MODULES="$FULL_MODULES"
TEST_TIMEOUT="30m"
if [[ "$MODE" == "--quick" ]]; then
    TEST_MODULES="$QUICK_MODULES"
    TEST_TIMEOUT="15m"
fi

echo "=== SafeContainers etcd Upstream Tests (Class B) ==="
echo "Version: $VERSION | Mode: ${MODE#--} | Image dir: $IMAGE_DIR"
echo "Modules: $TEST_MODULES"
echo "Results: $RESULTS_DIR"

echo "--- go test in the hardened Dockerfile test stage ---"
# The suite's failure fails this pipeline; keep going so that the identity check and the
# summary still run, then exit with the suite's status.
set +e
docker build \
    --target test \
    --progress plain \
    --build-arg "VERSION=$VERSION" \
    --build-arg "TEST_MODULES=$TEST_MODULES" \
    --build-arg "TEST_TIMEOUT=$TEST_TIMEOUT" \
    --no-cache-filter test \
    -t "$REGISTRY/etcd-upstream-test:$VERSION" \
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
version_identity "^etcd Version: ${VRE}\$" "${REGISTRY}/etcd:${VERSION}-hardened" etcd --version || IDENTITY_RC=1
version_identity "^etcdctl version: ${VRE}\$" "${REGISTRY}/etcd:${VERSION}-hardened" etcdctl version \
    || IDENTITY_RC=1

echo ""
echo "=== go test exit: $BUILD_RC | version identity exit: $IDENTITY_RC ==="
echo "=== Results: $RESULTS_DIR ==="
if [[ $BUILD_RC -ne 0 ]]; then
    exit "$BUILD_RC"
fi
exit "$IDENTITY_RC"
