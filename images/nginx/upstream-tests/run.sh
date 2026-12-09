#!/bin/bash
# Run official nginx-tests against a SafeContainers nginx image
#
# Usage:
#   ./run.sh localhost/safecontainers/nginx:1.28.3-hardened                    # full suite
#   ./run.sh localhost/safecontainers/nginx:1.28.3-hardened proxy.t rewrite.t  # specific tests
#
# The suite (https://github.com/nginx/nginx-tests) has no release tags, so it is
# pinned to a commit: NGINX_TESTS_COMMIT below. Results in ../TESTING.md name the
# commit they were measured with. To move the pin, change the value here and in
# ../TESTING.md, then re-run the full suite on every version.
set -euo pipefail
# Registry prefix of the hardened image and of the helper images; `make ... REGISTRY=x`
# exports it. Runs with different REGISTRY values never share a helper tag.
REGISTRY="${REGISTRY:-localhost/safecontainers}"

USAGE="usage: run.sh <image> [test.t ...]"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
IMAGE="${1:?$USAGE}"
shift

NGINX_TESTS_REPO=https://github.com/nginx/nginx-tests.git
NGINX_TESTS_COMMIT="${NGINX_TESTS_COMMIT:-4637eacdafc18bc1e806e4b379dc2da748630b1b}"

# Remaining args are test files to run; this runner has no modes.
TEST_ARGS=("$@")
case "${TEST_ARGS[0]:-}" in
    --*) echo "ERROR: unknown mode '${TEST_ARGS[0]}' (this runner takes test files only); $USAGE" >&2; exit 2 ;;
esac

# The binary under test must report the X.Y.Z version in the image tag
if [[ "${IMAGE##*:}" =~ ^([0-9]+\.[0-9]+\.[0-9]+)(-|$) ]]; then
    NGINX_VERSION="${BASH_REMATCH[1]}"
else
    echo "ERROR: cannot read an X.Y.Z version from the tag of $IMAGE" >&2
    exit 2
fi
RUNNER_TAG="$REGISTRY/nginx-upstream-tests:$NGINX_VERSION"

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
VRE="${NGINX_VERSION//./[.]}"
version_identity "^nginx version: nginx/${VRE}\$" --entrypoint nginx "$IMAGE" -v || exit 1
echo ""

# Fetch the test repo at the pinned commit (first use, or after the pin moved)
TESTS_DIR="$SCRIPT_DIR/nginx-tests"
if [ ! -d "$TESTS_DIR/.git" ]; then
    echo "--- Fetching nginx-tests at $NGINX_TESTS_COMMIT ---"
    git init -q "$TESTS_DIR"
    git -C "$TESTS_DIR" remote add origin "$NGINX_TESTS_REPO"
fi
if [ "$(git -C "$TESTS_DIR" rev-parse HEAD 2>/dev/null || true)" != "$NGINX_TESTS_COMMIT" ]; then
    git -C "$TESTS_DIR" fetch -q --depth 1 origin "$NGINX_TESTS_COMMIT"
    git -C "$TESTS_DIR" checkout -q --detach FETCH_HEAD
fi
GOT_COMMIT="$(git -C "$TESTS_DIR" rev-parse HEAD)"
if [ "$GOT_COMMIT" != "$NGINX_TESTS_COMMIT" ]; then
    echo "ERROR: nginx-tests is at $GOT_COMMIT, expected $NGINX_TESTS_COMMIT" >&2
    exit 1
fi

# A unique directory per run: two runs started in the same second do not share logs.
mkdir -p "$SCRIPT_DIR/results"
RESULTS_DIR="$(mktemp -d "$SCRIPT_DIR/results/$(date -u +%Y%m%d-%H%M%S)-XXXXXX")"

echo "=== SafeContainers Nginx Upstream Tests ==="
echo "Image: $IMAGE (nginx $NGINX_VERSION)"
echo "nginx-tests: $NGINX_TESTS_COMMIT"
echo "Tests: ${TEST_ARGS[*]:-.  (all)}"
echo "Results: $RESULTS_DIR"
echo ""

# A failing pipeline would end the script under pipefail; capture the status instead, so the
# summary always prints and the script exits with the status of the step that failed.
echo "--- Building test runner ---"
set +e
docker build \
    --build-arg "NGINX_IMAGE=$IMAGE" \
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

# The tests run as root (they bind ports and manage processes), on a tmpfs.
# ENTRYPOINT is ["prove", "--timer"] and CMD ["-j4", "."]; test files replace the CMD.
set +e
if [ ${#TEST_ARGS[@]} -gt 0 ]; then
    docker run --rm \
        --cap-add NET_ADMIN \
        --tmpfs /tmp:exec \
        "$RUNNER_TAG" \
        "${TEST_ARGS[@]}" \
        2>&1 | tee "$RESULTS_DIR/output.log"
else
    docker run --rm \
        --cap-add NET_ADMIN \
        --tmpfs /tmp:exec \
        "$RUNNER_TAG" \
        2>&1 | tee "$RESULTS_DIR/output.log"
fi
PS=("${PIPESTATUS[@]}"); EXIT_CODE=${PS[0]}; [ "$EXIT_CODE" -ne 0 ] || EXIT_CODE=${PS[1]:-0}  # a failed log write fails the run
set -e

echo ""
echo "=== Exit code: $EXIT_CODE ==="
echo "=== Results: $RESULTS_DIR ==="
exit "$EXIT_CODE"
