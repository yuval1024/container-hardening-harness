#!/bin/sh
# Same semantics as the official Docker Hub image's /entrypoint.sh so command
# overrides behave identically on hardened and vanilla.
# Origin: https://github.com/traefik/traefik-library-image (v3.6/alpine/entrypoint.sh;
#   script body identical at commit 91bbbd5c2b27c525a20f5163535e6dcc0db734de)
# Licence: Apache-2.0. Copyright 2017 Containous, Copyright 2020 Traefik Labs.
# Modified by SafeContainers: comment header only.
set -e

# first arg is `-f` or `--some-option`
if [ "${1#-}" != "$1" ]; then
    set -- traefik "$@"
fi

# if our command is a valid Traefik subcommand, let's invoke it through Traefik instead
# (this allows for "docker run traefik version", etc)
if traefik "$1" --help >/dev/null 2>&1
then
    set -- traefik "$@"
else
    echo "= '$1' is not a Traefik command: assuming shell execution." 1>&2
fi

exec "$@"
