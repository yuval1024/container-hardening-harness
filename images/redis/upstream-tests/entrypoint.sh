#!/bin/bash
# Redis upstream test entrypoint
#
# Modes:
#   Embedded (default): uses our redis-server binary, full suite
#   Quick:    ./entrypoint.sh --quick  (subset of unit tests)
#   External: ./entrypoint.sh --host 127.0.0.1 --port 6379

set -euo pipefail

cd /redis

# If --quick flag, run a subset of fast unit tests
if [[ "${1:-}" == "--quick" ]]; then
    shift
    echo "=== Running quick test subset ==="
    echo "Redis: $(redis-server --version)"
    tclsh tests/test_helper.tcl \
        --single unit/auth \
        --single unit/protocol \
        --single unit/keyspace \
        --single unit/scan \
        --single unit/type/string \
        --single unit/type/list \
        --single unit/type/set \
        --single unit/type/zset \
        --single unit/type/hash \
        --single unit/expire \
        --single unit/pubsub \
        "$@"
    exit $?
fi

# If --host is passed, run in external mode
if [[ "${1:-}" == "--host" ]]; then
    echo "=== Running Redis tests in EXTERNAL mode ==="
    echo "Connecting to: $2:${4:-6379}"
    tclsh tests/test_helper.tcl "$@"
    exit $?
fi

# Default: embedded mode — run full suite with our redis-server
echo "=== Running Redis tests in EMBEDDED mode ==="
echo "Redis: $(redis-server --version)"
exec tclsh tests/test_helper.tcl "$@"
