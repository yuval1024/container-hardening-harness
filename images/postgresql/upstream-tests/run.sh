#!/bin/bash
# Run pg_regress against a running SafeContainers postgres container.
#
# Usage:
#   ./run.sh localhost/safecontainers/postgresql:18.4-hardened 18.4          # full parallel_schedule
#   ./run.sh localhost/safecontainers/postgresql:18.4-hardened 18.4 --quick  # core subset
set -euo pipefail
# Registry prefix of the hardened image and of the helper images; `make ... REGISTRY=x`
# exports it. Runs with different REGISTRY values never share a helper tag.
REGISTRY="${REGISTRY:-localhost/safecontainers}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
USAGE="usage: run.sh <image> <version> [--quick]"
IMAGE="${1:?$USAGE}"
PG_VERSION="${2:?$USAGE}"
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
if [[ ! "$PG_VERSION" =~ ^[0-9]+(\.[0-9]+)+$ ]]; then
    echo "ERROR: '$PG_VERSION' is not a version (digits and dots, for example 18.4)" >&2
    exit 2
fi

# Pinned tarball SHA256 per supported version (the value the hardened Dockerfile verifies)
case "$PG_VERSION" in
    18.4)  PG_SHA256="81a81ec695fb0c7901407defaa1d2f7973617154cf27ba74e3a7ab8e64436094" ;;
    17.10) PG_SHA256="078a03516dcdbdb705fecaf415ea3d13a956c589e46f09fed68a06fb00598c90" ;;
    16.14) PG_SHA256="f6d077142737920858ce958ccdb75c6ee137a63b5b0853c70693d401ac7e3471" ;;
    *) echo "ERROR: no pinned SHA256 for postgresql ${PG_VERSION} — add it to run.sh" >&2; exit 1 ;;
esac

# A unique directory per run: two runs started in the same second do not share logs.
mkdir -p "$SCRIPT_DIR/results"
RESULTS_DIR="$(mktemp -d "$SCRIPT_DIR/results/$(date -u +%Y%m%d-%H%M%S)-XXXXXX")"
PGPASSWORD="sc-regress-pw"
SERVER="sc-pg-regress-$$"

echo "=== SafeContainers PostgreSQL Upstream Tests (pg_regress, external mode) ==="
echo "Image: $IMAGE | Version: $PG_VERSION | Mode: $MODE"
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
VRE="${PG_VERSION//./[.]}"
version_identity "^postgres \\(PostgreSQL\\) ${VRE}( |\$)" --entrypoint postgres "$IMAGE" --version \
    || exit 1

# A failing pipeline would end the script under pipefail; capture the status instead, so the
# summary always prints and the script exits with the status of the step that failed.
echo ""
echo "--- Building test runner (source at identical patch release) ---"
set +e
docker build \
    --build-arg "PG_VERSION=$PG_VERSION" \
    --build-arg "PG_SHA256=$PG_SHA256" \
    -t "$REGISTRY/postgresql-upstream-tests:$PG_VERSION" \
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

SHARE_DIR="$(mktemp -d)"
cleanup() { docker rm -f "$SERVER" >/dev/null 2>&1 || true; rm -rf "$SHARE_DIR"; }
trap cleanup EXIT

# pg_regress external-mode constraint: COPY FROM '<abs path>' is read by the SERVER
# process, so the suite's data/ files must exist in the server container at the same
# absolute path the runner uses. Extract them from the runner image and mount ro.
CID=$(docker create "$REGISTRY/postgresql-upstream-tests:$PG_VERSION")
docker cp "$CID:/usr/src/postgresql/src/test/regress" "$SHARE_DIR/regress"
docker rm "$CID" >/dev/null
chmod -R a+rX "$SHARE_DIR/regress"

echo "--- Starting server under test (LANG=C, TZ=UTC) ---"
docker run -d --name "$SERVER" \
    -e POSTGRES_PASSWORD="$PGPASSWORD" \
    -e POSTGRES_INITDB_ARGS="--no-locale" \
    -p 127.0.0.1::5432 \
    -v "$SHARE_DIR/regress":/usr/src/postgresql/src/test/regress:ro \
    "$IMAGE" postgres -c timezone=UTC -c max_connections=120 >/dev/null

PORT=$(docker inspect -f '{{(index (index .NetworkSettings.Ports "5432/tcp") 0).HostPort}}' "$SERVER")
for _ in $(seq 1 60); do
    docker exec "$SERVER" pg_isready -U postgres -q 2>/dev/null && break
    sleep 1
done
docker exec "$SERVER" pg_isready -U postgres || { echo "server never became ready"; docker logs "$SERVER" | tail -20; exit 1; }

echo "--- Running pg_regress ($MODE) against 127.0.0.1:$PORT ---"
set +e
docker run --rm --network host \
    -e PGHOST=127.0.0.1 -e PGPORT="$PORT" -e PGUSER=postgres -e PGPASSWORD="$PGPASSWORD" \
    "$REGISTRY/postgresql-upstream-tests:$PG_VERSION" "$MODE" \
    2>&1 | tee "$RESULTS_DIR/output.log"
PS=("${PIPESTATUS[@]}"); EXIT_CODE=${PS[0]}; [ "$EXIT_CODE" -ne 0 ] || EXIT_CODE=${PS[1]:-0}  # a failed log write fails the run
set -e

echo ""
echo "=== Exit code: $EXIT_CODE ==="
echo "=== Results: $RESULTS_DIR ==="
exit "$EXIT_CODE"
