# Build Recipe: traefik 3.7.6 (hardened)

- Source: https://github.com/traefik/traefik @ tag `v3.7.6`
- Source pin: commit `1afefcd7149ff331fa73ef62fb3dd69e3ced37ba` (lightweight
  tag — `git ls-remote refs/tags/v3.7.6` returns the commit directly; verified
  in-Dockerfile — build fails if the tag no longer resolves to this commit,
  Chainguard melange "expected-commit" practice)
- Version lookup: `git ls-remote --tags --refs https://github.com/traefik/traefik.git 'v3.7.*' | sed 's#.*refs/tags/v##' | grep -Ex '3\.7\.[0-9]+' | sort -V | tail -1`
  (prints the newest 3.7.x release tag as a version number)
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
- Runtime image: gcr.io/distroless/static-debian13:nonroot, digest-pinned
  `sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c`
  (base chosen per `.claude/skills/distroless-migration/SKILL.md`,
  cosign-verified 2026-07-04 — same digest as
  the nats image; verify command in `.claude/skills/distroless-migration/
  SKILL.md` hard rule 2). The base already ships ca-certificates (TLS roots for
  ACME/upstreams) + tzdata (the exact runtime deps the official alpine image
  apk-installs), glibc + loader, and /etc/passwd+group (overwritten by ours), so
  the final stage has no RUN/apt (a shell does not exist on distroless).
  Distroless-migrated from debian:bookworm-slim on 2026-07-04.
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
- User: traefik (uid/gid 10001), non-root — official runs as root. uid comes
  from our own `image/passwd` + `image/group` COPY'd over the base's (distroless
  `nonroot` is 65532); `USER 10001:10001`. Binding :80 as non-root relies on
  Docker's default ip_unprivileged_port_start=0 (>= 20.10); with `--network=host`
  the host sysctl applies instead. WORKDIR /etc/traefik (a builder-built empty
  skeleton COPY'd `--chown=10001:10001`, since the final stage has no shell to
  mkdir/chown) so relative defaults (acme.json) are writable.
- ENTRYPOINT/CMD: `ENTRYPOINT ["/usr/local/bin/traefik"]` + `CMD ["traefik"]`.
  Distroless has no shell, so the official-parity `/entrypoint.sh` (a shell
  script — the Hub traefik-library-image's own entrypoint) cannot exist;
  ENTRYPOINT is the traefik binary directly (exec form). traefik's own CLI
  absorbs the same command shapes the wrapper forwarded: flags
  (`traefik --api.insecure ...`), subcommands (`traefik version`), and a
  redundant leading `traefik` positional (`traefik traefik [version]` behaves as
  `traefik [version]` — verified, so `docker run <img> traefik version` and the
  upstream run.sh version-identity check are unchanged). CMD stays `["traefik"]`
  for official parity so full-command-override behaviour is unchanged. Sanctioned
  delta: ../TESTING.md "Known deltas" #5. EXPOSE 80 mirrors the official image.
  No HEALTHCHECK: distroless has no shell to run a probe, and the
  official alpine image defines none either.
- Image build: `docker build --build-arg VERSION=3.7.6 -t localhost/safecontainers/traefik:3.7.6-hardened image/`
- Upstream tests (Class B fallback; the A-embedded integration harness needs
  host docker + host netns + fixed host ports — see ../TESTING.md):
  `docker build --target test` runs `go test` with the same
  checkout/toolchain — see ../upstream-tests/run.sh
- Vanilla baseline: traefik:v3.7.6 (alpine 3.24, published on Docker Hub;
  unprefixed traefik:3.7.6 also exists)
- Size (distroless migration, 2026-07-04): hardened 264 MB → 182 MB
  (bookworm-slim → static-debian13; the ~180 MB traefik binary dominates, so the
  base swap accounts for the delta — now smaller than the 189 MB alpine vanilla).
- Test evidence: see ../TESTING.md. Initial onboarding (2026-07-04, bookworm-slim):
  functional 21/21 + vanilla 20+1skip, upstream quick 8 pkgs ok.
  Distroless migration (2026-07-04): functional 21/21 hardened + vanilla parity
  20+1skip both versions, upstream quick 8 pkgs ok + shipped-binary version
  identity, G4 filesystem triple-check pass (/tmp + ca-certificates.crt +
  zoneinfo present).
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
