# Build Recipe: traefik 3.7.6 (hardened)

- Source: https://github.com/traefik/traefik @ tag `v3.7.6`
- Source pin: commit `1afefcd7149ff331fa73ef62fb3dd69e3ced37ba` (lightweight
  tag — `git ls-remote refs/tags/v3.7.6` returns the commit directly; verified
  in-Dockerfile — build FAILS if the tag no longer resolves to this commit,
  Chainguard melange "expected-commit" practice)
- Builder image: golang:1.25-alpine (GO_VERSION build-arg; go.mod of v3.7.6:
  `go 1.25.0`, repo `.go-version`: 1.25; official release binary built with
  go1.25.11)
- WebUI builder image: node:24-alpine3.22 (NODE_IMAGE build-arg — the exact
  image upstream pins in `webui/buildx.Dockerfile` at this tag; repo
  `webui/.nvmrc`: 24.11.0). Yarn 4.13.0 pinned by `webui/package.json`
  `packageManager` via corepack; `yarn.lock` + `.yarnrc.yml`
  (`enableScripts: false`) pin and sandbox the dependency install.
  Assets: `yarn install --immutable && yarn build` (vite, outDir ./static),
  embedded into the binary via `webui/embed.go` (`//go:embed static`). The
  release workflow (`template-webui.yaml`) additionally runs
  `yarn tsc && yarn lint` — validation only, no codegen — omitted here.
- Runtime image: debian:bookworm-slim (+ ca-certificates, tzdata — the same
  package set the official image apk-installs)
- Build command (in-Dockerfile):
  `CGO_ENABLED=0 go build -trimpath -ldflags "-s -w
  -X github.com/traefik/traefik/v3/pkg/version.Version=3.7.6
  -X github.com/traefik/traefik/v3/pkg/version.Codename=langres
  -X github.com/traefik/traefik/v3/pkg/version.BuildDate=<UTC now>"
  -o traefik ./cmd/traefik`
  (static binary asserted; module downloads integrity-pinned by the tag's go.sum)
- Flag origin: `.goreleaser.yml.tmpl` at tag v3.7.6, rendered per-OS by
  `go run ./internal/release` in `.github/workflows/release.yaml` — env
  `CGO_ENABLED=0`, flags `-trimpath`, ldflags `-s -w -X pkg/version.Version/
  Codename/BuildDate`, main `./cmd/traefik`. Codename `langres` from
  release.yaml `env.CODENAME` at this tag. `go generate` (docs reference
  files, not embedded in the binary) is skipped. Result: shipped binary is
  byte-count-identical to the official release binary (180,138,168 B).
- Version stamping: goreleaser `{{.Version}}` strips the tag's `v` prefix, so
  Version is stamped as `3.7.6` (official `traefik version` prints
  `Version: 3.7.6`). Asserted in-Dockerfile
  (`traefik version | grep -Eq '^Version:\s+3.7.6$'`) and re-asserted by
  `upstream-tests/run.sh` against the shipped image.
- Patches: none
- User: traefik (uid/gid 10001), non-root — official runs as root. Binding
  :80 as non-root relies on Docker's default ip_unprivileged_port_start=0
  (>= 20.10); with `--network=host` the host sysctl applies instead.
  WORKDIR /etc/traefik (traefik-owned) so relative defaults (acme.json) are
  writable.
- ENTRYPOINT/CMD: `/entrypoint.sh` + `CMD ["traefik"]`, byte-for-byte the
  official Docker Hub image's semantics (traefik-library-image) — NOT the
  source repo's own Dockerfile (`ENTRYPOINT ["/traefik"]`); the Hub image is
  the parity target. EXPOSE 80 mirrors the official image.
- Image build: `docker build --build-arg VERSION=3.7.6 -t localhost/safecontainers/traefik:3.7.6-hardened image/`
- Upstream tests (Class B fallback; the A-embedded integration harness needs
  host docker + host netns + fixed host ports — see ../TESTING.md):
  `docker build --target test` runs `go test` with the same
  checkout/toolchain — see ../upstream-tests/run.sh
- Vanilla baseline: traefik:v3.7.6 (alpine 3.24, published on Docker Hub;
  unprefixed traefik:3.7.6 also exists)
- Test evidence: see ../TESTING.md (2026-07-04: functional 21/21 + vanilla
  parity 20+1skip, upstream quick 8 pkgs ok ×0 fail, trivy 11 vs 0 H/C — all
  11 are bookworm-slim base packages, 0 in the traefik binary; healthcheck
  healthy on both variants)
