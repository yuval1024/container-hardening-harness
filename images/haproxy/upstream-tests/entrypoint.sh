#!/bin/bash
# HAProxy upstream test entrypoint
#
# Modes:
#   (default)   Run the full VTest regression suite
#   --quick     Run reg-tests/http-rules, reg-tests/checks and reg-tests/connection
#   --list      List the reg-test directories
#
# Exit status: 0 when no test failed, or when every failed test is listed for this
# haproxy branch in /expected-failures.txt. Non-zero when a test outside that list
# failed, or when the suite did not produce its summary line.
set -uo pipefail

cd /haproxy || exit 2

HAPROXY=/usr/local/sbin/haproxy
LOG=/tmp/reg-tests.log
EXPECTED=/expected-failures.txt

case "${1:-}" in
    --list)
        echo "=== Available test directories ==="
        ls -d reg-tests/*/
        exit 0
        ;;
    --quick)
        echo "=== Quick mode: running core regression tests ==="
        # REG_TEST_FILES is the variable the haproxy Makefile passes to
        # scripts/run-regtests.sh.
        VTEST_PROGRAM=/usr/local/bin/vtest \
        make reg-tests \
            HAPROXY_PROGRAM="$HAPROXY" \
            REG_TEST_FILES="reg-tests/http-rules reg-tests/checks reg-tests/connection" \
            2>&1 | tee "$LOG"
        PS=("${PIPESTATUS[@]}"); rc=${PS[0]}; [ "$rc" -ne 0 ] || rc=${PS[1]:-0}  # a failed log write fails the run
        ;;
    "")
        echo "=== Full VTest regression suite ==="
        VTEST_PROGRAM=/usr/local/bin/vtest \
        make reg-tests \
            HAPROXY_PROGRAM="$HAPROXY" \
            2>&1 | tee "$LOG"
        PS=("${PIPESTATUS[@]}"); rc=${PS[0]}; [ "$rc" -ne 0 ] || rc=${PS[1]:-0}  # a failed log write fails the run
        ;;
    *)
        echo "ERROR: unknown argument: $1 (use --quick, --list or no argument)" >&2
        exit 2
        ;;
esac

if ! grep -qE '^[0-9]+ tests failed, [0-9]+ tests skipped, [0-9]+ tests passed' "$LOG"; then
    echo "ERROR: the suite printed no summary line (make exit status $rc)" >&2
    [ "$rc" -ne 0 ] && exit "$rc"
    exit 1
fi

if [ "$rc" -eq 0 ]; then
    exit 0
fi

# make failed: accept only failures that are listed for this branch.
BRANCH="$("$HAPROXY" -v | sed -nE '1s/^HAProxy version ([0-9]+\.[0-9]+)\..*/\1/p')"
FAILED="$(sed -nE 's/.*TEST ([^ ]+\.vtc) FAILED.*/\1/p' "$LOG" | sort -u)"
if [ -z "$FAILED" ]; then
    echo "ERROR: make reg-tests exited $rc but no failed test was reported" >&2
    exit "$rc"
fi

unexpected=0
echo ""
echo "=== Failed tests (haproxy ${BRANCH:-unknown branch}) ==="
while IFS= read -r t; do
    if grep -qxF "$BRANCH $t" "$EXPECTED"; then
        echo "expected failure:   $t"
    else
        echo "UNEXPECTED failure: $t"
        unexpected=$((unexpected + 1))
    fi
done <<< "$FAILED"

if [ "$unexpected" -ne 0 ]; then
    echo "=== $unexpected unexpected failure(s) ==="
    exit 1
fi
echo "=== all failures are listed in expected-failures.txt ==="
exit 0
