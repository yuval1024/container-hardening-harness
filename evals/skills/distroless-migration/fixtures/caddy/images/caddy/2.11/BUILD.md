# Build Recipe: caddy 2.11.4 (hardened)

- Source: https://github.com/caddyserver/caddy @ tag `v2.11.4`
- Source pin: peeled tag commit `e2eee6a7fce366321294c9c2a79f3146891dcbdf`
  (`git ls-remote 'refs/tags/v2.11.4^{}'`; verified in-Dockerfile — build FAILS
  if the tag no longer resolves to this commit, Chainguard melange
  "expected-commit" practice)
- Builder image: golang:1.25-alpine (GO_VERSION build-arg; go.mod of v2.11.4:
  `go 1.25.1`)
- Runtime image: debian:bookworm-slim (+ ca-certificates, media-types)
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
- User: caddy (uid/gid 10001); /config /data /var/www/html chowned. Binding :80
  as non-root relies on Docker's default ip_unprivileged_port_start=0
  (>= 20.10); with `--network=host` the host sysctl applies instead. The
  official image stays root + `setcap cap_net_bind_service` — deliberate delta.
- ENTRYPOINT: none (CMD-only), mirroring the official image so full-command
  overrides behave identically on hardened and vanilla.
- Image build: `docker build --build-arg VERSION=2.11.4 -t localhost/safecontainers/caddy:2.11.4-hardened image/`
- Upstream tests (Class B): `docker build --target test` runs `go test` with
  the same checkout/toolchain/tags — see ../upstream-tests/run.sh
- Known deltas vs official image: official (caddyserver/caddy-docker) does NOT
  compile — it downloads the prebuilt goreleaser release binary onto alpine
  3.23 and verifies a sha512. Ours compiles the verified tag checkout. Official
  also EXPOSEs 443/udp (HTTP/3) and ships the caddy welcome page.
- Vanilla baseline: caddy:2.11.4 (alpine-based, published on Docker Hub)
- Test evidence: see ../TESTING.md (2026-07-04: functional 22/22 + vanilla
  parity, upstream quick PASS, ab parity +0.4%, trivy 11 vs 0 H/C — all 11 are
  bookworm-slim base packages, 0 in the caddy binary)
