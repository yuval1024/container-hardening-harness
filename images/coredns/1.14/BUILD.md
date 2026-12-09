# Build Recipe: coredns 1.14.4 (hardened)

- Source: https://github.com/coredns/coredns @ tag `v1.14.4`
- Source pin: commit `232d7cac38fbb8baeb900150d683e61da288ae75`
  (coredns tags are lightweight — `git ls-remote 'refs/tags/v1.14.4'` ref SHA
  *is* the commit SHA; no peeled `^{}` form exists. Verified in-Dockerfile —
  build fails if the tag no longer resolves to this commit, Chainguard melange
  "expected-commit" practice.)
- Version lookup: `git ls-remote --tags --refs https://github.com/coredns/coredns.git 'v1.14.*' | sed 's#.*refs/tags/v##' | grep -Ex '1\.14\.[0-9]+' | sort -V | tail -1`
  (prints the newest 1.14.x release tag as a version number)
- Builder image: golang:1.26-alpine, with `GOTOOLCHAIN=go1.26.3` pinned from
  the tag's `.go-version` (also asserted in-Dockerfile against the checkout).
  Note: go.mod says `go 1.25.0` but that is only the minimum — the release
  toolchain truth is `.go-version` (the repo Makefile exports
  `GOTOOLCHAIN=go$(cat .go-version)`), and the official 1.14.4 binary confirms
  it: `-version` prints `go1.26.3`.
- Runtime image: `gcr.io/distroless/static-debian13:nonroot`
  @ `sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c`
  (digest-pinned; base chosen per `.claude/skills/distroless-migration/SKILL.md`,
  verified 2026-07-04). The
  base ships ca-certificates, tzdata (zoneinfo) and /tmp, so no
  `ca-certificates` apt install is needed and the final stage has no shell / no
  RUN. uid/gid 10001 via COPY'd `passwd`/`group` over the base's `nonroot`
  (65532). **Distroless runtime migration 2026-07-04** (was
  debian:bookworm-slim + ca-certificates).
  Size 159MB → 77.5MB.
- Build command (in-Dockerfile, mirrors `make coredns` of the repo Makefile at
  this tag):
  `CGO_ENABLED=0 go build -v -tags="grpcnotrace"
  -ldflags="-s -w -X github.com/coredns/coredns/coremain.GitCommit=$(git describe --dirty --always)"
  -o coredns .`
  with `GOSUMDB=sum.golang.org` (module downloads integrity-pinned by the
  tag's go.sum). Static binary asserted in-Dockerfile: musl `ldd` reports
  "Not a valid dynamic program" and `go version -m` shows `CGO_ENABLED=0`.
- Flag origin: the repo `Makefile` at tag v1.14.4 (`GOTAGS?=grpcnotrace`,
  `STRIP_FLAGS?=-s -w`, GitCommit ldflags var). The official image
  (`Dockerfile` at the tag) does not compile — it copies the prebuilt release
  binary onto gcr.io/distroless/static-debian12:nonroot — so the Makefile is
  the build-flag source of truth for from-source parity.
- Version/commit stamping: lightweight tags make `git describe --dirty
  --always` fall back to the short commit hash, so the shipped stamp is
  identical to the official binary's: `-version` →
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
  binary's built-in default serves whoami on `.:53` UDP+TCP). Mounted Corefiles
  use `-conf /etc/coredns/Corefile`; the mount target is auto-created by Docker
  (no mkdir — the distroless final stage has no shell, and the official
  distroless image likewise pre-creates nothing; vanilla parity confirms it).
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
  Official user nonroot(65532) vs our uid 10001. Neither image defines a
  HEALTHCHECK: both are distroless (no shell to run a probe); tests probe :53 externally over UDP+TCP.
- Vanilla baseline: coredns/coredns:1.14.4 (published on Docker Hub)
- Test evidence (distroless migration 2026-07-04): functional 18/18 hardened +
  17/17+1 sanctioned skip vanilla; upstream quick (./core/... ./plugin/file/...)
  PASS (the `test` stage is `FROM builder` — untouched by this runtime-only
  migration). setcap xattr verified to survive `COPY --from` into distroless
  (`getcap /coredns` → `cap_net_bind_service=ep`; uid 10001 binds :53 with
  `--sysctl net.ipv4.ip_unprivileged_port_start=1024`, i.e. without Docker's
  default port-0 allowance). See ../TESTING.md.
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
