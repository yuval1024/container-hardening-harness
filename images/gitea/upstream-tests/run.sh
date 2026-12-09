#!/bin/bash
# Gitea upstream tests (Class B — in-process go test).
#
# Gitea's own suites run the server IN-PROCESS (tests/integration via
# `make test-sqlite` compiles the test binary from library code; unit tests
# via `make test-backend`) — there is no official harness that drives an
# external gitea binary. Per the Class-B pattern, the upstream suite runs in
# the `test` stage of the hardened Dockerfile itself: same commit-verified
# checkout, same toolchain, same TAGS as the shipped binary by construction.
# The shipped binary's version stamp is asserted separately below.
#
# Quick subset: ./modules/setting/... ./modules/git/...
#   - modules/setting: config-loading unit tests (pure)
#   - modules/git: exercises the real git binary present in the test stage —
#     the same category of git plumbing the runtime image ships
#   Verified offline-deterministic (see ../TESTING.md).
# Full mode: upstream unit scope (`make test-backend`, i.e. all packages
# minus models/migrations + tests/integration) — long; on-demand.
# The full INTEGRATION suite (`make test-sqlite`) is documented on-demand in
# ../TESTING.md and not wired here.
#
# Usage:
#   ./run.sh <version> <image-dir> [--quick]
#   ./run.sh 1.26.4 ../1.26/image/          # full unit scope (long)
#   ./run.sh 1.26.4 ../1.26/image/ --quick  # quick subset (the gate)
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

QUICK_PKGS='./modules/setting/... ./modules/git/...'

TEST_PKGS='FULL'
TEST_TIMEOUT="90m"
if [[ "$MODE" == "--quick" ]]; then
    TEST_PKGS="$QUICK_PKGS"
    TEST_TIMEOUT="30m"
fi

echo "=== SafeContainers Gitea Upstream Tests (Class B) ==="
echo "Version: $VERSION | Mode: ${MODE#--} | Image dir: $IMAGE_DIR"
echo "Packages: $TEST_PKGS"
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
    --build-arg "TEST_TIMEOUT=$TEST_TIMEOUT" \
    --no-cache-filter test \
    -t "$REGISTRY/gitea-upstream-test:$VERSION" \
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
if version_identity "^[Gg]itea version ${VRE} built with " \
    --entrypoint /usr/local/bin/gitea "${REGISTRY}/gitea:${VERSION}-hardened" --version; then
    grep -q "sqlite, sqlite_unlock_notify" <<<"$PROBE_OUT" \
        || { echo "TAGS MISMATCH (expected sqlite, sqlite_unlock_notify in build tags)"; IDENTITY_RC=1; }
else
    IDENTITY_RC=1
fi

echo ""
echo "=== go test exit: $BUILD_RC | version identity exit: $IDENTITY_RC ==="
echo "=== Results: $RESULTS_DIR ==="
if [[ $BUILD_RC -ne 0 ]]; then
    exit "$BUILD_RC"
fi
exit "$IDENTITY_RC"
