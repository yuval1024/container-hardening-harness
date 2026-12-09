#!/bin/bash
# HTTP benchmark for a SafeContainers Caddy image (hardened or vanilla).
#
# Both variants serve the identical mounted Caddyfile (static respond body), so
# the numbers are comparable. Load generator: apache2-utils `ab` in a
# debian:bookworm-slim container on a private docker network — no host ports.
#
# Usage:
#   ./run.sh localhost/safecontainers/caddy:2.11.4-hardened
#   ./run.sh localhost/safecontainers/caddy:2.11.4-vanilla
set -euo pipefail

IMAGE="${1:-safecontainers/caddy:2.11.4-hardened}"
REQUESTS="${2:-20000}"
CONCURRENCY="${3:-50}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
RESULTS_DIR="$SCRIPT_DIR/results/$(date -u +%Y%m%d-%H%M%S)"
mkdir -p "$RESULTS_DIR"

TS="$(date +%s)"
NET="sc-caddy-bench-net-$TS"
SRV="sc-caddy-bench-srv-$TS"
BENCH_IMG="sc-caddy-bench-ab:bookworm"

CADDYFILE="$RESULTS_DIR/Caddyfile.bench"
printf ':80 {\n\trespond "caddy-bench-payload-0123456789abcdef" 200\n}\n' > "$CADDYFILE"
chmod 644 "$CADDYFILE"

cleanup() {
    docker rm -f "$SRV" >/dev/null 2>&1 || true
    docker network rm "$NET" >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "=== SafeContainers Caddy Benchmark ==="
echo "Image: $IMAGE | n=$REQUESTS c=$CONCURRENCY"
echo "Results: $RESULTS_DIR"

# ab runner image (built once, cached)
docker build -q -t "$BENCH_IMG" - <<'EOF'
FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends apache2-utils \
    && rm -rf /var/lib/apt/lists/*
ENTRYPOINT ["ab"]
EOF

docker network create "$NET" >/dev/null
docker run -d --name "$SRV" --network "$NET" \
    -v "$CADDYFILE:/etc/caddy/Caddyfile:ro" \
    "$IMAGE" >/dev/null

echo "--- waiting for caddy ---"
for i in $(seq 1 30); do
    if docker run --rm --network "$NET" "$BENCH_IMG" -n 1 -c 1 "http://$SRV/" >/dev/null 2>&1; then
        echo "ready after ${i}s"
        break
    fi
    sleep 1
done

echo "--- ab -n $REQUESTS -c $CONCURRENCY ---"
docker run --rm --network "$NET" "$BENCH_IMG" \
    -n "$REQUESTS" -c "$CONCURRENCY" -k "http://$SRV/" \
    2>&1 | tee "$RESULTS_DIR/ab.log"
RC=${PIPESTATUS[0]}

echo ""
echo "=== Exit code: $RC ==="
echo "=== Results: $RESULTS_DIR ==="
exit "$RC"
