# Build Recipe: prometheus 3.13.0 (hardened)

- Source: https://github.com/prometheus/prometheus @ tag `v3.13.0`
- Source pin: commit `40af9c2cdc0eda00f3622e867a27f6359f7295f3`
  (prometheus tags are annotated — peeled via
  `git ls-remote 'refs/tags/v3.13.0^{}'`. Verified in-Dockerfile — build fails
  if the tag no longer resolves to this commit.)
- Version lookup: `git ls-remote --tags --refs https://github.com/prometheus/prometheus.git 'v3.13.*' | sed 's#.*refs/tags/v##' | grep -Ex '3\.13\.[0-9]+' | sort -V | tail -1`
  (prints the newest 3.13.x release tag as a version number)
- Builder image: golang:1.26-alpine, with `GOTOOLCHAIN=go1.26.4` pinned to the
  official v3.13.0 binary's reported go version (`--version` →
  `go version: go1.26.4`). Note: go.mod says `go 1.25.0` but that is only the
  minimum; `.promu.yml` and CI (quay.io/prometheus/golang-builder:1.26-base at
  the tag) pin the 1.26 line, and the official binary fixes the exact patch.
- Runtime image: `gcr.io/distroless/static-debian13:nonroot`
  @ `sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c`
  (digest-pinned; base chosen per `.claude/skills/distroless-migration/SKILL.md`,
  cosign-verified 2026-07-04 — keyless OIDC issuer `accounts.google.com`,
  identity `keyless@distroless.iam.gserviceaccount.com`). The base already ships
  ca-certificates (TLS roots for scraping/remote-write/alertmanager TLS) and
  tzdata (zoneinfo), so no `apt-get install ca-certificates` layer is
  needed and the final stage has no RUN (no shell exists in distroless). Binaries
  are static pure-Go — no ldconfig, no shared libs copied.
- Web UI assets: official release artifact
  `prometheus-web-ui-3.13.0.tar.gz`,
  SHA256 `220237ca3eec45867c4452b2afdcca40fed7914ba4af8b54ea52af1c7f570a2c`
  (from the release's sha256sums.txt), verified in-Dockerfile. This mirrors
  the release workflow exactly: CI builds the UI once (node from
  web/ui/.nvmrc = v22.22.3 + pnpm), tars it, and each promu binary build
  consumes it via `PREBUILT_ASSETS_STATIC_DIR` (skipping the npm build — see
  `.github/workflows/ci.yml` at the tag). The repo's own
  `scripts/compress_assets.sh` gzips the assets and regenerates
  `web/ui/embed.go` for the `builtinassets` build tag. No node/npm/pnpm in
  this build. (A full from-source UI build stays possible via
  `make assets` + pinned node, at the cost of a heavy npm toolchain in the
  builder — a documented choice.)
- Build command (in-Dockerfile, mirrors `promu build` per .promu.yml at this
  tag):
  `CGO_ENABLED=0 go build -tags netgo,builtinassets -ldflags "<stamps>" -o ... ./cmd/prometheus`
  (same for `./cmd/promtool`), where `<stamps>` are the .promu.yml ldflags
  `-X github.com/prometheus/common/version.{Version,Revision,Branch,BuildUser,BuildDate}`
  with promu's values reproduced: Version=3.13.0, Revision=`git rev-parse
  HEAD`, Branch=`git rev-parse --abbrev-ref HEAD` (= `HEAD`, detached at the
  tag — the official binary also prints `branch: HEAD`), BuildUser=user@host,
  BuildDate=UTC `%Y%m%d-%H:%M:%S`. `GOSUMDB=sum.golang.org` (module downloads
  integrity-pinned by the tag's go.sum). No `-s -w`: .promu.yml does not
  strip, and the official binaries are unstripped.
- Flag origin: `.promu.yml` at tag v3.13.0 (build.tags.all = netgo,
  builtinassets; build.ldflags as above). The official image (`Dockerfile` at
  the tag) does not compile — it copies promu-built release binaries onto
  quay.io/prometheus/busybox — so .promu.yml + the release workflow are the
  build-flag source of truth for from-source parity.
- Version stamping parity (asserted in-Dockerfile:
  `grep "version 3.13.0 (branch: HEAD, revision: <commit>)"` +
  `grep netgo,builtinassets`): shipped `--version` is identical to the
  official binary's except build user/date:
  `prometheus, version 3.13.0 (branch: HEAD, revision: 40af9c2cdc0eda00f3622e867a27f6359f7295f3)`
  / `go1.26.4` / `tags: netgo,builtinassets` → /api/v1/status/buildinfo
  matches the tag on both variants.
- Generated code: `plugins/plugins.go` (SD plugin registry) and
  `promql/parser/generated_parser.y.go` are committed at the tag — no
  generate steps needed. Static binary asserted in-Dockerfile: musl `ldd` reports
  "Not a valid dynamic program" and `go version -m` shows `CGO_ENABLED=0`.
- Patches: none
- User: prometheus (uid/gid 10001) via our own `image/passwd` + `image/group`
  COPY'd over the base's (distroless `nonroot` is 65532); `USER 10001:10001`.
  Official uses busybox `nobody` (65534).
- Layout parity with the official image: binaries at /bin/{prometheus,promtool}
  (distroless /bin → /usr/bin merged-usr symlink; the COPY resolves there),
  example config at /etc/prometheus/prometheus.yml (from
  documentation/examples/), LICENSE + NOTICE at /, WORKDIR /prometheus,
  VOLUME /prometheus, EXPOSE 9090, ENTRYPOINT ["/bin/prometheus"] +
  CMD ["--config.file=/etc/prometheus/prometheus.yml",
  "--storage.tsdb.path=/prometheus"]. The writable TSDB dir /prometheus is an
  empty skeleton built in the builder (`mkdir -p /out/skel/prometheus`) and
  `COPY --from=builder --chown=10001:10001`'d into the final stage (no shell to
  mkdir/chown) — so anonymous and named volumes mounted at /prometheus inherit
  uid-10001 ownership (the TSDB persistence + named-volume tests depend on it).
- HEALTHCHECK: none. Distroless has no shell to run a probe; the official image ships no healthcheck
  either. Tests probe the mapped port externally (see ../TESTING.md). The
  Dockerfile.vanilla wrapper adds a busybox `wget` probe.
- Image size: 332 MB (bookworm-slim runtime) → 250 MB (distroless static).
- Image build: `docker build --build-arg VERSION=3.13.0 -t localhost/safecontainers/prometheus:3.13.0-hardened image/`
- Upstream tests (Class B): `docker build --target test` runs `go test` with
  the same checkout/toolchain/tags — see ../upstream-tests/run.sh
- Vanilla baseline: prom/prometheus:v3.13.0 (published on Docker Hub;
  official tags are v-prefixed)
- Test evidence (2026-07-04 onboarding): functional 19/19 hardened and vanilla
  (zero skips); upstream quick (./config/... ./promql/parser/...) PASS ×2 —
  second run fully offline (`--network none`, `GOPROXY=off`).
- Test evidence (2026-07-04 distroless-static migration): functional 19/19
  hardened + 19/19 vanilla (zero skips); upstream quick PASS (config +
  promql/parser `ok`); shipped-binary `--version` identity re-asserted on the
  distroless image. See ../TESTING.md.
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
