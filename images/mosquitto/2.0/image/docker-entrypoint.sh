#!/bin/sh
# Origin: https://github.com/eclipse-mosquitto/mosquitto
#   docker/2.0-openssl/docker-entrypoint.sh at tag v2.0.22
# License: EPL-2.0 OR BSD-3-Clause (notices in the NOTICE file at the
#   repository root)
# Modified by SafeContainers: shebang changed from #!/bin/ash (alpine) to
#   #!/bin/sh. The script body is POSIX sh; the debian base has no ash. A
#   trailing comment marks the upstream chown line for the hygiene check.
set -e

# Set permissions
user="$(id -u)"
if [ "$user" = '0' ]; then
	[ -d "/mosquitto" ] && chown -R mosquitto:mosquitto /mosquitto || true  # upstream verbatim (hygiene: allow chain-or-true)
fi

exec "$@"
