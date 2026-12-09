#!/bin/bash
# SafeContainers PostgreSQL entrypoint — non-root-only model.
#
# Runs entirely as the postgres user (uid 10001).
# First run (empty PGDATA): initdb, set password from POSTGRES_PASSWORD, open
# listen_addresses and scram host auth. Mirrors the official docker-entrypoint
# minimally: POSTGRES_PASSWORD, POSTGRES_DB, POSTGRES_INITDB_ARGS and
# POSTGRES_HOST_AUTH_METHOD=trust are honored. Not implemented (documented deltas in
# ../TESTING.md): root+gosu step-down, /docker-entrypoint-initdb.d hooks,
# POSTGRES_USER (the superuser is always postgres), other POSTGRES_HOST_AUTH_METHOD
# values, and a first argument starting with '-' (pass `postgres -c ...`, not `-c ...`).
set -euo pipefail

if [ "${1:-}" = "postgres" ] && [ ! -s "$PGDATA/PG_VERSION" ]; then
    if [ -z "${POSTGRES_PASSWORD:-}" ] && [ "${POSTGRES_HOST_AUTH_METHOD:-}" != "trust" ]; then
        echo >&2 "FATAL: set POSTGRES_PASSWORD (or POSTGRES_HOST_AUTH_METHOD=trust)"
        exit 1
    fi

    initdb_args=(--username=postgres --pgdata="$PGDATA" --auth-local=trust)
    pwfile=
    if [ -n "${POSTGRES_PASSWORD:-}" ]; then
        pwfile=$(mktemp)
        # The file holds the plaintext password: remove it on every exit path.
        trap 'rm -f "$pwfile"' EXIT
        printf '%s\n' "$POSTGRES_PASSWORD" > "$pwfile"
        initdb_args+=(--pwfile="$pwfile" --auth-host=scram-sha-256)
    else
        initdb_args+=(--auth-host=trust)
    fi
    # shellcheck disable=SC2086
    initdb "${initdb_args[@]}" ${POSTGRES_INITDB_ARGS:-}
    if [ -n "$pwfile" ]; then
        rm -f "$pwfile"
        trap - EXIT
    fi

    # Note: socket dir stays at the compiled-in default (/tmp). PGDG/official
    # builds patch DEFAULT_PGSOCKET_DIR to /var/run/postgresql; our from-source
    # build does not, and pg_isready/psql/createdb use the compiled default.
    echo "listen_addresses = '*'" >> "$PGDATA/postgresql.conf"

    auth_method=scram-sha-256
    if [ "${POSTGRES_HOST_AUTH_METHOD:-}" = "trust" ]; then
        auth_method=trust
    fi
    echo "host all all all $auth_method" >> "$PGDATA/pg_hba.conf"

    # Optional extra database (POSTGRES_DB), created through a temporary server
    # that listens on the local Unix socket only.
    if [ -n "${POSTGRES_DB:-}" ] && [ "${POSTGRES_DB}" != "postgres" ]; then
        pg_ctl -D "$PGDATA" -o "-c listen_addresses=''" -w start
        createdb -U postgres "$POSTGRES_DB"
        pg_ctl -D "$PGDATA" -m fast -w stop
    fi
fi

exec "$@"
