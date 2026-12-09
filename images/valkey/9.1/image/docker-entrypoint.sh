#!/bin/sh
# Origin: https://github.com/valkey-io/valkey-container docker-entrypoint.sh
#   (the same file is used for 8.1/debian and 9.1/debian; compared at commit
#   7d9c94ba8f16a456fa8b614343926065259d7f45)
# License: BSD-3-Clause, Copyright (c) 2014 Docker, Inc. (full text in the
#   NOTICE file at the repository root)
# Modified by SafeContainers: this header only. The script body is unmodified,
#   so ENTRYPOINT/CMD behavior matches the official image. The hardened image
#   already starts as user valkey (uid 10001), so the root/setpriv branch is
#   reachable only when the container is started with a --user override.
set -e

# first arg is `-f` or `--some-option`
# or first arg is `something.conf`
if [ "${1#-}" != "$1" ] || [ "${1%.conf}" != "$1" ]; then
	set -- valkey-server "$@"
fi

# allow the container to be started with `--user`
if [ "$1" = 'valkey-server' ]; then
	if [ "$(id -u)" = '0' ]; then
		find . \! -user valkey -exec chown valkey '{}' +
		exec setpriv --reuid=valkey --regid=valkey --clear-groups -- "$0" "$@"
	else
		if [ ! -w . ]; then
			echo >&2 "warning: directory '$(pwd)' is not writable by current user ($(id -u))"
			echo >&2 "  If persistence is enabled, this will cause errors. Check mount permissions or run as root to allow chown"
		fi
	fi
fi

# set an appropriate umask (if one isn't set already)
um="$(umask)"
if [ "$um" = '0022' ]; then
	umask 0077
fi

exec "$@" $VALKEY_EXTRA_FLAGS
