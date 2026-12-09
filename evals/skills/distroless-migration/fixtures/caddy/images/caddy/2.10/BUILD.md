# Build Recipe: caddy 2.10.2 (hardened)

- Source: https://github.com/caddyserver/caddy @ tag `v2.10.2`
- Source pin: peeled tag commit `551f793700fe1550845c824470b623fd1aa03d36`
  (`git ls-remote 'refs/tags/v2.10.2^{}'`; verified in-Dockerfile — build FAILS
  if the tag no longer resolves to this commit)
- Support reality: upstream only patches the NEWEST minor — 2.10.2 is the
  final 2.10.x release, and caddyserver/caddy-docker only maintains a 2.11/
  build. The official caddy:2.10.2 image is frozen as-built (alpine 3.22, Go
  toolchain of its release day); this hardened image rebuilds the tag on a
  current base + current toolchain instead.
- Builder image: golang:1.25-alpine (GO_VERSION build-arg; go.mod of v2.10.2:
  `go 1.25`)
- Runtime image: debian:bookworm-slim (+ ca-certificates, media-types)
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
- Config / user / ENTRYPOINT policy: identical to 2.11 (see ../2.11/BUILD.md)
- Image build: `docker build --build-arg VERSION=2.10.2 -t localhost/safecontainers/caddy:2.10.2-hardened image/`
- Upstream tests (Class B): see ../upstream-tests/run.sh
- Vanilla baseline: caddy:2.10.2 (alpine-based, published but frozen)
- Test evidence: see ../TESTING.md (2026-07-04: functional 22/22 + vanilla
  parity, upstream quick PASS, trivy hardened 36 vs vanilla 53 H/C — current
  toolchain rebuild removes 7 stdlib CVEs from the binary; the 25 remaining
  gobinary findings are dependency CVEs pinned by the tag's go.sum, the cost
  of an EOL minor)
