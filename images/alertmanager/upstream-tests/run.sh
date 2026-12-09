#!/bin/bash
# Alertmanager upstream tests (Class B mechanics — go test in the hardened
# Dockerfile's `test` stage).
#
# Runs the official `go test` suite inside the hardened Dockerfile's `test`
# stage: same source checkout (peeled-tag commit verified), same GO_VERSION,
# same CGO_ENABLED=0 and `netgo` build tag as the shipped binaries. Then
# asserts the shipped binary's version equals the tag.
#
# The acceptance suites (test/with_api_v2/acceptance, test/cli/acceptance)
# exec ../../../alertmanager and ../../../amtool from the repo root — the test
# stage links those to the exact /out binaries the runtime stage ships, so
# full mode is embedded Class-A coverage of the shipped bits.
#
# Usage:
#   ./run.sh <version> <image-dir> [--quick]
#   ./run.sh 0.33.0 ../0.33/image/            # full ./... suite (long; includes
#                                             # the acceptance suites)
#   ./run.sh 0.33.0 ../0.33/image/ --quick    # quick subset
#                                             # (./config/... ./dispatch/... ./silence/...)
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

# Quick subset: config parsing/marshalling, dispatch
# grouping/routing, silence store — deterministic, no listeners, no network
# beyond the module cache, ~1 min. Full mode is ./... including the
# acceptance suites (spawn the shipped binaries, bind localhost ports,
# timing-sensitive cluster tests) — on-demand, see ../TESTING.md.
QUICK_PKGS='./config/... ./dispatch/... ./silence/...'
QUICK_RUN=''

TEST_PKGS='./...'
TEST_RUN=""
TEST_TIMEOUT="60m"
if [[ "$MODE" == "--quick" ]]; then
    TEST_PKGS="$QUICK_PKGS"
    TEST_RUN="$QUICK_RUN"
    TEST_TIMEOUT="15m"
fi

echo "=== SafeContainers Alertmanager Upstream Tests (Class B mechanics) ==="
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
    -t "$REGISTRY/alertmanager-upstream-test:$VERSION" \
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
version_identity "^alertmanager, version ${VRE} \\(" "${REGISTRY}/alertmanager:${VERSION}-hardened" --version \
    || IDENTITY_RC=1
version_identity "^amtool, version ${VRE} \\(" \
    --entrypoint /bin/amtool "${REGISTRY}/alertmanager:${VERSION}-hardened" --version || IDENTITY_RC=1

echo ""
echo "=== go test exit: $BUILD_RC | version identity exit: $IDENTITY_RC ==="
echo "=== Results: $RESULTS_DIR ==="
if [[ $BUILD_RC -ne 0 ]]; then
    exit "$BUILD_RC"
fi
exit "$IDENTITY_RC"
