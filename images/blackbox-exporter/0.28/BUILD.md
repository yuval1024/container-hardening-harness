# Build Recipe: blackbox_exporter 0.28.0 (hardened)

- Source: https://github.com/prometheus/blackbox_exporter @ tag `v0.28.0`
- Source pin: commit `5a059bee8d8ffa4e75947c5055fb0abeefc582e6`
  (v0.28.0 is a lightweight tag — `git ls-remote 'refs/tags/v0.28.0'` ref SHA
  *is* the commit SHA; no peeled `^{}` form exists. Note: v0.27.0 in the same
  repo is annotated — check per tag. Verified in-Dockerfile — build fails if
  the tag no longer resolves to this commit, Chainguard melange
  "expected-commit" practice.)
- Version lookup: `git ls-remote --tags --refs https://github.com/prometheus/blackbox_exporter.git 'v0.28.*' | sed 's#.*refs/tags/v##' | grep -Ex '0\.28\.[0-9]+' | sort -V | tail -1`
  (prints the newest 0.28.x release tag as a version number)
- Builder image: golang:1.25-alpine, with `GOTOOLCHAIN=go1.25.5` pinned from
  the official v0.28.0 binary's stamp (`--version` → "go version: go1.25.5").
  Note: go.mod says `go 1.24.0` but that is only the minimum; the repo's own pin is `.promu.yml`
  `version: 1.25` (major.minor only — asserted in-Dockerfile against the
  checkout), and the exact patch truth is the official binary's stamp.
- Runtime image: `gcr.io/distroless/static-debian13:nonroot`
  @ `sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c`
  (digest-pinned; cosign-verified on 2026-07-04; base chosen per
  `.claude/skills/distroless-migration/SKILL.md` — keyless OIDC issuer `accounts.google.com`,
  identity `keyless@distroless.iam.gserviceaccount.com`). The base already
  ships `/etc/ssl/certs/ca-certificates.crt` (TLS roots for https probes), so
  no `apt-get install ca-certificates` layer is needed and the final stage
  has no RUN (no shell exists in distroless).
- Build command (in-Dockerfile, mirrors the promu release recipe from
  `.promu.yml` at this tag):
  `CGO_ENABLED=0 go build -v -ldflags "-X github.com/prometheus/common/version.Version=0.28.0
  -X ...Revision=<commit> -X ...Branch=HEAD -X ...BuildUser=root@$(hostname)
  -X ...BuildDate=<now>  -extldflags '-static'" -o /out/blackbox_exporter .`
  with `GOSUMDB=sum.golang.org` (module downloads integrity-pinned by the
  tag's go.sum). Static binary asserted in-Dockerfile: musl `ldd` reports
  "Not a valid dynamic program" and `go version -m` shows `CGO_ENABLED=0`.
- Flag origin: `.promu.yml` at tag v0.28.0 (the exact prometheus/common
  version ldflags block) + promu defaults (CGO disabled, static →
  `-extldflags '-static'`). The official image (`Dockerfile` at the tag) does
  not compile — it copies the promu-built release binary onto
  quay.io/prometheus/busybox — so .promu.yml is the build-flag source of
  truth for from-source parity. Verified via `go version -m` against the
  official binary: dep graph, toolchain, GOOS/GOARCH/GOAMD64,
  DefaultGODEBUG, and vcs stamps come out identical; the embedded ldflags
  differ only in BuildUser/BuildDate values.
- Version stamping: `--version` →
  `blackbox_exporter, version 0.28.0 (branch: HEAD, revision: 5a059be...)`
  — version, branch (detached checkout = "HEAD", same as CI), revision, and
  go toolchain are identical to the official binary's stamp (asserted
  in-Dockerfile); BuildUser/BuildDate match the format, not the historical
  values. Binary size 33,808,961 vs official 33,759,273 (+0.15%: no
  `-trimpath` in the promu recipe, so pclntab embeds the build-dir paths —
  ours is /src, CI's differs).
- Patches: none
- User: blackbox (uid/gid 10001) via our own `image/passwd` + `image/group`
  COPY'd over the base's `nonroot` (distroless nonroot is 65532);
  `USER 10001:10001`. The official image runs as root (kept for the icmp
  prober's raw sockets) — dropping root is the hardening delta, and the icmp
  module is the documented, sanctioned casualty (needs CAP_NET_RAW or an
  ambient-caps/ping_group_range arrangement; see ../TESTING.md), unchanged by
  the distroless migration.
- Config: the tag's example `blackbox.yml` shipped at
  /etc/blackbox_exporter/config.yml — exactly like the official image (same
  file, same path, wired via CMD).
- ENTRYPOINT/CMD: `ENTRYPOINT ["/bin/blackbox_exporter"]` +
  `CMD ["--config.file=/etc/blackbox_exporter/config.yml"]`, binary at
  /bin/blackbox_exporter — all mirroring the official image so flag overrides
  behave identically on hardened and vanilla. EXPOSE 9115 (as official).
- HEALTHCHECK: none. Distroless has no shell to run a probe; the official image
  ships no healthcheck either. Tests probe /-/healthy on the mapped :9115
  externally (see ../TESTING.md). (Dockerfile.vanilla — the busybox baseline —
  keeps its own wget-applet healthcheck.)
- Image size: 118 MB (bookworm-slim runtime) → 36.0 MB (distroless static).
- Image build: `docker build --build-arg VERSION=0.28.0 -t localhost/safecontainers/blackbox-exporter:0.28.0-hardened image/`
- Upstream tests (Class B): `docker build --target test` runs
  `go test [-short] ./config/... ./prober/...` on the same
  checkout/toolchain — see ../upstream-tests/run.sh
- Vanilla baseline: prom/blackbox-exporter:v0.28.0 (published on Docker Hub)
- Test evidence (2026-07-04 onboarding): functional 18/18 hardened (+1
  sanctioned icmp skip) and 17/17 vanilla (+2 sanctioned skips); upstream quick
  (`-short ./config/... ./prober/...`) PASS — rerun fully offline
  (`--network none`, `GOPROXY=off`): 75 PASS / 0 FAIL / 3 skips (exactly the
  upstream `testing.Short()` network guards); healthcheck healthy on both
  variants.
- Test evidence (2026-07-04 distroless-static migration): functional 18/18
  hardened (+1 icmp skip) and 17/17 vanilla (+2 skips); upstream quick PASS
  (`ok .../config`, `ok .../prober`); shipped-binary version identity
  re-asserted on the distroless image (`0.28.0 HEAD 5a059be… go1.25.5`).
  See ../TESTING.md for the dated before/after table.
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
