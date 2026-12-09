#!/bin/bash
# mtr entrypoint.
#   arg1: "quick" (first 200 main-suite tests, deterministic sorted order) or
#         "full" (entire --suite=main). Full mode is on-demand — see TESTING.md.
#
# Bounded parallelism (--parallel=8) + in-memory vardir (--mem; run.sh provides
# --shm-size). --force + --max-test-fail=0 = never stop on a failure, report all.
set -euo pipefail

MODE="${1:-full}"
# 10.11 installs mysql-test/; 11.x renamed the installed dir to mariadb-test/
cd /opt/mariadb/mysql-test 2>/dev/null || cd /opt/mariadb/mariadb-test
MTR=mysql-test-run.pl
[[ -f "$MTR" ]] || MTR=mariadb-test-run.pl

ARGS=(
    --force
    --max-test-fail=0
    --parallel=8
    --mem
)

# Sanctioned skips (documented with reasons in ../TESTING.md "Upstream suite"):
#   main.mysqldump / main.mysql_upgrade-6984 / main.plugin_load(_option) etc. are
#   not skipped — keep this list empty unless TESTING.md documents an entry.
SKIP_RE=""
if [[ -n "$SKIP_RE" ]]; then
    ARGS+=("--skip-test=$SKIP_RE")
fi

if [[ "$MODE" == "quick" ]]; then
    # First 200 main-suite tests in sorted order — deterministic, <15 min target.
    mapfile -t TESTS < <(ls main/*.test | sort | head -200 \
        | xargs -n1 basename | sed 's/\.test$//; s/^/main./')
    exec perl "$MTR" "${ARGS[@]}" "${TESTS[@]}"
else
    exec perl "$MTR" "${ARGS[@]}" --suite=main
fi
