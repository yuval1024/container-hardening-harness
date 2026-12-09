# Build Recipe: alertmanager 0.33.0 (hardened)

- Source: https://github.com/prometheus/alertmanager @ tag `v0.33.0`
- Source pin: peeled tag commit `5d3ceb55bf3775ea152dcdf3803bbbb2b4afed54`
  (`git ls-remote 'refs/tags/v0.33.0^{}'`; verified in-Dockerfile — build fails
  if the tag no longer resolves to this commit; the repo `VERSION` file is
  also asserted to equal 0.33.0)
- Version lookup: `git ls-remote --tags --refs https://github.com/prometheus/alertmanager.git 'v0.33.*' | sed 's#.*refs/tags/v##' | grep -Ex '0\.33\.[0-9]+' | sort -V | tail -1`
  (prints the newest 0.33.x release tag as a version number)
- Builder image: golang:1.26-alpine (GO_VERSION build-arg; release toolchain
  from `.promu.yml` at the tag — `go: version: 1.26`; go.mod requires
  `go 1.25.0`. Resulting binary reports go1.26.4, identical to the official
  release binary)
- UI builder image: node:24.3.0-bookworm-slim (NODE_VERSION build-arg; exact
  pin from `.nvmrc` at the tag = v24.3.0) + ca-certificates (the elm compiler
  verifies TLS against the system CA store, which node slim images lack)
- Runtime image: `gcr.io/distroless/static-debian13:nonroot`
  @ `sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c`
  (digest-pinned; base chosen per `.claude/skills/distroless-migration/SKILL.md`,
  cosign-verified 2026-07-04 — keyless OIDC issuer `accounts.google.com`,
  identity `keyless@distroless.iam.gserviceaccount.com`; reused unchanged here;
  cosign was not re-run for this image). The base
  already ships ca-certificates (receiver TLS roots, exported as `SSL_CERT_FILE`)
  and tzdata (named `time_intervals` zones — the binary is pure static Go
  without the `timetzdata` tag), so no `apt-get` layer is needed and the
  final stage has no RUN (no shell in distroless). Distroless-migrated from
  debian:bookworm-slim on 2026-07-04.
- Web UI assets: `ui/app/dist` is not checked into git (`ui/web.go` does
  `//go:embed app/dist`). Built exactly as the release CI's `test_frontend`
  job (.github/workflows/ci.yml): `npm ci && npm run build` (vite) in
  `ui/app`. Pins: npm deps by `package-lock.json` (integrity hashes; elm
  0.19.1, vite 8), Elm packages by exact versions in `elm.json`. All other
  generated inputs (Elm api client `ui/app/src/Data`, swagger `api/v2/*`,
  `template/email.tmpl`) are checked into the tag.
- Build command (in-Dockerfile, per binary — alertmanager and amtool):
  `CGO_ENABLED=0 go build -tags netgo -ldflags "-X github.com/prometheus/common/version.Version=0.33.0
  -X ...version.Revision=<commit> -X ...version.Branch=HEAD
  -X ...version.BuildUser=safecontainers@docker -X ...version.BuildDate=<utc now>"
  -o /out/<bin> ./cmd/<bin>`
  (static binary asserted; module downloads integrity-pinned by the tag's
  go.sum and completed up front via `go mod download` so the test stage runs
  offline)
- Flag origin: `.promu.yml` at tag v0.33.0 (`build.tags.all = [netgo]`,
  `build.ldflags` = the five prometheus/common/version -X vars) + promu
  itself (cmd/build.go): CGO_ENABLED=0 unless `go.cgo: true`; promu adds no
  other build flags. Branch=HEAD matches official binaries (release CI builds
  a detached tag checkout). BuildUser/BuildDate deliberately differ
  (cosmetic; documented in ../TESTING.md delta #3).
- Version stamping asserted in-Dockerfile: `--version` must contain
  `version 0.33.0 ` and `revision: 5d3ceb55…` for alertmanager; version for
  amtool.
- Patches: none
- Config: /etc/alertmanager/alertmanager.yml = `examples/ha/alertmanager.yml`
  copied from the verified checkout (same file the official Dockerfile ships)
- User: alertmanager (uid/gid 10001) via our own `image/passwd` + `image/group`
  COPY'd over the base's (distroless `nonroot` is 65532); `USER 10001:10001`.
  `/alertmanager` (the silence + nflog store, the VOLUME + WORKDIR) is a
  builder-built empty skeleton COPY'd `--chown=10001:10001` — the runtime uid
  owns it, so no g+w is needed (the final stage has no shell to mkdir/chown; the
  anon volume inherits this ownership, which is what makes silence persistence
  work). The read-only default config at `/etc/alertmanager/alertmanager.yml` is
  COPY'd `--chown=10001:10001`. EXPOSE 9093.
- ENTRYPOINT/CMD: `ENTRYPOINT ["/bin/alertmanager"]`,
  `CMD ["--config.file=/etc/alertmanager/alertmanager.yml", "--storage.path=/alertmanager"]`
  — mirrors the official image exactly (command overrides are flag lists).
- Image build: `docker build --build-arg VERSION=0.33.0 -t localhost/safecontainers/alertmanager:0.33.0-hardened image/`
- Upstream tests: `docker build --target test` runs `go test` with the same
  checkout/toolchain/tags; acceptance suites spawn the shipped binaries via
  repo-root links — see ../upstream-tests/run.sh
- Known deltas vs official image: official copies promu-crossbuilt release
  binaries onto quay.io/prometheus/busybox (no compilation in the image
  build); ours compiles the verified tag checkout. Neither the official image
  nor ours defines a HEALTHCHECK (distroless has no shell to run a probe); tests probe :9093 externally.
- Vanilla baseline: prom/alertmanager:v0.33.0 (busybox-based, published on
  Docker Hub)
- Image size: 162 MB (bookworm-slim runtime) → 80.2 MB (distroless static) —
  now matching the official busybox vanilla (80.1 MB).
- Test evidence: see ../TESTING.md. Initial onboarding (2026-07-04,
  bookworm-slim): functional 19/19 × hardened/vanilla, upstream quick PASS ×2
  (0 network fetches). Distroless migration (2026-07-04):
  functional 19/19 hardened + 19/19 vanilla, upstream quick PASS (shipped-binary
  version identity for alertmanager and amtool), G4 filesystem triple-check
  pass.
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
