# Build Recipe: mosquitto 2.0.22 (hardened)

- Source: https://mosquitto.org/files/source/mosquitto-2.0.22.tar.gz
- Source SHA256: `2f752589ef7db40260b633fbdb536e9a04b446a315138d64a7ff3c14e2de6b68`
  (verified in-Dockerfile via `sha256sum -c`; tarball + `.asc` additionally
  GPG-verified 2026-07-04 against key `A0D6EEA1DCAE49A635A3B2F0779B22DFB3E717B7`
  (the mosquitto release signing key — same key the official Dockerfile pins)
- Upstream tag: `v2.0.22`, commit `766fa2c5a9bed6c65249cf555f430b982c417480`
  (peeled tag commit; `git ls-remote` on the annotated tag returns this hash for `^{}`)
- Version lookup: `git ls-remote --tags --refs https://github.com/eclipse-mosquitto/mosquitto.git 'v2.0.*' | sed 's#.*refs/tags/v##' | grep -Ex '2\.0\.[0-9]+' | sort -V | tail -1`
  (prints the newest 2.0.x release tag as a version number)
- Builder image: debian:bookworm
- Runtime image: debian:bookworm-slim
- Toolchain: gcc 12 (bookworm default), GNU make, cmake (for libwebsockets)
- Third-party pin: libwebsockets 4.2.1, SHA256
  `842da21f73ccba2be59e680de10a8cce7928313048750eb6ad73b6fa50763c51`, built
  static (`-DLWS_WITH_SHARED=OFF`) with the exact cmake flag set of the
  official Dockerfile — linked into the broker, no runtime dependency
- Build flags (origin: official image build, `docker/2.0-openssl/Dockerfile`
  in the eclipse-mosquitto repo — the official eclipse-mosquitto image is
  built from that file, per docker-library/official-images; do not modify):
  `make CFLAGS="-Wall -O2 -I/build/lws/include -I/build" LDFLAGS="-L/build/lws/lib"
   WITH_ADNS=no WITH_DOCS=no WITH_SHARED_LIBRARIES=yes WITH_SRV=no
   WITH_STRIP=yes WITH_WEBSOCKETS=yes prefix=/usr binary`
- Installed file set: identical to the official image (broker, mosquitto_pub/
  sub/rr, libmosquitto.so.1, mosquitto_ctrl/passwd,
  mosquitto_dynamic_security.so, stock mosquitto.conf, lws + EPL/EDL licenses,
  vendored mosquitto-no-auth.conf)
- Build deps: build-essential, cmake, libcjson-dev, libssl-dev, uuid-dev
  (debian equivalents of the official alpine build-deps)
- Runtime deps: ca-certificates, libcjson1, libssl3, tzdata (debian
  equivalents of the official apk runtime set); every shipped ELF is
  ldd-verified in-build after `ldconfig`
- User: mosquitto (uid/gid 10001, SafeContainers convention; official image
  creates uid 1883 and starts as root, relying on the broker's own privilege
  drop — we set `USER mosquitto` at the image level instead)
- Entrypoint: vendored official docker-entrypoint.sh with the shebang changed
  `#!/bin/ash` → `#!/bin/sh` (debian has no ash; script body is POSIX sh).
  ENTRYPOINT/CMD shape mirrors the official image.
- HEALTHCHECK (delta — official has none): exec-form
  `mosquitto_sub -t '$SYS/broker/version' -C 1 -W 3 -i sc-healthcheck`
  (works in the default local-only mode too — the broker still binds loopback)
- Patches: none
- Build command:
  `docker build --build-arg VERSION=2.0.22 -t localhost/safecontainers/mosquitto:2.0.22-hardened image/`
- Vanilla baseline: `eclipse-mosquitto:2.0.22` (plain tag published; verified
  2026-07-04)
- Known deltas vs official image: base alpine 3.21 → debian bookworm-slim;
  uid 1883 → 10001 with image-level USER; entrypoint shebang ash → sh;
  HEALTHCHECK added.
- Test evidence: see ../TESTING.md
