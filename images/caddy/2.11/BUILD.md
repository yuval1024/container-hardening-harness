# Build Recipe: caddy 2.11.4 (hardened)

- Source: https://github.com/caddyserver/caddy @ tag `v2.11.4`
- Source pin: peeled tag commit `e2eee6a7fce366321294c9c2a79f3146891dcbdf`
  (`git ls-remote 'refs/tags/v2.11.4^{}'`; verified in-Dockerfile — build fails
  if the tag no longer resolves to this commit, Chainguard melange
  "expected-commit" practice)
- Version lookup: `git ls-remote --tags --refs https://github.com/caddyserver/caddy.git 'v2.11.*' | sed 's#.*refs/tags/v##' | grep -Ex '2\.11\.[0-9]+' | sort -V | tail -1`
  (prints the newest 2.11.x release tag as a version number)
- Builder image: golang:1.25-alpine (GO_VERSION build-arg; go.mod of v2.11.4:
  `go 1.25.1`)
- Known deviation (recorded 2026-12-09): the official `caddy:2.11.4` binary is built with
  go1.26.3, so by the repository's toolchain rule (LEARNINGS GO-1) this directory should use
  `GO_VERSION=1.26`. Not changed in this release, because the published scan numbers were
  measured on this build; move it to 1.26 at the next rebuild.
- Runtime image: `gcr.io/distroless/static-debian13:nonroot`
  @ `sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c`
  (digest-pinned; cosign-verified on 2026-07-04; base chosen per
  `.claude/skills/distroless-migration/SKILL.md` — keyless OIDC issuer `accounts.google.com`,
  identity `keyless@distroless.iam.gserviceaccount.com`). The base already ships
  ca-certificates (TLS/ACME roots) and media-types (`/etc/mime.types`), so no
  `apt-get install ca-certificates media-types` layer is needed and the
  final stage has no RUN (no shell exists in distroless).
- Build command (in-Dockerfile):
  `CGO_ENABLED=0 go build -trimpath -mod=readonly -tags nobadger,nomysql,nopgx
  -ldflags "-s -w -X github.com/caddyserver/caddy/v2.CustomVersion=v2.11.4"
  -o caddy ./cmd/caddy`
  (static binary asserted; module downloads integrity-pinned by the tag's go.sum)
- Flag origin: `.goreleaser.yml` at tag v2.11.4 — env `CGO_ENABLED=0`, flags
  `-trimpath -mod=readonly`, ldflags `-s -w`, tags `nobadger nomysql nopgx`.
  goreleaser compiles a `./caddy-build` wrapper module (copy of
  cmd/caddy/main.go requiring `caddy/v2@v2.11.4` from the module proxy); our
  from-source equivalent builds `./cmd/caddy` from the verified checkout.
- Version stamping: `caddy.Version()` reads only the caddy entry in build-info
  Deps (wrapper-module builds) and ignores bi.Main, so a main-module build
  reports the bare VCS revision. Fix: caddy's own documented `CustomVersion`
  ldflags var (see caddy.go). Shipped `caddy version` →
  `v2.11.4 e2eee6a7fce366321294c9c2a79f3146891dcbdf (01 Jun 26 19:35 UTC)`
  (official prints `v2.11.4 h1:<module checksum>` instead; tests compare the
  first token). Asserted in-Dockerfile (`grep '^v${VERSION}'`).
- Patches: none
- Config: /etc/caddy/Caddyfile (`admin off`, `persist_config off`; file_server
  on :80 rooted at /var/www/html serving the shipped index.html)
- User: caddy (uid/gid 10001) via our own `image/passwd` + `image/group`
  COPY'd over the base's (distroless `nonroot` is 65532); `USER 10001:10001`.
  Writable XDG dirs `/config` (autosave.json) and `/data` (ACME certs) are empty
  skeletons built in the builder and `COPY --from=builder --chown=10001:10001`'d
  into the final stage (no shell to mkdir/chown). Binding :80 as non-root relies
  on Docker's default ip_unprivileged_port_start=0 (>= 20.10); with
  `--network=host` the host sysctl applies instead. The official image stays
  root + `setcap cap_net_bind_service` — deliberate delta.
- HEALTHCHECK: none. Distroless has no shell to run a probe; the official image ships no healthcheck
  either. Tests probe the mapped port externally (see ../TESTING.md).
- Image size: 132 MB (bookworm-slim runtime) → 50.4 MB (distroless static).
- ENTRYPOINT: none (CMD-only), mirroring the official image so full-command
  overrides behave identically on hardened and vanilla.
- Image build: `docker build --build-arg VERSION=2.11.4 -t localhost/safecontainers/caddy:2.11.4-hardened image/`
- Upstream tests (Class B): `docker build --target test` runs `go test` with
  the same checkout/toolchain/tags — see ../upstream-tests/run.sh
- Known deltas vs official image: official (caddyserver/caddy-docker) does not
  compile — it downloads the prebuilt goreleaser release binary onto alpine
  3.23 and verifies a sha512. Ours compiles the verified tag checkout. Official
  also EXPOSEs 443/udp (HTTP/3) and ships the caddy welcome page.
- Vanilla baseline: caddy:2.11.4 (alpine-based, published on Docker Hub)
- Test evidence: see ../TESTING.md (2026-07-04 onboarding: functional 22/22 +
  vanilla parity, upstream quick PASS, ab parity +0.4%. Distroless migration
  2026-07-04: functional 22/22 hardened + 21/1-skip vanilla, upstream quick
  PASS)
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
