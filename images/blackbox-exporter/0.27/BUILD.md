# Build Recipe: blackbox_exporter 0.27.0 (hardened)

- Source: https://github.com/prometheus/blackbox_exporter @ tag `v0.27.0`
- Source pin: commit `46ea0224f57b708fdff317f8872765a77ef64034`
  (v0.27.0 is an annotated tag — the tag object is `6f8e017c...`; the pin is
  the peeled commit from `git ls-remote 'refs/tags/v0.27.0^{}'`, which is
  what the clone checks out. Note: v0.28.0 in the same repo is lightweight —
  check per tag. Verified in-Dockerfile — build fails if the tag no longer
  resolves to this commit.)
- Version lookup: `git ls-remote --tags --refs https://github.com/prometheus/blackbox_exporter.git 'v0.27.*' | sed 's#.*refs/tags/v##' | grep -Ex '0\.27\.[0-9]+' | sort -V | tail -1`
  (prints the newest 0.27.x release tag as a version number)
- Builder image: golang:1.24-alpine, with `GOTOOLCHAIN=go1.24.4` pinned from
  the official v0.27.0 binary's stamp (`--version` → "go version: go1.24.4").
  Note: go.mod says `go 1.23.0` but that is only the minimum; the repo's own pin is `.promu.yml`
  `version: 1.24` (major.minor only — asserted in-Dockerfile against the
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
  `CGO_ENABLED=0 go build -v -ldflags "-X github.com/prometheus/common/version.Version=0.27.0
  -X ...Revision=<commit> -X ...Branch=HEAD -X ...BuildUser=root@$(hostname)
  -X ...BuildDate=<now>  -extldflags '-static'" -o /out/blackbox_exporter .`
  with `GOSUMDB=sum.golang.org` (module downloads integrity-pinned by the
  tag's go.sum). Static binary asserted in-Dockerfile: musl `ldd` reports
  "Not a valid dynamic program" and `go version -m` shows `CGO_ENABLED=0`.
- Flag origin: `.promu.yml` at tag v0.27.0 (the exact prometheus/common
  version ldflags block) + promu defaults (CGO disabled, static →
  `-extldflags '-static'`). The official image (`Dockerfile` at the tag) does
  not compile — it copies the promu-built release binary onto
  quay.io/prometheus/busybox — so .promu.yml is the build-flag source of
  truth for from-source parity (verified via `go version -m` on the 0.28
  line; same recipe here).
- Version stamping: `--version` →
  `blackbox_exporter, version 0.27.0 (branch: HEAD, revision: 46ea022...)`
  — version, branch (detached checkout = "HEAD", same as CI), revision, and
  go toolchain are identical to the official binary's stamp (asserted
  in-Dockerfile); BuildUser/BuildDate match the format, not the historical
  values. Binary size 31,553,256 vs official 31,509,376 (+0.14%: no
  `-trimpath` in the promu recipe, so pclntab embeds the build-dir paths).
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
  file, same path, wired via CMD). (The 0.28 example config adds http_3xx +
  postgresql modules; each version ships its own tag's file by construction.)
- ENTRYPOINT/CMD: `ENTRYPOINT ["/bin/blackbox_exporter"]` +
  `CMD ["--config.file=/etc/blackbox_exporter/config.yml"]`, binary at
  /bin/blackbox_exporter — all mirroring the official image so flag overrides
  behave identically on hardened and vanilla. EXPOSE 9115 (as official).
- HEALTHCHECK: none. Distroless has no shell to run a probe; the official image
  ships no healthcheck either. Tests probe /-/healthy on the mapped :9115
  externally (see ../TESTING.md). (Dockerfile.vanilla — the busybox baseline —
  keeps its own wget-applet healthcheck.)
- Image size: 116 MB (bookworm-slim runtime) → 33.8 MB (distroless static).
- Image build: `docker build --build-arg VERSION=0.27.0 -t localhost/safecontainers/blackbox-exporter:0.27.0-hardened image/`
- Upstream tests (Class B): `docker build --target test` runs
  `go test [-short] ./config/... ./prober/...` on the same
  checkout/toolchain — see ../upstream-tests/run.sh
- Vanilla baseline: prom/blackbox-exporter:v0.27.0 (published on Docker Hub)
- Test evidence (2026-07-04 onboarding): functional 18/18 hardened (+1
  sanctioned icmp skip) and 17/17 vanilla (+2 sanctioned skips); upstream quick
  (`-short ./config/... ./prober/...`) PASS — rerun fully offline
  (`--network none`, `GOPROXY=off`): 65 PASS / 0 FAIL / 3 skips (exactly the
  upstream `testing.Short()` network guards).
- Test evidence (2026-07-04 distroless-static migration): functional 18/18
  hardened (+1 icmp skip) and 17/17 vanilla (+2 skips); upstream quick PASS
  (`ok .../config`, `ok .../prober`); shipped-binary version identity
  re-asserted on the distroless image (`0.27.0 HEAD 46ea022… go1.24.4`).
  See ../TESTING.md for the dated before/after table.
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
