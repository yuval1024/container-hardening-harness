# Build Recipe: node_exporter 1.11.1 (hardened)

- Source: https://github.com/prometheus/node_exporter.git, tag `v1.11.1`
  (annotated tag — commit pin below is the peeled form from
  `git ls-remote 'refs/tags/v1.11.1^{}'`)
- Source commit: `0dd664dece3f8319f6bec5a221acd2c7ad13a23d`
  (asserted in-Dockerfile after `git clone --depth 1 --branch v1.11.1`)
- Version lookup: `git ls-remote --tags --refs https://github.com/prometheus/node_exporter.git 'v1.11.*' | sed 's#.*refs/tags/v##' | grep -Ex '1\.11\.[0-9]+' | sort -V | tail -1`
  (prints the newest 1.11.x release tag as a version number)
- Builder image: `golang:1.26-alpine` (+ `git bash sed` — bash and GNU sed
  are for the test stage's `./ttar` fixture extractor, which busybox sed
  cannot run: it chokes on NUL bytes)
- Runtime image: `gcr.io/distroless/static-debian13:nonroot`
  @ `sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c`
  (digest-pinned; cosign-verified on 2026-07-04; base chosen per
  `.claude/skills/distroless-migration/SKILL.md` — keyless OIDC issuer `accounts.google.com`,
  identity `keyless@distroless.iam.gserviceaccount.com`). No packages and no
  RUN (no shell exists in distroless): the binary is static and dials nothing
  out. uid/gid 10001 comes from our own `image/passwd` + `image/group` COPY'd
  over the base's `nonroot` (65532); the writable textfile-collector directory
  (`/var/lib/node_exporter/textfile_collector`) ships as a builder-staged
  skeleton COPY'd with uid-10001 ownership.
- Toolchain: `GOTOOLCHAIN=go1.26.1`, `GOSUMDB=sum.golang.org`.
  Pin rationale: `.promu.yml` at the tag pins the minor (`go: version:
  1.26`); the exact patch level is the official v1.11.1 binary's own stamp
  (`--version` → `go version: go1.26.1`). go.mod's `go 1.25.0` is only a
  floor (coredns `.go-version` lesson). The same toolchain release also
  means zero stdlib CVE delta vs the official binary.
- Build command (mirrors `promu build` with `.promu.yml` at the tag —
  promu default `CGO_ENABLED=0`, no extra go flags, unstripped):

  ```
  CGO_ENABLED=0 go build -v \
    -ldflags "-X github.com/prometheus/common/version.Version=1.11.1 \
              -X github.com/prometheus/common/version.Revision=0dd664dece3f8319f6bec5a221acd2c7ad13a23d \
              -X github.com/prometheus/common/version.Branch=HEAD \
              -X github.com/prometheus/common/version.BuildUser=root@safecontainers \
              -X github.com/prometheus/common/version.BuildDate=<UTC now>" \
    -o /out/node_exporter .
  ```

  Flag origin: `.promu.yml` `build.ldflags` at the tag (the five
  prometheus/common version stamps; Branch resolves to `HEAD` on a detached
  tag checkout exactly like the official release). The official image
  (repo `Dockerfile` at the tag) copies the prebuilt promu binary onto
  quay.io/prometheus/busybox — it contains no build flags; the flag truth
  is `.promu.yml` (Go-project rule from the caddy retro).
- In-Dockerfile assertions: tag commit == pin; binary is static (musl `ldd`
  reports "Not a valid dynamic program", `go version -m` shows `CGO_ENABLED=0`);
  `--version` output contains `version 1.11.1 (branch: HEAD, revision:
  0dd664dece3f8319f6bec5a221acd2c7ad13a23d)`.
- Patches: none (`image/patches/` empty)
- Image layout parity with official: binary at `/bin/node_exporter`
  (distroless symlinks /bin → /usr/bin), `EXPOSE 9100`, `USER` non-root,
  `ENTRYPOINT ["/bin/node_exporter"]`, no CMD. Deltas: uid 10001 vs nobody
  65534; distroless static-debian13 base vs busybox;
  no HEALTHCHECK (matches the official image; distroless has no shell to run a
  probe); BuildUser/BuildDate stamps differ.
- Image size: 98.6 MB (bookworm-slim runtime) → 26.0 MB (distroless static).
- Build: `docker build --build-arg VERSION=1.11.1 -t localhost/safecontainers/node-exporter:1.11.1-hardened image/`
- Production note: for HOST metrics run with
  `--pid=host -v /:/host:ro,rslave` and `--path.rootfs=/host`; in-container
  the exporter reads the container's own /proc & /sys (what our tests use).
- Test evidence (2026-07-04 onboarding, bookworm-slim runtime): functional
  13/13 hardened + 13/13 vanilla; upstream quick `go test -short
  ./collector/...` PASS ×2 (second run offline: `--network none` +
  `GOPROXY=off`); upstream full `./...` PASS (root-package tests exec the
  shipped binary from GOPATH/bin — TestFileDescriptorLeak,
  TestHandlingOfDuplicatedMetrics PASS); healthcheck `healthy` on both.
- Test evidence (2026-07-04 distroless-static migration): functional 13/13
  hardened + 13/13 vanilla; upstream quick PASS (`ok .../collector`, test
  stage `FROM builder` is untouched by the migration); shipped-binary version
  identity re-asserted on the distroless image (`1.11.1 HEAD 0dd664d… go1.26.1`).
  G4 tar-export triple (`/tmp`, `ca-certificates.crt`, `/usr/share/zoneinfo/`)
  present; `/etc/passwd` = `node_exporter:x:10001:10001:node_exporter:/:/sbin/nologin`;
  textfile skeleton `/var/lib/node_exporter/textfile_collector` present, owned
  10001:10001; no shell/id/apt binaries; `Config.User=10001:10001`,
  `Config.Healthcheck=<nil>`, ENTRYPOINT unchanged. See ../TESTING.md for the
  dated before/after table.
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
