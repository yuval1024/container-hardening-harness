#!/bin/bash
# Run MariaDB's own test suite (mysql-test-run.pl, "mtr") against the exact
# shipped bits.
#
# Class A integration: the hardened Dockerfile exposes an `install-tree` stage
# (FROM scratch) holding the FULL DESTDIR install including mysql-test/ — which
# the runtime image deliberately excludes (CVE surface). We build that stage at
# the identical pinned tag/SHA256 (same builder layers, cache-shared with the
# runtime image), overlay it into a bookworm+perl runner, and run mtr against the
# tree's own binaries: byte-identical to what the runtime image ships (both are
# copied from the same stripped /install).
#
# Usage:
#   ./run.sh localhost/safecontainers/mariadb:11.8.8-hardened 11.8.8            # full --suite=main
#   ./run.sh localhost/safecontainers/mariadb:11.8.8-hardened 11.8.8 --quick    # first 200 main tests
set -euo pipefail
# Registry prefix of the hardened image and of the helper images; `make ... REGISTRY=x`
# exports it. Runs with different REGISTRY values never share a helper tag.
REGISTRY="${REGISTRY:-localhost/safecontainers}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
USAGE="usage: run.sh <image> <version> [--quick]"
IMAGE="${1:?$USAGE}"
VERSION="${2:?$USAGE}"
MODE="${3:-full}"
case "$MODE" in
    full) ;;
    --quick) MODE=quick ;;
    *) echo "ERROR: unknown mode '$MODE'; $USAGE" >&2; exit 2 ;;
esac
if [[ $# -gt 3 ]]; then
    echo "ERROR: unexpected arguments after the mode: ${*:4}; $USAGE" >&2
    exit 2
fi
if [[ ! "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "ERROR: '$VERSION' is not an X.Y.Z version (for example 11.8.8)" >&2
    exit 2
fi

BRANCH="${VERSION%.*}"                 # 11.8.8 -> 11.8 ; 10.11.18 -> 10.11
IMAGE_DIR="$SCRIPT_DIR/../$BRANCH/image"
[[ -d "$IMAGE_DIR" ]] || { echo "ERROR: no version dir for $VERSION at $IMAGE_DIR" >&2; exit 1; }

# A unique directory per run: two runs started in the same second do not share logs.
mkdir -p "$SCRIPT_DIR/results"
RESULTS_DIR="$(mktemp -d "$SCRIPT_DIR/results/$(date -u +%Y%m%d-%H%M%S)-XXXXXX")"
RUNNER="sc-mariadb-test-mtr-$$"

echo "=== SafeContainers MariaDB Upstream Tests (mysql-test-run.pl) ==="
echo "Image: $IMAGE | Version: $VERSION | Mode: $MODE"
echo "Results: $RESULTS_DIR"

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
version_identity "^[^ ]*mariadbd +Ver ${VRE}-MariaDB" --entrypoint mariadbd "$IMAGE" --version \
    || exit 1
printf '%s\n' "$PROBE_OUT" > "$RESULTS_DIR/image-version.txt"

# A failing pipeline would end the script under pipefail; capture the status instead, so the
# summary always prints and the script exits with the status of the step that failed.
build_step() {  # build_step <label> <docker build arguments...>
    local rc
    echo "--- Building $1 ---"
    shift
    set +e
    docker build "$@" 2>&1 | tail -3
    rc=${PIPESTATUS[0]}
    set -e
    if [[ $rc -ne 0 ]]; then
        echo ""
        echo "=== Build exit code: $rc ==="
        echo "=== Results: $RESULTS_DIR ==="
        exit "$rc"
    fi
}
build_step "install-tree stage (identical pinned tag)" \
    --target install-tree -t "$REGISTRY/sc-mariadb-install-tree:$VERSION" "$IMAGE_DIR"
build_step "mtr runner" \
    --build-arg "INSTALL_IMAGE=$REGISTRY/sc-mariadb-install-tree:$VERSION" \
    -t "$REGISTRY/sc-mariadb-mtr:$VERSION" -f "$SCRIPT_DIR/Dockerfile.test" "$SCRIPT_DIR"

cleanup() { docker rm -f "$RUNNER" >/dev/null 2>&1 || true; }
trap cleanup EXIT

TIMEOUT=10800
[[ "$MODE" == quick ]] && TIMEOUT=1800

echo "--- Running mtr ($MODE, timeout ${TIMEOUT}s, --parallel=8 --mem) ---"
set +e
timeout "$TIMEOUT" docker run --rm --name "$RUNNER" --shm-size=8g \
    "$REGISTRY/sc-mariadb-mtr:$VERSION" "$MODE" 2>&1 | tee "$RESULTS_DIR/output.log"
PS=("${PIPESTATUS[@]}"); EXIT_CODE=${PS[0]}; [ "$EXIT_CODE" -ne 0 ] || EXIT_CODE=${PS[1]:-0}  # a failed log write fails the run
set -e

echo ""
echo "=== Exit code: $EXIT_CODE ==="
echo "=== Results: $RESULTS_DIR ==="
exit "$EXIT_CODE"
