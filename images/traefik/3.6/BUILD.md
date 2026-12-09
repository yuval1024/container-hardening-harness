# Build Recipe: traefik 3.6.22 (hardened)

- Source: https://github.com/traefik/traefik @ tag `v3.6.22`
- Source pin: commit `e15c8f86ba7370d01f529682f3b28d2f1d2bb4b5` (lightweight
  tag — `git ls-remote refs/tags/v3.6.22` returns the commit directly;
  verified in-Dockerfile — build fails if the tag no longer resolves to this
  commit, Chainguard melange "expected-commit" practice)
- Version lookup: `git ls-remote --tags --refs https://github.com/traefik/traefik.git 'v3.6.*' | sed 's#.*refs/tags/v##' | grep -Ex '3\.6\.[0-9]+' | sort -V | tail -1`
  (prints the newest 3.6.x release tag as a version number)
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
- Runtime image: gcr.io/distroless/static-debian13:nonroot, digest-pinned
  `sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c`
  (base chosen per `.claude/skills/distroless-migration/SKILL.md`,
  cosign-verified 2026-07-04 — same digest as
  the nats image). Base already ships ca-certificates + tzdata + glibc +
  loader + /etc/passwd/group (overwritten by ours); final stage has no RUN/apt
  (no shell). Distroless-migrated from debian:bookworm-slim on 2026-07-04.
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
- Version stamping: stamped without the `v` prefix (`Version: 3.6.22`),
  asserted in-Dockerfile and by `upstream-tests/run.sh`.
- Patches: none
- User: traefik (uid/gid 10001), non-root (official runs as root); uid from our
  own `image/passwd` + `image/group` COPY'd over the base's (distroless nonroot
  is 65532); `USER 10001:10001`. WORKDIR /etc/traefik = a builder-built empty
  skeleton COPY'd `--chown=10001:10001` (no shell to mkdir/chown in the final
  stage). Non-root :80 relies on Docker's ip_unprivileged_port_start=0.
- ENTRYPOINT/CMD: `ENTRYPOINT ["/usr/local/bin/traefik"]` + `CMD ["traefik"]`.
  Distroless has no shell → the official-parity `/entrypoint.sh` (shell script)
  cannot exist; ENTRYPOINT is the traefik binary directly. traefik's CLI absorbs
  the same command shapes (flags, subcommands, redundant leading `traefik`
  positional) — `docker run <img> traefik version` and run.sh version identity
  unchanged. CMD stays `["traefik"]` for parity. Sanctioned delta: ../TESTING.md
  "Known deltas" #5. EXPOSE 80 mirrors the official image; no HEALTHCHECK (bash
  /dev/tcp probe needs a shell; official image has none).
- Image build: `docker build --build-arg VERSION=3.6.22 -t localhost/safecontainers/traefik:3.6.22-hardened image/`
- Upstream tests (Class B fallback — see ../TESTING.md):
  `docker build --target test` via ../upstream-tests/run.sh
- Vanilla baseline: traefik:v3.6.22 (alpine 3.24, published on Docker Hub)
- Size (distroless migration, 2026-07-04): hardened 265 MB → 183 MB
  (bookworm-slim → static-debian13; the ~181 MB traefik binary dominates).
- Test evidence: see ../TESTING.md. Initial onboarding (2026-07-04, bookworm-slim):
  functional 21/21 + vanilla 20+1skip, upstream quick 8 pkgs ok.
  Distroless migration (2026-07-04): functional 21/21 hardened + vanilla parity
  20+1skip both versions, upstream quick 8 pkgs ok + shipped-binary version
  identity, G4 filesystem triple-check pass.
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
