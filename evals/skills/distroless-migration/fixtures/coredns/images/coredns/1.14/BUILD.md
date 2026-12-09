# Build Recipe: coredns 1.14.4 (hardened)

- Source: https://github.com/coredns/coredns @ tag `v1.14.4`
- Source pin: commit `232d7cac38fbb8baeb900150d683e61da288ae75`
  (coredns tags are LIGHTWEIGHT — `git ls-remote 'refs/tags/v1.14.4'` ref SHA
  *is* the commit SHA; no peeled `^{}` form exists. Verified in-Dockerfile —
  build FAILS if the tag no longer resolves to this commit, Chainguard melange
  "expected-commit" practice.)
- Builder image: golang:1.26-alpine, with `GOTOOLCHAIN=go1.26.3` pinned from
  the tag's `.go-version` (also asserted in-Dockerfile against the checkout).
  NOTE: go.mod says `go 1.25.0` but that is only the MINIMUM — the release
  toolchain truth is `.go-version` (the repo Makefile exports
  `GOTOOLCHAIN=go$(cat .go-version)`), and the official 1.14.4 binary confirms
  it: `-version` prints `go1.26.3`.
- Runtime image: debian:bookworm-slim (+ ca-certificates only)
- Build command (in-Dockerfile, mirrors `make coredns` of the repo Makefile at
  this tag):
  `CGO_ENABLED=0 go build -v -tags="grpcnotrace"
  -ldflags="-s -w -X github.com/coredns/coredns/coremain.GitCommit=$(git describe --dirty --always)"
  -o coredns .`
  with `GOSUMDB=sum.golang.org` (module downloads integrity-pinned by the
  tag's go.sum). Static binary asserted via ldd.
- Flag origin: the repo `Makefile` at tag v1.14.4 (`GOTAGS?=grpcnotrace`,
  `STRIP_FLAGS?=-s -w`, GitCommit ldflags var). The official image
  (`Dockerfile` at the tag) does NOT compile — it copies the prebuilt release
  binary onto gcr.io/distroless/static-debian12:nonroot — so the Makefile is
  the build-flag source of truth for from-source parity.
- Version/commit stamping: lightweight tags make `git describe --dirty
  --always` fall back to the short commit hash, so the shipped stamp is
  IDENTICAL to the official binary's: `-version` →
  `CoreDNS-1.14.4` / `linux/amd64, go1.26.3, 232d7ca` on both.
  Asserted in-Dockerfile (`grep '^CoreDNS-${VERSION}$'`).
- Generated plugin registry (core/plugin/zplugin.go,
  core/dnsserver/zdirectives.go): committed in the repo at the tag; plugin.cfg
  unmodified → no `go generate` step (the Makefile `check` target is a no-op
  for an unmodified checkout).
- Patches: none
- Capabilities: `setcap cap_net_bind_service=+ep /coredns` in the builder,
  mirroring the official Dockerfile; the security.capability xattr survives
  BuildKit `COPY --from` (verified: binds :53 as uid 10001 with
  `--sysctl net.ipv4.ip_unprivileged_port_start=1024`).
- User: coredns (uid/gid 10001); official uses distroless `nonroot` (65532).
- Config: none shipped (mirrors official — no Corefile in the image; the
  binary's built-in default serves whoami on `.:53` UDP+TCP). Convention dir
  /etc/coredns is created for mounted Corefiles (`-conf /etc/coredns/Corefile`).
- ENTRYPOINT: `["/coredns"]`, no CMD, binary at /coredns, WORKDIR / — all
  mirroring the official image so arg overrides behave identically on hardened
  and vanilla. EXPOSE 53 53/udp (as official). ENV SSL_CERT_FILE set as
  official does.
- Image build: `docker build --build-arg VERSION=1.14.4 -t localhost/safecontainers/coredns:1.14.4-hardened image/`
- Upstream tests (Class B): `docker build --target test` runs `go test` with
  the same checkout/toolchain/tags — see ../upstream-tests/run.sh
- Known deltas vs official image: official copies the prebuilt release binary
  onto distroless/static (bazel-assembled) and setcaps it;
  ours compiles the verified tag checkout with the identical recipe/toolchain.
  Official user nonroot(65532) vs our coredns(10001). Official has no
  HEALTHCHECK (no shell); ours probes TCP :53 via bash /dev/tcp.
- Vanilla baseline: coredns/coredns:1.14.4 (published on Docker Hub)
- Test evidence (2026-07-04): functional 18/18 hardened + 17/17+1 sanctioned
  skip vanilla; upstream quick (./core/... ./plugin/file/...) PASS ×2 — second
  run fully offline (`--network none`, `GOPROXY=off`); trivy H/C: hardened 11
  (all bookworm-slim base pkgs, 0 in the coredns binary) vs vanilla 0
  (distroless) — known Go-image base delta, see ../TESTING.md.
