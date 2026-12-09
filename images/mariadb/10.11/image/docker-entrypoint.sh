#!/bin/bash
# SafeContainers MariaDB entrypoint — non-root-only model.
#
# Runs entirely as the mysql user (uid 10001, set via USER in the Dockerfile).
# First run (no system tables in /var/lib/mysql): mariadb-install-db, then a
# socket-only temp server to set the root password and create root@'%' plus the
# optional MARIADB_DATABASE. MARIADB_ROOT_PASSWORD is required unless
# MARIADB_ALLOW_EMPTY_ROOT_PASSWORD=1.
#
# Mirrors the official mariadb entrypoint minimally. Deltas vs official
# (documented in ../BUILD.md and ../../TESTING.md): no root+gosu step-down, no
# /docker-entrypoint-initdb.d hooks, no MARIADB_USER/MARIADB_PASSWORD/
# MARIADB_RANDOM_ROOT_PASSWORD/MARIADB_AUTO_UPGRADE, no timezone-table load;
# the datadir is fixed at /var/lib/mysql.
set -euo pipefail

# Only options were given: run the server with them.
case "${1:-}" in
    -*) set -- mariadbd "$@" ;;
esac

# True when the command line only asks the server to print something and exit
# (help, version, defaults); such a run must not initialize a data directory.
is_info_only() {
    local word
    for word in "$@"; do
        if [[ "$word" == "--help" || "$word" == "-?" || "$word" == "--version" \
            || "$word" == "-V" || "$word" == "--print-defaults" ]]; then
            return 0
        fi
    done
    return 1
}

DATADIR=/var/lib/mysql
SOCKET=/run/mysqld/mysqld.sock

if { [ "${1:-}" = 'mariadbd' ] || [ "${1:-}" = 'mysqld' ]; } && ! is_info_only "$@" \
    && [ ! -d "$DATADIR/mysql" ]; then

    if [ -z "${MARIADB_ROOT_PASSWORD:-}" ] && [ "${MARIADB_ALLOW_EMPTY_ROOT_PASSWORD:-}" != '1' ]; then
        echo >&2 'FATAL: database is uninitialized — set MARIADB_ROOT_PASSWORD (or MARIADB_ALLOW_EMPTY_ROOT_PASSWORD=1)'
        exit 1
    fi

    echo 'SafeContainers: initializing MariaDB data directory'
    mariadb-install-db \
        --basedir=/opt/mariadb \
        --datadir="$DATADIR" \
        --auth-root-authentication-method=normal \
        --skip-test-db \
        >/dev/null

    # Socket-only temp server for the bootstrap SQL
    mariadbd --skip-networking --socket="$SOCKET" &
    TEMP_PID=$!
    for _ in $(seq 1 30); do
        mariadb --socket="$SOCKET" -uroot -e 'SELECT 1' >/dev/null 2>&1 && break
        if ! kill -0 "$TEMP_PID" 2>/dev/null; then
            echo >&2 'FATAL: bootstrap server died during init'
            exit 1
        fi
        sleep 1
    done
    mariadb --socket="$SOCKET" -uroot -e 'SELECT 1' >/dev/null

    ROOT_PW_SQL=$(printf '%s' "${MARIADB_ROOT_PASSWORD:-}" | sed "s/'/''/g")
    {
        echo "SET @@SESSION.SQL_LOG_BIN=0;"
        echo "ALTER USER 'root'@'localhost' IDENTIFIED BY '${ROOT_PW_SQL}';"
        echo "CREATE USER IF NOT EXISTS 'root'@'%' IDENTIFIED BY '${ROOT_PW_SQL}';"
        echo "GRANT ALL PRIVILEGES ON *.* TO 'root'@'%' WITH GRANT OPTION;"
        if [ -n "${MARIADB_DATABASE:-}" ]; then
            echo "CREATE DATABASE IF NOT EXISTS \`${MARIADB_DATABASE}\`;"
        fi
        echo "FLUSH PRIVILEGES;"
    } | mariadb --socket="$SOCKET" -uroot

    mariadb-admin --socket="$SOCKET" -uroot \
        ${MARIADB_ROOT_PASSWORD:+-p"${MARIADB_ROOT_PASSWORD}"} shutdown
    wait "$TEMP_PID" || true
    echo 'SafeContainers: MariaDB init complete'
fi

exec "$@"
