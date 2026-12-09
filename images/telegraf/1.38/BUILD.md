# Build Recipe: telegraf 1.38.4 (hardened)

- Source: `https://github.com/influxdata/telegraf.git`, tag `v1.38.4`
  (`git clone --depth 1 --branch v1.38.4`)
- Source commit: `c79b06d58e912124624d029a88bbe182254f0ff4` (asserted in-Dockerfile;
  equals the peeled tag commit from
  `git ls-remote https://github.com/influxdata/telegraf.git 'refs/tags/v1.38.4^{}'`)
- Version lookup: `git ls-remote --tags --refs https://github.com/influxdata/telegraf.git 'v1.38.*' | sed 's#.*refs/tags/v##' | grep -Ex '1\.38\.[0-9]+' | sort -V | tail -1`
  (prints the newest 1.38.x release tag as a version number)
- Builder image: `golang:1.26-alpine` + `apk add git make tzdata`
- Runtime image: `gcr.io/distroless/static-debian13:nonroot`, digest-pinned
  `sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c`
  (base chosen per `.claude/skills/distroless-migration/SKILL.md`, which has the
  cosign verify command; signature verified 2026-07-04; the nats image uses the
  same digest). The base ships ca-certificates, tzdata and /etc/passwd+group
  (replaced by ours). It has no C library and no shell, so the final stage has
  no RUN.
- Toolchain: **go1.26.2** — the release toolchain from `scripts/installgo_linux.sh`
  at the tag (`GO_VERSION="1.26.2"`; CI image `quay.io/influxdb/telegraf-ci:1.26.2`
  agrees; asserted in-Dockerfile against the checkout). `go.mod` says `go 1.26.0` —
  only the minimum. Enforced via
  `GOTOOLCHAIN=go1.26.2` (Go auto-fetches the exact toolchain in the builder; the
  base image is go1.26.4).
- Build command (upstream's own recipe): `LDFLAGS="-w -s" make telegraf`, which the
  repo Makefile at the tag expands to:
  ```
  CGO_ENABLED=0 go build -tags "" -ldflags "-w -s \
    -X github.com/influxdata/telegraf/internal.Commit=c79b06d5 \
    -X github.com/influxdata/telegraf/internal.Branch=HEAD \
    -X github.com/influxdata/telegraf/internal.Version=1.38.4" ./cmd/telegraf
  ```
  Flag origin identical to 1.39 (see ../1.39/BUILD.md): -X stamps from the
  Makefile's own checkout-derived logic (shipped version string
  `Telegraf 1.38.4 (git: HEAD@c79b06d5)`, byte-identical to the official binary's);
  `-w -s` from the packaging targets' `export LDFLAGS = -w -s` (the official .deb
  binary is stripped per file(1)); BUILDTAGS empty; CGO_ENABLED=0 hardcoded.
- Binary size parity: ours 307,003,554 B vs official 306,983,074 B (Δ 0.007%).
- Default config: generated in-builder (`telegraf config`), shipped as
  `/etc/telegraf/telegraf.conf` + `telegraf.conf.sample`; all plugins commented out,
  bare `docker run` exits "no outputs found" exactly like the official image.
- User: telegraf (uid/gid 10001), non-root — uid from our own `image/passwd` +
  `image/group` COPY'd over the base's distroless `nonroot` (65532);
  `USER 10001:10001`. `/etc/telegraf` (+ `telegraf.d`) is a builder-built empty
  skeleton COPY'd `--chown=10001:10001`; the generated config files are COPY'd
  into it.
- ENTRYPOINT/CMD: `ENTRYPOINT ["/usr/bin/telegraf"]`, no CMD — the same shape as
  1.39 (see ../1.39/BUILD.md). Distroless has no shell, so the official
  `/entrypoint.sh` bash wrapper cannot run; the binary is the entrypoint and keeps
  the default-run, flag and subcommand behaviour. No CMD, because telegraf rejects
  a leading `telegraf` argument. Sanctioned delta: ../TESTING.md "Known deltas" #5.
- Entrypoint file: none (the vanilla baseline uses the official image's own
  entrypoint).
- Patches: none (`image/patches/` empty)
- Build command: `docker build --build-arg VERSION=1.38.4 -t localhost/safecontainers/telegraf:1.38.4-hardened image/`
- Deltas vs official image: same as 1.39 (source build on distroless
  static-debian13 vs .deb on bookworm; PID 1 uid 10001 vs setpriv-dropped 999;
  no HEALTHCHECK — bash probe needs a shell distroless lacks; direct-binary
  ENTRYPOINT, no shell wrapper).
- Test evidence and sizes: ../TESTING.md (results dated 2026-07-04: functional
  16/16 on both variants, upstream quick PASS with the shipped-binary version
  identity, and the distroless filesystem check).
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09). The official image's
  telegraf binary is owned by dpkg, so the scanner does not report its Go
  findings; ../TESTING.md describes how the comparison handles that.
