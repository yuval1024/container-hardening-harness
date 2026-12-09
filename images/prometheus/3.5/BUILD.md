# Build Recipe: prometheus 3.5.4 (hardened, 3.5 LTS line)

- Source: https://github.com/prometheus/prometheus @ tag `v3.5.4`
- Source pin: commit `9e1e3b5104fff654a84131b9854be18862569bb7`
  (prometheus tags are annotated — peeled via
  `git ls-remote 'refs/tags/v3.5.4^{}'`. Verified in-Dockerfile — build fails
  if the tag no longer resolves to this commit.)
- Version lookup: `git ls-remote --tags --refs https://github.com/prometheus/prometheus.git 'v3.5.*' | sed 's#.*refs/tags/v##' | grep -Ex '3\.5\.[0-9]+' | sort -V | tail -1`
  (prints the newest 3.5.x release tag as a version number)
- Builder image: golang:1.25-alpine, with `GOTOOLCHAIN=go1.25.11` pinned to
  the official v3.5.4 binary's reported go version (`--version` →
  `go version: go1.25.11`). Note: go.mod says `go 1.25.0` but that is only
  the minimum; `.promu.yml` and CI (quay.io/prometheus/golang-builder:1.25-base
  at the tag) pin the 1.25 line, and the official binary fixes the exact patch.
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
  `prometheus-web-ui-3.5.4.tar.gz`,
  SHA256 `64fae3db2784af2d55a6064a85890d6864b8cad3fea86a1285ab2235facf67c2`
  (from the release's sha256sums.txt), verified in-Dockerfile. Mirrors the
  release workflow exactly: CI builds the UI once (node from web/ui/.nvmrc =
  v20.5.1 + pnpm), tars it, and each promu binary build consumes it via
  `PREBUILT_ASSETS_STATIC_DIR` (skipping the npm build). The repo's own
  `scripts/compress_assets.sh` gzips the assets and regenerates
  `web/ui/embed.go` for the `builtinassets` build tag. No node/npm/pnpm in
  this build.
- Build command (in-Dockerfile, mirrors `promu build` per .promu.yml at this
  tag):
  `CGO_ENABLED=0 go build -tags netgo,builtinassets -ldflags "<stamps>" -o ... ./cmd/prometheus`
  (same for `./cmd/promtool`), where `<stamps>` are the .promu.yml ldflags
  `-X github.com/prometheus/common/version.{Version,Revision,Branch,BuildUser,BuildDate}`
  with promu's values reproduced (Version=3.5.4, Revision=tag commit,
  Branch=HEAD, BuildUser=user@host, BuildDate=UTC). `GOSUMDB=sum.golang.org`.
  No `-s -w`: .promu.yml does not strip; official binaries are unstripped.
- Flag origin: `.promu.yml` at tag v3.5.4 (build.tags.all = netgo,
  builtinassets; build.ldflags as above). The official image does not
  compile — it copies promu-built release binaries onto
  quay.io/prometheus/busybox.
- Version stamping parity (asserted in-Dockerfile): shipped `--version` is
  identical to the official binary's except build user/date:
  `prometheus, version 3.5.4 (branch: HEAD, revision: 9e1e3b5104fff654a84131b9854be18862569bb7)`
  / `go1.25.11` / `tags: netgo,builtinassets` → /api/v1/status/buildinfo
  matches the tag on both variants.
- Generated code: `plugins/plugins.go` and
  `promql/parser/generated_parser.y.go` are committed at the tag — no
  generate steps needed. Static binary asserted in-Dockerfile: musl `ldd` reports
  "Not a valid dynamic program" and `go version -m` shows `CGO_ENABLED=0`.
- Patches: none
- Known delta (npm_licenses): the official 3.5 image ships
  `/npm_licenses.tar.bz2` (`make npm_licenses` archives license files from
  the pnpm node_modules tree). The prebuilt-assets path has no node_modules,
  so the hardened image ships LICENSE + NOTICE but not npm_licenses.tar.bz2;
  the archive is available in the upstream release tarball
  (prometheus-3.5.4.linux-amd64.tar.gz). The 3.13 official image dropped it
  from the Dockerfile as well. Documented in ../TESTING.md deltas.
- User: prometheus (uid/gid 10001) via our own `image/passwd` + `image/group`
  COPY'd over the base's (distroless `nonroot` is 65532); `USER 10001:10001`.
  Official uses busybox `nobody` (65534).
- Layout parity with the official image: binaries at /bin/{prometheus,promtool}
  (distroless /bin → /usr/bin merged-usr symlink; the COPY resolves there),
  example config at /etc/prometheus/prometheus.yml, LICENSE + NOTICE at /,
  WORKDIR /prometheus, VOLUME /prometheus, EXPOSE 9090,
  ENTRYPOINT ["/bin/prometheus"] +
  CMD ["--config.file=/etc/prometheus/prometheus.yml",
  "--storage.tsdb.path=/prometheus"]. The writable TSDB dir /prometheus is an
  empty skeleton built in the builder (`mkdir -p /out/skel/prometheus`) and
  `COPY --from=builder --chown=10001:10001`'d into the final stage (no shell to
  mkdir/chown) — so anonymous and named volumes mounted at /prometheus inherit
  uid-10001 ownership (the TSDB persistence + named-volume tests depend on it).
- HEALTHCHECK: none. Distroless has no shell to run a probe; the official image ships no healthcheck
  either. Tests probe the mapped port externally (see ../TESTING.md). The
  Dockerfile.vanilla wrapper adds a busybox `wget` probe.
- Image size: 389 MB (bookworm-slim runtime) → 307 MB (distroless static).
- Image build: `docker build --build-arg VERSION=3.5.4 -t localhost/safecontainers/prometheus:3.5.4-hardened image/`
- Upstream tests (Class B): `docker build --target test` runs `go test` with
  the same checkout/toolchain/tags — see ../upstream-tests/run.sh
- Vanilla baseline: prom/prometheus:v3.5.4 (published on Docker Hub;
  official tags are v-prefixed)
- Test evidence (2026-07-04 onboarding): functional 19/19 hardened and vanilla
  (zero skips); upstream quick (./config/... ./promql/parser/...) PASS ×2 —
  second run fully offline (`--network none`, `GOPROXY=off`).
- Test evidence (2026-07-04 distroless-static migration): functional 19/19
  hardened + 19/19 vanilla (zero skips); upstream quick PASS (config +
  promql/parser `ok`); shipped-binary `--version` identity re-asserted. See
  ../TESTING.md.
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
