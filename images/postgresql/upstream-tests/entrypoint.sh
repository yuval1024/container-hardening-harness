#!/bin/bash
# pg_regress external-mode entrypoint.
#   env: PGHOST, PGPORT, PGUSER (postgres), PGPASSWORD
#   arg1: schedule mode — "full" (parallel_schedule) or "quick" (core subset)
set -uo pipefail

cd /usr/src/postgresql/src/test/regress || exit 1

MODE="${1:-full}"

ARGS=(
    --host="${PGHOST:?}"
    --port="${PGPORT:?}"
    --user="${PGUSER:-postgres}"
    --bindir=/usr/local/bin
    --inputdir=.
    --dlpath=.
    --max-connections=20
)

if [[ "$MODE" == "quick" ]]; then
    # Core subset: types, DDL/DML, joins, aggregates, constraints, transactions
    ./pg_regress "${ARGS[@]}" \
        test_setup boolean int2 int4 int8 float4 float8 numeric text varchar date time timestamp \
        create_table create_function_c create_function_sql create_type create_misc create_aggregate \
        create_index insert select select_into join aggregates \
        constraints transactions triggers
else
    ./pg_regress "${ARGS[@]}" --schedule=parallel_schedule
fi
rc=$?
if [[ $rc -ne 0 && -f regression.diffs ]]; then
    echo "===== regression.diffs (first 150 lines) ====="
    head -150 regression.diffs
fi
exit "$rc"
