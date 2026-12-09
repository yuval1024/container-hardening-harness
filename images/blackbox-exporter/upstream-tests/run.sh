#!/bin/bash
# blackbox_exporter upstream tests (Class B — in-process go test).
#
# blackbox_exporter's official suite is unit tests only: probers are exercised
# IN-PROCESS against local listeners (httptest servers, local TCP/DNS/gRPC
# servers) — there is no mode that targets an external binary. So the official
# `go test` suite runs inside the hardened Dockerfile's `test` stage: same
# source checkout (commit verified), same GOTOOLCHAIN (pinned from the
# official binary's stamp, cross-checked against .promu.yml), same
# CGO_ENABLED=0 as the shipped binary. Then the shipped binary's version is
# asserted against the tag.
#
# Quick mode adds upstream's own network-test gate: `-short` skips exactly the
# tests that dial external endpoints (TestChooseProtocol → ipv6.google.com;
# TestRedirectToTLSHostWorks → prometheus.io; one proxy test). Everything else
# is local-listener-only — verified offline + deterministic via a
# `--network none` + GOPROXY=off rerun inside the built test-stage image
# (see TESTING.md).
#
# Usage:
#   ./run.sh <version> <image-dir> [--quick]
#   ./run.sh 0.28.0 ../0.28/image/            # full: no -short (3 tests need
#                                             # external network — on-demand)
#   ./run.sh 0.28.0 ../0.28/image/ --quick    # -short ./config/... ./prober/...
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

TEST_PKGS='./config/... ./prober/...'
TEST_SHORT=""
TEST_TIMEOUT="30m"
if [[ "$MODE" == "--quick" ]]; then
    TEST_SHORT="-short"
    TEST_TIMEOUT="20m"
fi

echo "=== SafeContainers blackbox_exporter Upstream Tests (Class B) ==="
echo "Version: $VERSION | Mode: ${MODE#--} | Image dir: $IMAGE_DIR"
echo "Packages: $TEST_PKGS ${TEST_SHORT:+($TEST_SHORT)}"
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
    --build-arg "TEST_SHORT=$TEST_SHORT" \
    --build-arg "TEST_TIMEOUT=$TEST_TIMEOUT" \
    --no-cache-filter test \
    -t "$REGISTRY/blackbox-exporter-upstream-test:$VERSION" \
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
version_identity "^blackbox_exporter, version ${VRE} \\(" \
    "${REGISTRY}/blackbox-exporter:${VERSION}-hardened" --version || IDENTITY_RC=1

echo ""
echo "=== go test exit: $BUILD_RC | version identity exit: $IDENTITY_RC ==="
echo "=== Results: $RESULTS_DIR ==="
if [[ $BUILD_RC -ne 0 ]]; then
    exit "$BUILD_RC"
fi
exit "$IDENTITY_RC"
