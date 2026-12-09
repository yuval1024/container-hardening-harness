# Build Recipe: telegraf 1.39.1 (hardened)

- Source: `https://github.com/influxdata/telegraf.git`, tag `v1.39.1`
  (`git clone --depth 1 --branch v1.39.1`)
- Source commit: `9a8b20229c0dfbcc0a583384a3270f9939fc69f4` (asserted in-Dockerfile;
  equals the peeled tag commit from
  `git ls-remote https://github.com/influxdata/telegraf.git 'refs/tags/v1.39.1^{}'`)
- Version lookup: `git ls-remote --tags --refs https://github.com/influxdata/telegraf.git 'v1.39.*' | sed 's#.*refs/tags/v##' | grep -Ex '1\.39\.[0-9]+' | sort -V | tail -1`
  (prints the newest 1.39.x release tag as a version number)
- Builder image: `golang:1.26-alpine` (go1.26.4 at build time) + `apk add git make tzdata`
- Runtime image: `gcr.io/distroless/static-debian13:nonroot`, digest-pinned
  `sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c`
  (base chosen per `.claude/skills/distroless-migration/SKILL.md`, which has the
  cosign verify command; signature verified 2026-07-04; the nats image uses the
  same digest). The base ships ca-certificates (TLS roots for HTTPS
  inputs/outputs), tzdata (named zones; the CGO_ENABLED=0 static binary reads OS
  zoneinfo) and /etc/passwd+group (replaced by ours). It has no C library and no
  shell, so the final stage has no RUN.
- Toolchain: **go1.26.4** — the release toolchain from `scripts/installgo_linux.sh`
  at the tag (`GO_VERSION="1.26.4"`; CI image `quay.io/influxdb/telegraf-ci:1.26.4`
  agrees; asserted in-Dockerfile against the checkout). `go.mod` says `go 1.26.0` —
  that is only the minimum.
  Enforced via `GOTOOLCHAIN=go1.26.4`.
- Build command (upstream's own recipe): `LDFLAGS="-w -s" make telegraf`, which the
  repo Makefile at the tag expands to:
  ```
  CGO_ENABLED=0 go build -tags "" -ldflags "-w -s \
    -X github.com/influxdata/telegraf/internal.Commit=9a8b2022 \
    -X github.com/influxdata/telegraf/internal.Branch=HEAD \
    -X github.com/influxdata/telegraf/internal.Version=1.39.1" ./cmd/telegraf
  ```
  Flag origin, in full:
  - `-X internal.{Version,Branch,Commit}`: Makefile `LDFLAGS`/version logic. The
    Makefile derives them from the checkout itself — tag exact-match gives
    `Version=1.39.1`, a detached tag checkout gives `Branch=HEAD`,
    `Commit=$(git rev-parse --short=8 HEAD)` — so the shipped version string
    `Telegraf 1.39.1 (git: HEAD@9a8b2022)` is byte-identical to the official
    binary's (release CI also builds from a detached tag checkout).
  - `-w -s` (strip): the packaging targets export it
    (`%.deb %.rpm %.tar.gz %.zip: export LDFLAGS = -w -s` in the Makefile), and the
    official image installs the .deb — its `/usr/bin/telegraf` is `stripped` per
    file(1).
  - `BUILDTAGS` is empty at this tag; `CGO_ENABLED=0` is hardcoded in the target.
- Binary size parity: ours 310,091,938 B vs official 310,124,706 B (Δ 0.01% —
  same toolchain, same flags; not byte-identical because upstream's release CI
  builds with different module-cache paths, which end up in the Go build ID).
- Default config: generated in-builder exactly like packaging does
  (Makefile `config` target: `telegraf config > etc/telegraf.conf`); shipped as both
  `/etc/telegraf/telegraf.conf` and `telegraf.conf.sample` — 604,317 bytes, byte-count
  identical to the official image's. All plugins are commented out, so a bare
  `docker run` exits "no outputs found" exactly like the official image.
- User: telegraf (uid/gid 10001), non-root — uid comes from our own
  `image/passwd` + `image/group` COPY'd over the base's (distroless `nonroot` is
  65532); `USER 10001:10001`. `/etc/telegraf` (+ the `telegraf.d` drop-in dir) is
  a builder-built empty skeleton COPY'd `--chown=10001:10001` (the final stage
  has no shell to mkdir/chown); the generated config files are COPY'd into it.
- ENTRYPOINT/CMD: `ENTRYPOINT ["/usr/bin/telegraf"]`, no CMD. Distroless has no
  shell, so the official image's bash wrapper (`/entrypoint.sh`) cannot run; the
  telegraf binary is the entrypoint (exec form). A bare run starts the agent on
  the default config (it exits "no outputs found"), a leading `--flag` runs
  `telegraf --flag`, and a subcommand runs `telegraf <cmd>`, as with the official
  wrapper. There is no `CMD ["telegraf"]` (traefik has one) because telegraf
  rejects a leading `telegraf` argument ("unknown command telegraf"). The
  upstream runner's `<img> --version` identity check runs `telegraf --version`.
  Sanctioned delta: ../TESTING.md "Known deltas" #5.
- Entrypoint file: none (the vanilla baseline uses the official image's own
  entrypoint).
- Patches: none (`image/patches/` empty)
- Build command: `docker build --build-arg VERSION=1.39.1 -t localhost/safecontainers/telegraf:1.39.1-hardened image/`
- Deltas vs official image (see also ../TESTING.md "Known deltas"):
  - compiled from source on distroless static-debian13 instead of installing the
    release .deb onto debian bookworm (154 packages incl. curl/wget/gnupg/snmp/
    iputils-ping/lm-sensors/procps — the base ships ca-certificates + tzdata, we
    add nothing)
  - PID 1 runs as uid 10001 (`telegraf`) directly; official is root at image level
    and drops to uid 999 via setpriv
  - no HEALTHCHECK (distroless has no shell to run a probe; the official
    image defines none either)
  - direct-binary ENTRYPOINT, no shell wrapper (delta #5)
- Test evidence and sizes: ../TESTING.md (results dated 2026-07-04: functional
  16/16 on both variants, upstream quick PASS with the shipped-binary version
  identity, and the distroless filesystem check: /tmp, the CA bundle and zoneinfo
  present).
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09). The official image's
  telegraf binary is owned by dpkg, so the scanner does not report its Go
  findings; ../TESTING.md describes how the comparison handles that.
