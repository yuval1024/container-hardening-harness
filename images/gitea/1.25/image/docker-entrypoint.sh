#!/bin/bash
# SafeContainers gitea entrypoint.
#
# Mirrors the official ROOT-variant container setup (docker/root/usr/bin/
# entrypoint + /etc/s6/gitea/setup at the tag) minus s6/sshd/su-exec:
#   1. ensure the /data tree exists (the official entrypoint mkdirs it),
#   2. on first run render the same app.ini template the official image ships
#      (docker/root/etc/templates/app.ini — the 1.25 template additionally
#      carries the two REVERSE_PROXY keys), using bash parameter defaults
#      instead of gettext envsubst — the same env vars are honored,
#   3. apply GITEA__SECTION_NAME__KEY_NAME env overrides via environment-to-ini
#      on every start (exactly like the official s6 setup script),
#   4. exec gitea directly so it is PID 1 (SIGTERM -> graceful shutdown).
#
# Deltas vs the official template rendering (documented in TESTING.md):
#   - DISABLE_SSH defaults to true: this image ships no sshd and does not
#     start gitea's builtin SSH server. Override with DISABLE_SSH=false plus
#     GITEA__server__START_SSH_SERVER=true (builtin server) if needed.
#
# Third-party content: the app.ini heredoc below is the template
# docker/root/etc/templates/app.ini of https://github.com/go-gitea/gitea at tag
# v1.25.5. The SECRET_KEY/INSTALL_LOCK rule, the variable defaults and the
# environment-to-ini call follow docker/root/etc/s6/gitea/setup at the same tag.
# License: MIT, Copyright (c) 2016 The Gitea Authors, Copyright (c) 2015 The
# Gogs Authors (full text in the NOTICE file at the repository root).
# Modified by SafeContainers: the `$VAR` placeholders that upstream renders
# with envsubst are written as `${VAR:-default}` bash expansions, and
# DISABLE_SSH defaults to true instead of false.
set -e

for d in /data/gitea/conf /data/gitea/log /data/git; do
    mkdir -p "$d"
done

APP_INI="${GITEA_APP_INI:-/data/gitea/conf/app.ini}"

if [ ! -f "$APP_INI" ]; then
    # Official rule (s6 setup): a provided SECRET_KEY implies INSTALL_LOCK=true
    # unless INSTALL_LOCK is set explicitly.
    if [ -n "${SECRET_KEY:-}" ] && [ -z "${INSTALL_LOCK:-}" ]; then
        INSTALL_LOCK=true
    fi

    cat > "$APP_INI" <<EOF
APP_NAME = ${APP_NAME:-Gitea: Git with a cup of tea}
RUN_MODE = ${RUN_MODE:-prod}

[repository]
ROOT = /data/git/repositories

[repository.local]
LOCAL_COPY_PATH = /data/gitea/tmp/local-repo

[repository.upload]
TEMP_PATH = /data/gitea/uploads

[server]
APP_DATA_PATH = /data/gitea
DOMAIN           = ${DOMAIN:-localhost}
SSH_DOMAIN       = ${SSH_DOMAIN:-localhost}
HTTP_PORT        = ${HTTP_PORT:-3000}
ROOT_URL         = ${ROOT_URL:-}
DISABLE_SSH      = ${DISABLE_SSH:-true}
SSH_PORT         = ${SSH_PORT:-22}
SSH_LISTEN_PORT  = ${SSH_LISTEN_PORT:-${SSH_PORT:-22}}
LFS_START_SERVER = ${LFS_START_SERVER:-false}

[database]
PATH = /data/gitea/gitea.db
DB_TYPE = ${DB_TYPE:-sqlite3}
HOST    = ${DB_HOST:-localhost:3306}
NAME    = ${DB_NAME:-gitea}
USER    = ${DB_USER:-root}
PASSWD  = ${DB_PASSWD:-}
LOG_SQL = false

[indexer]
ISSUE_INDEXER_PATH = /data/gitea/indexers/issues.bleve

[session]
PROVIDER_CONFIG = /data/gitea/sessions

[picture]
AVATAR_UPLOAD_PATH = /data/gitea/avatars
REPOSITORY_AVATAR_UPLOAD_PATH = /data/gitea/repo-avatars

[attachment]
PATH = /data/gitea/attachments

[log]
MODE = console
LEVEL = info
ROOT_PATH = /data/gitea/log

[security]
INSTALL_LOCK = ${INSTALL_LOCK:-false}
SECRET_KEY   = ${SECRET_KEY:-}
REVERSE_PROXY_LIMIT = 1
REVERSE_PROXY_TRUSTED_PROXIES = *

[service]
DISABLE_REGISTRATION = ${DISABLE_REGISTRATION:-false}
REQUIRE_SIGNIN_VIEW  = ${REQUIRE_SIGNIN_VIEW:-false}

[lfs]
PATH = /data/git/lfs
EOF
fi

# Replace app.ini settings with env variables in the form
# GITEA__SECTION_NAME__KEY_NAME (same call as the official s6 setup script).
environment-to-ini --config "$APP_INI"

if [ $# -eq 0 ]; then
    set -- gitea web
elif [ "${1#-}" != "$1" ]; then
    # first arg is a flag -> pass to `gitea web`
    set -- gitea web "$@"
elif [ "$1" = "web" ]; then
    set -- gitea "$@"
fi

exec "$@"
