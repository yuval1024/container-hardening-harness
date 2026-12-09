# Build Recipe: coredns 1.13.2 (hardened)

- Source: https://github.com/coredns/coredns @ tag `v1.13.2`
- Source pin: commit `0233f3e7c600b730426628f2cf9c829d404a181f`
  (coredns tags are LIGHTWEIGHT — `git ls-remote 'refs/tags/v1.13.2'` ref SHA
  *is* the commit SHA; no peeled `^{}` form exists. Verified in-Dockerfile —
  build FAILS if the tag no longer resolves to this commit, Chainguard melange
  "expected-commit" practice.)
- Builder image: golang:1.25-alpine, with `GOTOOLCHAIN=go1.25.5` pinned from
  the tag's `.go-version` (also asserted in-Dockerfile against the checkout).
  NOTE: go.mod says `go 1.24.0` but that is only the MINIMUM — the release
  toolchain truth is `.go-version` (the repo Makefile exports
  `GOTOOLCHAIN=go$(cat .go-version)`).
- Runtime image: debian:bookworm-slim (+ ca-certificates only)
- Build command (in-Dockerfile, mirrors `make coredns` of the repo Makefile at
  this tag):
  `CGO_ENABLED=0 go build -v
  -ldflags="-s -w -X github.com/coredns/coredns/coremain.GitCommit=$(git describe --dirty --always)"
  -o coredns .`
  with `GOSUMDB=sum.golang.org` (module downloads integrity-pinned by the
  tag's go.sum). Static binary asserted via ldd. The 1.13.2 Makefile has NO
  build tags (`grpcnotrace` arrived in 1.14.x) — built untagged, deliberately
  different from the 1.14 recipe.
- Flag origin: the repo `Makefile` at tag v1.13.2. The official image
  (`Dockerfile` at the tag) does NOT compile — it copies the prebuilt release
  binary onto gcr.io/distroless/static-debian12:nonroot — so the Makefile is
  the build-flag source of truth for from-source parity.
- Version/commit stamping: lightweight tags make `git describe --dirty
  --always` fall back to the short commit hash, so the shipped stamp is
  IDENTICAL to the official binary's: `-version` →
  `CoreDNS-1.13.2` / `linux/amd64, go1.25.5, 0233f3e` on both.
  Asserted in-Dockerfile (`grep '^CoreDNS-${VERSION}$'`).
- Generated plugin registry (core/plugin/zplugin.go,
  core/dnsserver/zdirectives.go): committed in the repo at the tag; plugin.cfg
  unmodified → no `go generate` step.
- Patches: none
- Capabilities: `setcap cap_net_bind_service=+ep /coredns` in the builder,
  mirroring the official Dockerfile; the security.capability xattr survives
  BuildKit `COPY --from` (verified on the 1.14 image with
  `--sysctl net.ipv4.ip_unprivileged_port_start=1024`).
- User: coredns (uid/gid 10001); official uses distroless `nonroot` (65532).
- Config: none shipped (mirrors official — no Corefile in the image; the
  binary's built-in default serves whoami on `.:53` UDP+TCP). Convention dir
  /etc/coredns is created for mounted Corefiles (`-conf /etc/coredns/Corefile`).
- ENTRYPOINT: `["/coredns"]`, no CMD, binary at /coredns, WORKDIR / — all
  mirroring the official image so arg overrides behave identically on hardened
  and vanilla. EXPOSE 53 53/udp (as official). ENV SSL_CERT_FILE set as
  official does.
- Image build: `docker build --build-arg VERSION=1.13.2 -t localhost/safecontainers/coredns:1.13.2-hardened image/`
- Upstream tests (Class B): `docker build --target test` runs `go test` with
  the same checkout/toolchain/tags — see ../upstream-tests/run.sh
- Known deltas vs official image: as 1.14 (see ../1.14/BUILD.md). Additionally,
  because we pin the RELEASE toolchain (go1.25.5) for exact parity, the
  hardened 1.13.2 binary scans identically to the official one: 19 HIGH/CRIT
  gobinary findings, ALL dependency CVEs pinned by the tag's go.sum (x/crypto,
  x/net, otel, grpc, expr) — no rebuild can fix those; 1.14.4 fixed them by
  upgrading the deps (its gobinary count is 0). Toolchain-vs-CVE tradeoff
  documented in ../TESTING.md.
- Vanilla baseline: coredns/coredns:1.13.2 (published on Docker Hub)
- Test evidence (2026-07-04): functional 18/18 hardened + 17/17+1 sanctioned
  skip vanilla; upstream quick (./core/... ./plugin/file/...) PASS ×2 — second
  run fully offline (`--network none`, `GOPROXY=off`); trivy H/C: hardened 30
  (11 bookworm-slim base + 19 go.sum-pinned deps) vs vanilla 19 (same 19 deps,
  0 OS) — see ../TESTING.md.
