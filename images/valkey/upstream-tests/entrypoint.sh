#!/bin/bash
# Valkey upstream test entrypoint
#
# Modes:
#   default:  full suite (bounded --clients, hard timeout)
#   --quick:  core unit-test subset (~few min)
#   --host H --port P: external mode against a running server
#
# Parallelism is bounded (--clients, default harness value is 16) and every run
# is wrapped in `timeout` so a jammed suite fails instead of hanging the
# pipeline (a high `prove -j` deadlocked the memcached harness).

set -euo pipefail

cd /valkey

if [[ "${1:-}" == "--quick" ]]; then
    shift
    echo "=== Running quick test subset ==="
    echo "Valkey: $(valkey-server --version)"
    exec timeout 2700 tclsh tests/test_helper.tcl \
        --clients 4 \
        --single unit/auth \
        --single unit/protocol \
        --single unit/keyspace \
        --single unit/scan \
        --single unit/type/string \
        --single unit/type/incr \
        --single unit/type/list \
        --single unit/type/set \
        --single unit/type/zset \
        --single unit/type/hash \
        --single unit/expire \
        --single unit/pubsub \
        "$@"
fi

if [[ "${1:-}" == "--host" ]]; then
    echo "=== Running Valkey tests in EXTERNAL mode ==="
    echo "Connecting to: $2:${4:-6379}"
    exec timeout 10800 tclsh tests/test_helper.tcl "$@"
fi

# Default: embedded mode — full suite with our valkey-server
echo "=== Running Valkey tests in EMBEDDED mode (full suite) ==="
echo "Valkey: $(valkey-server --version)"
exec timeout 10800 tclsh tests/test_helper.tcl --clients 8 "$@"
