#!/bin/bash
# curl upstream test entrypoint
#
# Modes:
#   --quick:  first 200 test cases (mostly HTTP/FTP tool tests) 
#   default:  full suite minus the documented exclusions
#
# Flags mirror upstream CI (tests/Makefile.am TEST_NF / TEST_CI):
#   -a                    continue after failures
#   -p                    print log contents on failure
#   -n                    no valgrind
#   -j8                   bounded parallelism (high -j deadlocks
#                         harnesses on 96-core hosts; upstream CI uses -j20)
#   ~flaky ~timing-dependent   run but ignore results (upstream's own policy)
#   -c <path>             the shipped curl binary under test
#
# Exclusions (keep in sync with ../TESTING.md "Upstream exclusions"):
#   !SMB   smbserver.py needs python impacket (tests/requirements.txt);
#          not installed in the runner.
set -uo pipefail

cd /usr/src/curl/tests || exit 1

CURL_UT=/usr/local/bin/curl-under-test

echo "=== curl under test: $(${CURL_UT} --version | head -n1) ==="

COMMON=(-a -p -n -j8 -c "$CURL_UT" "~flaky" "~timing-dependent")
EXCLUDE=("!SMB")

if [[ "${1:-}" == "--quick" ]]; then
    shift
    echo "=== Quick subset: tests 1 to 200 ==="
    timeout 1800 perl runtests.pl "${COMMON[@]}" "${EXCLUDE[@]}" "$@" 1 to 200
    rc=$?
else
    echo "=== Full suite (minus exclusions) ==="
    timeout 10800 perl runtests.pl "${COMMON[@]}" "${EXCLUDE[@]}" "$@"
    rc=$?
fi

echo "=== runtests.pl exit code: $rc ==="
exit "$rc"
