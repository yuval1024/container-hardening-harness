#!/bin/sh
# Origin: https://github.com/eclipse-mosquitto/mosquitto
#   docker/2.1-alpine/docker-entrypoint.sh at tag v2.1.2
# License: EPL-2.0 OR BSD-3-Clause (notices in the NOTICE file at the
#   repository root)
# Modified by SafeContainers: shebang changed from #!/bin/ash (alpine) to
#   #!/bin/sh. The script body is POSIX sh; the debian base has no ash. A
#   trailing comment marks the upstream chown line for the hygiene check.
set -e

# Set permissions
user="$(id -u)"
if [ "$PUID" = "" ]; then
	PUID="1883"
fi
if [ "$PGID" = "" ]; then
	PGID="1883"
fi
if [ "$user" = '0' ]; then
	[ -d "/mosquitto/data" ] && chown -R ${PUID}:${PGID} /mosquitto/data || true  # upstream verbatim (hygiene: allow chain-or-true)
fi

exec "$@"
