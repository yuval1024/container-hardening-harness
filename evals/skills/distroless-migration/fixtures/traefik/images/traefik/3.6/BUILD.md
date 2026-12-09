# Build Recipe: traefik 3.6.22 (hardened)

- Source: https://github.com/traefik/traefik @ tag `v3.6.22`
- Source pin: commit `e15c8f86ba7370d01f529682f3b28d2f1d2bb4b5` (lightweight
  tag — `git ls-remote refs/tags/v3.6.22` returns the commit directly;
  verified in-Dockerfile — build FAILS if the tag no longer resolves to this
  commit, Chainguard melange "expected-commit" practice)
- Support status: previous minor, still co-patched upstream — 3.6.22 was
  released the same day as 3.7.6 (2026-06-30), both built with go1.25.11.
- Builder image: golang:1.25-alpine (GO_VERSION build-arg; go.mod of v3.6.22:
  `go 1.25.0`)
- WebUI builder image: node:24-alpine3.22 (NODE_IMAGE build-arg — the exact
  image upstream pins in `webui/buildx.Dockerfile` at this tag, identical to
  the 3.7.6 pin). Yarn 4.9.1 pinned by `webui/package.json` `packageManager`
  via corepack; `yarn.lock` + `.yarnrc.yml` (`enableScripts: false`) pin and
  sandbox the dependency install. Assets: `yarn install --immutable &&
  yarn build` (vite, outDir ./static), embedded via `webui/embed.go`.
- Runtime image: debian:bookworm-slim (+ ca-certificates, tzdata)
- Build command (in-Dockerfile):
  `CGO_ENABLED=0 go build -trimpath -ldflags "-s -w
  -X github.com/traefik/traefik/v3/pkg/version.Version=3.6.22
  -X github.com/traefik/traefik/v3/pkg/version.Codename=ramequin
  -X github.com/traefik/traefik/v3/pkg/version.BuildDate=<UTC now>"
  -o traefik ./cmd/traefik`
  (static binary asserted; module downloads integrity-pinned by the tag's go.sum)
- Flag origin: `.goreleaser.yml.tmpl` at tag v3.6.22 (identical to the 3.7.6
  template, verified by diff), rendered by `go run ./internal/release` —
  CGO_ENABLED=0, `-trimpath`, ldflags `-s -w -X pkg/version.Version/Codename/
  BuildDate`. Codename `ramequin` from release.yaml `env.CODENAME` at this
  tag. Shipped binary is byte-count-identical to the official release binary
  (181,244,088 B).
- Version stamping: stamped WITHOUT the `v` prefix (`Version: 3.6.22`),
  asserted in-Dockerfile and by `upstream-tests/run.sh`.
- Patches: none
- User: traefik (uid/gid 10001), non-root (official runs as root); WORKDIR
  /etc/traefik. Non-root :80 relies on Docker's ip_unprivileged_port_start=0.
- ENTRYPOINT/CMD: `/entrypoint.sh` + `CMD ["traefik"]` (official Hub image
  semantics, traefik-library-image). EXPOSE 80 mirrors the official image.
- Image build: `docker build --build-arg VERSION=3.6.22 -t localhost/safecontainers/traefik:3.6.22-hardened image/`
- Upstream tests (Class B fallback — see ../TESTING.md):
  `docker build --target test` via ../upstream-tests/run.sh
- Vanilla baseline: traefik:v3.6.22 (alpine 3.24, published on Docker Hub)
- Test evidence: see ../TESTING.md (2026-07-04: functional 21/21 + vanilla
  parity 20+1skip, upstream quick 8 pkgs ok ×0 fail, trivy 11 vs 0 H/C — all
  11 are bookworm-slim base packages, 0 in the traefik binary; healthcheck
  healthy on both variants)
