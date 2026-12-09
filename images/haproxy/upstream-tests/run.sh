#!/bin/bash
# Run official HAProxy VTest regression tests against a SafeContainers HAProxy image
#
# Usage:
#   ./run.sh [<image>] [--quick|--list]
#   ./run.sh                                                      # default image, full suite
#   ./run.sh localhost/safecontainers/haproxy:3.0.7-hardened      # specific image
#   ./run.sh localhost/safecontainers/haproxy:3.2.5-hardened --quick
#
# The reg-tests are fetched at the X.Y.Z version in the image tag, and the shipped binary
# must report that version before the suite runs.
set -euo pipefail
# Registry prefix of the hardened image and of the helper images; `make ... REGISTRY=x`
# exports it. Runs with different REGISTRY values never share a helper tag.
REGISTRY="${REGISTRY:-localhost/safecontainers}"
USAGE="usage: run.sh [<image>] [--quick|--list]"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
IMAGE="${1:-$REGISTRY/haproxy:3.2.5-hardened}"
if [[ $# -gt 0 ]]; then
    shift
fi
TEST_ARGS=("$@")
case "${TEST_ARGS[0]:-}" in
    ""|--quick|--list) ;;
    *) echo "ERROR: unknown mode '${TEST_ARGS[0]}'; $USAGE" >&2; exit 2 ;;
esac
if [[ ${#TEST_ARGS[@]} -gt 1 ]]; then
    echo "ERROR: unexpected arguments after the mode: ${TEST_ARGS[*]:1}; $USAGE" >&2
    exit 2
fi

# The reg-tests must come from the shipped binary's version
if [[ "${IMAGE##*:}" =~ ^([0-9]+\.[0-9]+\.[0-9]+)(-|$) ]]; then
    HAPROXY_VERSION="${BASH_REMATCH[1]}"
else
    echo "ERROR: cannot read an X.Y.Z version from the tag of $IMAGE" >&2
    exit 2
fi

# Peeled commit of the v<version> tag on git.haproxy.org, per supported version
case "$HAPROXY_VERSION" in
    3.2.5) HAPROXY_COMMIT=ba0fd6b8e7ea4b60610aace0c9c404ee2fe44f51 ;;
    3.0.7) HAPROXY_COMMIT=ce353908f1bc4896e5e2c7d1a9e64c79b3d2adfb ;;
    *) echo "ERROR: no pinned commit for haproxy ${HAPROXY_VERSION} — add it to run.sh" >&2; exit 1 ;;
esac
RUNNER_TAG="$REGISTRY/haproxy-upstream-tests:$HAPROXY_VERSION"

# A unique directory per run: two runs started in the same second do not share logs.
mkdir -p "$SCRIPT_DIR/results"
RESULTS_DIR="$(mktemp -d "$SCRIPT_DIR/results/$(date -u +%Y%m%d-%H%M%S)-XXXXXX")"

echo "=== SafeContainers HAProxy Upstream Tests ==="
echo "Image: $IMAGE"
echo "HAProxy version: $HAPROXY_VERSION"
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
VRE="${HAPROXY_VERSION//./[.]}"
# A git build prints "HAProxy version 3.2.5-<commit> <date>", a release tarball "3.2.5 <date>"
version_identity "^HAProxy version ${VRE}([- ]|\$)" --entrypoint haproxy "$IMAGE" -v || exit 1

# A failing pipeline would end the script under pipefail; capture the status instead, so the
# summary always prints and the script exits with the status of the step that failed.
echo ""
echo "--- Building test runner ---"
set +e
docker build \
    --build-arg "HAPROXY_IMAGE=$IMAGE" \
    --build-arg "HAPROXY_VERSION=$HAPROXY_VERSION" \
    --build-arg "HAPROXY_COMMIT=$HAPROXY_COMMIT" \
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
