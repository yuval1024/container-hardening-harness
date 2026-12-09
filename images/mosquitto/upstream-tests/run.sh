#!/bin/bash
# Run the official mosquitto test/broker suite against a SafeContainers image
#
# Usage:
#   ./run.sh [<image>] [--quick]
#   ./run.sh                                                          # default image, full suite
#   ./run.sh localhost/safecontainers/mosquitto:2.0.22-hardened       # specific image
#   ./run.sh localhost/safecontainers/mosquitto:2.1.2-hardened --quick
#
# The suite is fetched at the X.Y.Z version in the image tag, and the shipped binary must
# report that version before the suite runs.
set -euo pipefail
# Registry prefix of the hardened image and of the helper images; `make ... REGISTRY=x`
# exports it. Runs with different REGISTRY values never share a helper tag.
REGISTRY="${REGISTRY:-localhost/safecontainers}"
USAGE="usage: run.sh [<image>] [--quick]"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
IMAGE="${1:-$REGISTRY/mosquitto:2.1.2-hardened}"
if [[ $# -gt 0 ]]; then
    shift
fi
TEST_ARGS=("$@")
case "${TEST_ARGS[0]:-}" in
    ""|--quick) ;;
    *) echo "ERROR: unknown mode '${TEST_ARGS[0]}'; $USAGE" >&2; exit 2 ;;
esac
if [[ ${#TEST_ARGS[@]} -gt 1 ]]; then
    echo "ERROR: unexpected arguments after the mode: ${TEST_ARGS[*]:1}; $USAGE" >&2
    exit 2
fi

# Source tree must match the shipped binary's version
if [[ "${IMAGE##*:}" =~ ^([0-9]+\.[0-9]+\.[0-9]+)(-|$) ]]; then
    MOSQUITTO_VERSION="${BASH_REMATCH[1]}"
else
    echo "ERROR: cannot read an X.Y.Z version from the tag of $IMAGE" >&2
    exit 2
fi

# Pinned tarball SHA256 per supported version (same pins as the image builds;
# GPG-verified, see <version>/BUILD.md).
case "$MOSQUITTO_VERSION" in
    2.1.2)  MOSQUITTO_SHA256="fd905380691ac65ea5a93779e8214941829e3d6e038d5edff9eac5fd74cbed02" ;;
    2.0.22) MOSQUITTO_SHA256="2f752589ef7db40260b633fbdb536e9a04b446a315138d64a7ff3c14e2de6b68" ;;
    *) echo "ERROR: no pinned tarball SHA256 for version ${MOSQUITTO_VERSION} — add it here and to BUILD.md" >&2; exit 1 ;;
esac
RUNNER_TAG="$REGISTRY/mosquitto-upstream-tests:$MOSQUITTO_VERSION"

# A unique directory per run: two runs started in the same second do not share logs.
mkdir -p "$SCRIPT_DIR/results"
RESULTS_DIR="$(mktemp -d "$SCRIPT_DIR/results/$(date -u +%Y%m%d-%H%M%S)-XXXXXX")"

echo "=== SafeContainers Mosquitto Upstream Tests ==="
echo "Image: $IMAGE"
echo "Version: $MOSQUITTO_VERSION"
echo "Args: ${TEST_ARGS[*]:-(full suite)}"
echo "Results: $RESULTS_DIR"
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
VRE="${MOSQUITTO_VERSION//./[.]}"
# `mosquitto -h` prints the line "mosquitto version X.Y.Z" and exits 0 on both branches
version_identity "^mosquitto version ${VRE}\$" --entrypoint /usr/sbin/mosquitto "$IMAGE" -h \
    || exit 1

# A failing pipeline would end the script under pipefail; capture the status instead, so the
# summary always prints and the script exits with the status of the step that failed.
echo ""
echo "--- Building test runner ---"
set +e
docker build \
    --build-arg "MOSQUITTO_IMAGE=$IMAGE" \
    --build-arg "MOSQUITTO_VERSION=$MOSQUITTO_VERSION" \
    --build-arg "MOSQUITTO_SHA256=$MOSQUITTO_SHA256" \
    -t "$RUNNER_TAG" \
    -f "$SCRIPT_DIR/Dockerfile.test" \
    "$SCRIPT_DIR" 2>&1 | tee "$RESULTS_DIR/build.log"
PS=("${PIPESTATUS[@]}"); BUILD_RC=${PS[0]}; [ "$BUILD_RC" -ne 0 ] || BUILD_RC=${PS[1]:-0}  # a failed log write fails the run
set -e
if [[ $BUILD_RC -ne 0 ]]; then
    echo ""
    echo "=== Runner build exit code: $BUILD_RC ==="
    echo "=== Results: $RESULTS_DIR ==="
    exit "$BUILD_RC"
fi

echo ""
echo "--- Running tests ---"
set +e
docker run --rm \
    --tmpfs /tmp:exec \
    "$RUNNER_TAG" \
    "${TEST_ARGS[@]}" \
    2>&1 | tee "$RESULTS_DIR/output.log"
PS=("${PIPESTATUS[@]}"); EXIT_CODE=${PS[0]}; [ "$EXIT_CODE" -ne 0 ] || EXIT_CODE=${PS[1]:-0}  # a failed log write fails the run
set -e

echo ""
echo "=== Exit code: $EXIT_CODE ==="
echo "=== Results: $RESULTS_DIR ==="
exit "$EXIT_CODE"
