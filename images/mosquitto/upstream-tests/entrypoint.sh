#!/bin/bash
# Mosquitto upstream test entrypoint
#
# Modes:
#   default:  full test/broker suite (ptest driver: bounded parallelism of 20,
#             up to 5 retries per test, 3-minute per-test timeout)
#   --quick:  core subset (connect, auth-deny, qos1/qos2 pub/sub, retain,
#             clean-session, will, TLS, v5 properties), run serially
set -uo pipefail

cd /usr/src/mosquitto/test/broker || exit 1

# Tests skipped because they exercise build/network features our runner or the
# official-image build flags do not provide. Reviewed 2026-07-04; keep in sync
# with ../TESTING.md "Upstream skip list". (Empty — release builds
# with the official image's flag set need no skips; the list and the
# comment-out mechanism below stay in place for future branches.)
SKIP_TESTS=(
)

echo "=== broker under test: $(../../src/mosquitto -h 2>/dev/null | head -n1) ==="

for t in "${SKIP_TESTS[@]}"; do
    # Comment the test out of the ptest list; works for both the 2.0 and 2.1
    # test.py shapes: (N, './name.py'),
    sed -i "s|^\(\s*([0-9]\+, '\./${t}'),\)|# SC-SKIP \1|" test.py \
        && echo "skipped: ${t}"
done

if [[ "${1:-}" == "--quick" ]]; then
    QUICK_TESTS=(
        01-connect-allow-anonymous.py
        01-connect-uname-password-denied.py
        02-subpub-qos1.py
        02-subpub-qos2.py
        03-publish-qos1.py
        04-retain-qos0.py
        05-clean-session-qos1.py
        07-will-qos0.py
        08-ssl-connect-cert-auth.py
        12-prop-response-topic.py
    )
    echo "=== Quick subset (${#QUICK_TESTS[@]} tests, serial) ==="
    rc=0
    for t in "${QUICK_TESTS[@]}"; do
        echo "--- ${t}"
        if ! timeout 120 python3 "./${t}"; then
            echo "FAIL: ${t}"
            rc=1
        fi
    done
    echo "=== quick subset exit code: $rc ==="
    exit "$rc"
fi

echo "=== Running full test/broker suite (ptest: max 20 parallel, 5 retries, 180s/test cap) ==="
rc=0

# 2.0's `make ptest` runs msg_sequence_test.py as a separate step (2.1 lists
# it inside test.py) — run it explicitly when test.py doesn't cover it.
if [[ -f msg_sequence_test.py ]] && ! grep -q "msg_sequence_test.py" test.py; then
    echo "--- msg_sequence_test.py (separate step on this branch)"
    if ! timeout 120 python3 ./msg_sequence_test.py; then
        echo "FAIL: msg_sequence_test.py"
        rc=1
    fi
fi

timeout 5400 ./test.py || rc=$?
echo "=== broker suite exit code: $rc ==="
exit "$rc"
