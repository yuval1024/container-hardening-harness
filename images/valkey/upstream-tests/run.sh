#!/bin/bash
# Run the official Valkey TCL test suite against a SafeContainers Valkey image
#
# Usage:
#   ./run.sh [<image>] [--quick|--host <host> ...] [<test_helper.tcl options>...]
#   ./run.sh                                                         # default image, full suite
#   ./run.sh localhost/safecontainers/valkey:9.1.0-hardened          # specific image
#   ./run.sh localhost/safecontainers/valkey:9.1.0-hardened --quick  # quick subset
#
# The suite is fetched at the X.Y.Z version in the image tag, and the shipped binary must
# report that version before the suite runs.
set -euo pipefail
# Registry prefix of the hardened image and of the helper images; `make ... REGISTRY=x`
# exports it. Runs with different REGISTRY values never share a helper tag.
REGISTRY="${REGISTRY:-localhost/safecontainers}"
USAGE="usage: run.sh [<image>] [--quick|--host <host> ...] [<test_helper.tcl options>...]"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
IMAGE="${1:-$REGISTRY/valkey:9.1.0-hardened}"
if [[ $# -gt 0 ]]; then
    shift
fi
TEST_ARGS=("$@")
# The first argument selects the mode; test_helper.tcl options may follow it.
case "${TEST_ARGS[0]:-}" in
    ""|--quick|--host) ;;
    *) echo "ERROR: unknown mode '${TEST_ARGS[0]}'; $USAGE" >&2; exit 2 ;;
esac

# Source tree must match the shipped binary's version
if [[ "${IMAGE##*:}" =~ ^([0-9]+\.[0-9]+\.[0-9]+)(-|$) ]]; then
    VALKEY_VERSION="${BASH_REMATCH[1]}"
else
    echo "ERROR: cannot read an X.Y.Z version from the tag of $IMAGE" >&2
    exit 2
fi

# Pinned tag commits (valkey tags are lightweight: tag hash == commit hash;
# verify with `git ls-remote https://github.com/valkey-io/valkey.git`).
case "$VALKEY_VERSION" in
    9.1.0) VALKEY_COMMIT=c9e8005e9d0ec817e26c7db318861cb821409249 ;;
    8.1.8) VALKEY_COMMIT=9b4ab3bed968426c169d0b674d5cd067fa66dfc1 ;;
    *) VALKEY_COMMIT="${VALKEY_COMMIT:?unknown valkey version $VALKEY_VERSION — export VALKEY_COMMIT=<tag commit>}" ;;
esac
RUNNER_TAG="$REGISTRY/valkey-upstream-tests:$VALKEY_VERSION"

# A unique directory per run: two runs started in the same second do not share logs.
mkdir -p "$SCRIPT_DIR/results"
RESULTS_DIR="$(mktemp -d "$SCRIPT_DIR/results/$(date -u +%Y%m%d-%H%M%S)-XXXXXX")"

echo "=== SafeContainers Valkey Upstream Tests ==="
echo "Image: $IMAGE"
echo "Valkey version: $VALKEY_VERSION (commit $VALKEY_COMMIT)"
echo "Args: ${TEST_ARGS[*]:-(embedded mode, full suite)}"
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
VRE="${VALKEY_VERSION//./[.]}"
version_identity "^Valkey server v=${VRE} " --entrypoint valkey-server "$IMAGE" --version || exit 1

# A failing pipeline would end the script under pipefail; capture the status instead, so the
# summary always prints and the script exits with the status of the step that failed.
echo ""
echo "--- Building test runner ---"
set +e
docker build \
    --build-arg "VALKEY_IMAGE=$IMAGE" \
    --build-arg "VALKEY_VERSION=$VALKEY_VERSION" \
    --build-arg "VALKEY_COMMIT=$VALKEY_COMMIT" \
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
