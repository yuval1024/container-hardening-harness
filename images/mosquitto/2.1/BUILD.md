# Build Recipe: mosquitto 2.1.2 (hardened)

- Source: https://mosquitto.org/files/source/mosquitto-2.1.2.tar.gz
- Source SHA256: `fd905380691ac65ea5a93779e8214941829e3d6e038d5edff9eac5fd74cbed02`
  (verified in-Dockerfile via `sha256sum -c`; tarball + `.asc` additionally
  GPG-verified 2026-07-04 against key `A0D6EEA1DCAE49A635A3B2F0779B22DFB3E717B7`
  (the mosquitto release signing key — same key the official Dockerfile pins)
- Upstream tag: `v2.1.2`, commit `99fa50f30e325609394c324c8ff71cfbbe95d8ab`
  (peeled tag commit; `git ls-remote` on the annotated tag returns this hash for `^{}`)
- Version lookup: `git ls-remote --tags --refs https://github.com/eclipse-mosquitto/mosquitto.git 'v2.1.*' | sed 's#.*refs/tags/v##' | grep -Ex '2\.1\.[0-9]+' | sort -V | tail -1`
  (prints the newest 2.1.x release tag as a version number)
- Builder image: debian:bookworm
- Runtime image: debian:bookworm-slim
- Toolchain: gcc 12 (bookworm default), GNU make
- Build flags (origin: official image build, `docker/2.1-alpine/Dockerfile` at
  tag v2.1.2 in the eclipse-mosquitto repo — the official eclipse-mosquitto
  image is built from that file, per docker-library/official-images; do not
  modify):
  `make CFLAGS="-Wall -O2 -I/build -DHTTP_API_DIR=\"/usr/share/mosquitto/dashboard\""
   WITH_ADNS=no WITH_DOCS=no WITH_SHARED_LIBRARIES=yes WITH_SRV=no
   WITH_STRIP=yes WITH_WEBSOCKETS=yes prefix=/usr binary`
  (2.1 websockets are built-in — vendored picohttpparser under deps/ — so no
  libwebsockets, unlike the 2.0 line)
- Installed file set: identical to the official image (broker, mosquitto_pub/
  sub/rr, libmosquitto.so.1, mosquitto_ctrl/passwd/signal, 5 plugin .so files,
  dashboard at /usr/share/mosquitto/dashboard, default config from
  docker/2.1-alpine/mosquitto.conf, no-auth config from docker/2.1-ubuntu/,
  EPL/EDL licenses)
- Build deps: build-essential, libargon2-dev, libcjson-dev, libedit-dev,
  libmicrohttpd-dev, libsqlite3-dev, libssl-dev, uuid-dev (debian equivalents
  of the official alpine build-deps; linux-headers not needed on debian)
- Runtime deps: ca-certificates, libargon2-1, libcjson1, libedit2,
  libmicrohttpd12, libsqlite3-0, libssl3, tzdata (debian equivalents of the
  official apk runtime set); every shipped ELF is ldd-verified in-build after
  `ldconfig`
- User: mosquitto (uid/gid 10001, SafeContainers convention; official image
  creates uid 1883 and starts as root, relying on the broker's own privilege
  drop — we set `USER mosquitto` at the image level instead)
- Entrypoint: vendored official docker-entrypoint.sh (2.1 PUID/PGID variant)
  with the shebang changed `#!/bin/ash` → `#!/bin/sh` (debian has no ash;
  script body is POSIX sh). ENTRYPOINT/CMD shape mirrors the official image.
- HEALTHCHECK (delta — official has none): exec-form
  `mosquitto_sub -t '$SYS/broker/version' -C 1 -W 3 -i sc-healthcheck`
  ($SYS/broker/version is retained → returns immediately)
- Patches: none
- Build command:
  `docker build --build-arg VERSION=2.1.2 -t localhost/safecontainers/mosquitto:2.1.2-hardened image/`
- Vanilla baseline: `eclipse-mosquitto:2.1.2-alpine` — Docker Hub publishes the
  2.1 line only as variant tags (no plain `2.1.2`; verified 2026-07-04 via the
  Hub tags API). The -alpine variant is the successor of the 2.0-line default
  image and is what image/Dockerfile.vanilla wraps.
- Known deltas vs official image: base alpine 3.23 → debian bookworm-slim;
  uid 1883 → 10001 with image-level USER; entrypoint shebang ash → sh;
  HEALTHCHECK added.
- Test evidence: see ../TESTING.md
- Third-party file: `image/docker-entrypoint.sh` comes from eclipse-mosquitto/mosquitto
  `docker/2.1-alpine/` at tag `v2.1.2` (EPL-2.0 OR BSD-3-Clause); see the root `NOTICE`.
