# Build Recipe: caddy 2.10.2 (hardened)

- Source: https://github.com/caddyserver/caddy @ tag `v2.10.2`
- Source pin: peeled tag commit `551f793700fe1550845c824470b623fd1aa03d36`
  (`git ls-remote 'refs/tags/v2.10.2^{}'`; verified in-Dockerfile — build fails
  if the tag no longer resolves to this commit)
- Version lookup: `git ls-remote --tags --refs https://github.com/caddyserver/caddy.git 'v2.10.*' | sed 's#.*refs/tags/v##' | grep -Ex '2\.10\.[0-9]+' | sort -V | tail -1`
  (prints the newest 2.10.x release tag as a version number)
- Support reality: upstream only patches the newest minor — 2.10.2 is the
  final 2.10.x release, and caddyserver/caddy-docker only maintains a 2.11/
  build. The official caddy:2.10.2 image is frozen as-built (alpine 3.22, Go
  toolchain of its release day); this hardened image rebuilds the tag on a
  current base + current toolchain instead.
- Builder image: golang:1.25-alpine (GO_VERSION build-arg; go.mod of v2.10.2:
  `go 1.25`)
- Runtime image: `gcr.io/distroless/static-debian13:nonroot`
  @ `sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c`
  (digest-pinned; cosign-verified on 2026-07-04; base chosen per
  `.claude/skills/distroless-migration/SKILL.md` — keyless OIDC issuer `accounts.google.com`,
  identity `keyless@distroless.iam.gserviceaccount.com`). The base already ships
  ca-certificates and media-types (`/etc/mime.types`); the final stage has no
  RUN (no shell in distroless). See ../2.11/BUILD.md for the full rationale.
- Build command (in-Dockerfile):
  `CGO_ENABLED=0 go build -trimpath -mod=readonly -tags nobadger,nomysql,nopgx
  -ldflags "-s -w -X github.com/caddyserver/caddy/v2.CustomVersion=v2.10.2"
  -o caddy ./cmd/caddy`
  (static binary asserted; module downloads integrity-pinned by the tag's go.sum)
- Flag origin: `.goreleaser.yml` at tag v2.10.2 (identical flags/tags to
  v2.11.4 — see ../2.11/BUILD.md for the goreleaser wrapper-module note and
  the CustomVersion version-stamping rationale)
- Shipped `caddy version` →
  `v2.10.2 551f793700fe1550845c824470b623fd1aa03d36 (22 Aug 25 21:29 UTC)`;
  asserted in-Dockerfile.
- Patches: none
- Config / user / ENTRYPOINT policy: identical to 2.11 (see ../2.11/BUILD.md) —
  uid 10001 via COPY'd `image/passwd`+`image/group`, `/config`+`/data` writable
  XDG skeletons COPY'd `--chown=10001:10001` from the builder, HEALTHCHECK
  removed (bash `/dev/tcp` probe unavailable without a shell), `USER 10001:10001`.
- Image size: 129 MB (bookworm-slim runtime) → 46.6 MB (distroless static).
- Image build: `docker build --build-arg VERSION=2.10.2 -t localhost/safecontainers/caddy:2.10.2-hardened image/`
- Upstream tests (Class B): see ../upstream-tests/run.sh
- Vanilla baseline: caddy:2.10.2 (alpine-based, published but frozen)
- Test evidence: see ../TESTING.md (2026-07-04 onboarding: functional 22/22 +
  vanilla parity, upstream quick PASS. Distroless migration 2026-07-04:
  functional 22/22 hardened + 21/1-skip vanilla, upstream quick PASS)
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
