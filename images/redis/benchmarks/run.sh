#!/bin/bash
# Run memtier_benchmark and redis-benchmark against a SafeContainers Redis image
#
# The server and the load generator run on a private docker network: no host
# port is published.
#
# Usage:
#   ./run.sh localhost/safecontainers/redis:7.4.8-hardened                  # default workload
#   ./run.sh localhost/safecontainers/redis:7.4.8-hardened --hide-histogram # extra memtier args
#
# Environment:
#   TEST_TIME       memtier run time in seconds (default 15)
#   MEMTIER_IMAGE   load generator image (default: the digest pinned below)
set -euo pipefail

IMAGE="${1:?usage: run.sh <image> [memtier_benchmark args...]}"
shift
EXTRA_ARGS=("$@")

TEST_TIME="${TEST_TIME:-15}"
# redislabs/memtier_benchmark, pinned by digest (resolved 2026-12-08)
MEMTIER_IMAGE="${MEMTIER_IMAGE:-redislabs/memtier_benchmark@sha256:f7bf8bb665100443e5737a02cf0ce0566d731084aafd2fe76d5e3a38f3a95d7b}"

TS="$(date +%s)-$$"
NET="sc-redis-bench-net-$TS"
SRV="sc-redis-bench-srv-$TS"
RESULTS_DIR="$(cd "$(dirname "$0")" && pwd)/results/$(date -u +%Y%m%d-%H%M%S)"
mkdir -p "$RESULTS_DIR"

cleanup() {
    docker rm -f "$SRV" >/dev/null 2>&1 || true
    docker network rm "$NET" >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "=== SafeContainers Redis Benchmark ==="
echo "Image: $IMAGE"
echo "Results: $RESULTS_DIR"
echo ""

echo "--- Starting Redis ---"
docker network create "$NET" >/dev/null
docker run -d --name "$SRV" --network "$NET" "$IMAGE" --protected-mode no >/dev/null

echo "--- Waiting for Redis ---"
ready=0
for i in $(seq 1 30); do
    if docker exec "$SRV" redis-cli ping 2>/dev/null | grep -q PONG; then
        echo "Redis ready after ${i}s"
        ready=1
        break
    fi
    sleep 1
done
if [ "$ready" -ne 1 ]; then
    echo "ERROR: Redis did not answer PING within 30s" >&2
    docker logs "$SRV" 2>&1 | tail -20 >&2
    exit 1
fi

echo ""
echo "--- Running memtier_benchmark ---"
docker run --rm --network "$NET" \
    "$MEMTIER_IMAGE" \
    -s "$SRV" -p 6379 \
    -t 4 -c 25 --test-time="$TEST_TIME" \
    --ratio=1:1 --pipeline=10 \
    --key-pattern=R:R --data-size=256 \
    --print-percentiles=50,90,95,99,99.9 \
    ${EXTRA_ARGS:+"${EXTRA_ARGS[@]}"} \
    2>&1 | tee "$RESULTS_DIR/memtier.log"
EXIT_CODE=${PIPESTATUS[0]}

echo ""
echo "--- Running redis-benchmark (built-in) ---"
docker exec "$SRV" redis-benchmark -q -n 100000 -c 50 \
    2>&1 | tee "$RESULTS_DIR/redis-benchmark.log"

echo ""
echo "=== Exit code: $EXIT_CODE ==="
echo "=== Results: $RESULTS_DIR ==="
exit "$EXIT_CODE"
