# Build Recipe: etcd 3.5.32 (hardened)

- Source: https://github.com/etcd-io/etcd @ tag `v3.5.32` (3.5 maintenance line)
- Source pin: peeled tag commit `32c8992df2e62e8a99decde1e7abcb3cc40cb5e6`
  (`git ls-remote 'refs/tags/v3.5.32^{}'` — etcd tags are annotated, the
  unpeeled hash is the tag object; verified in-Dockerfile — build fails if the
  tag no longer resolves to this commit, Chainguard melange "expected-commit"
  practice)
- Version lookup: `git ls-remote --tags --refs https://github.com/etcd-io/etcd.git 'v3.5.*' | sed 's#.*refs/tags/v##' | grep -Ex '3\.5\.[0-9]+' | sort -V | tail -1`
  (prints the newest 3.5.x release tag as a version number)
- Builder image: golang:1.25-alpine (+ git, bash). go.mod of v3.5.32:
  `go 1.25.0`, `toolchain go1.25.11`; builder provided go1.25.11 exactly
  (stamped into the binary, see below)
- Runtime image: `gcr.io/distroless/static-debian13:nonroot`
  @ `sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c`
  (digest-pinned; base chosen per `.claude/skills/distroless-migration/SKILL.md`,
  cosign-verified 2026-07-04 — keyless OIDC issuer `accounts.google.com`,
  identity `keyless@distroless.iam.gserviceaccount.com`). The base already ships
  ca-certificates (peer/client TLS roots) and tzdata (zoneinfo) and sets
  `SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt`, so no
  `apt-get install ca-certificates` layer is needed and the final stage has no RUN
  (no shell exists in distroless). All three binaries are static pure-Go — no
  ldconfig, no shared libs copied. This is the same base family the official
  image uses (it copies prebuilt binaries onto gcr.io/distroless/static-debian11
  at this tag), so the hardened and vanilla images are now genuine peers.
- Build command (in-Dockerfile): `GO_BUILD_FLAGS="-v" ./build.sh` — exactly
  upstream's `make build` target at this tag (release-3.5 keeps the build
  script at the repo root and does not pass -mod=readonly, unlike 3.6). Per
  module the script runs (server -> bin/etcd, etcdctl -> bin/etcdctl,
  etcdutl -> bin/etcdutl):
  `CGO_ENABLED=0 go build -v -trimpath -installsuffix=cgo
  -ldflags="-X=go.etcd.io/etcd/api/v3/version.GitSHA=32c8992" -o bin/<b> .`
  (module downloads integrity-pinned by each module's go.sum at the tag)
- Flag origin: upstream's own build system — `Makefile` `build` target +
  `./build.sh` at tag v3.5.32; the release pipeline runs the same script. No
  flags were invented or overridden.
- Version stamping: upstream's own ldflags var
  `go.etcd.io/etcd/api/v3/version.GitSHA` = short commit hash (set by the
  build script from the verified checkout). Asserted in-Dockerfile:
  `etcd --version` must report `etcd Version: 3.5.32`, `Git SHA: 32c8992`,
  and etcdctl/etcdutl must report their versions; all three binaries asserted
  static (musl `ldd` reports "Not a valid dynamic program" and
  `go version -m` shows `CGO_ENABLED=0`). Shipped `etcd --version` -> Go Version: go1.25.11.
- Multi-module note: etcd has separate go.mod files per component (server,
  etcdctl, etcdutl; no go.work at this tag; release-3.5 additionally carries
  the deprecated client/v2 module) — the build script compiles each module in
  its own directory; the local `replace` directives in each go.mod keep all
  inter-module deps at the checkout.
- Patches: none
- User: etcd (uid/gid 10001) via our own `image/passwd` + `image/group` COPY'd
  over the base's (distroless `nonroot` is 65532); `USER 10001:10001`. Official
  image runs USER 0 — deliberate delta.
- Data dirs: `/var/lib/etcd` (0700, WORKDIR + default data-dir parent) and the
  legacy `/var/etcd` are empty skeletons built in the builder
  (`mkdir -p /out/skel/var/{etcd,lib/etcd}`, `chmod 700 …/var/lib/etcd`) and
  COPY'd `--chown=10001:10001` into the final stage (no shell to mkdir/chown).
  `/var/lib/etcd` is copied as an entry of its parent (`/out/skel/var/lib` →
  `/var/lib`, which pre-exists in the base) so mode 0700 survives the COPY — a
  directory-contents COPY resets the top dir to 0755 and etcd then logs a
  "recommended permission -rwx------" warning every start. `--chown` makes
  anonymous and named volumes mounted at `/var/lib/etcd` inherit uid-10001
  ownership (the persistence-across-restart-on-named-volume + default-CMD tests
  depend on it).
- HEALTHCHECK: none. Distroless has no shell to run a probe; the official distroless image
  ships none either. Tests probe the mapped client port externally (../TESTING.md).
  Dockerfile.vanilla defines none either.
- Image size: 175 MB (bookworm-slim runtime) → 93.4 MB (distroless static).
- ENTRYPOINT: none (CMD-only `["/usr/local/bin/etcd"]`, WORKDIR
  /var/lib/etcd), mirroring the official image exactly so full-command
  overrides behave identically on hardened and vanilla.
- Image build: `docker build --build-arg VERSION=3.5.32 -t localhost/safecontainers/etcd:3.5.32-hardened image/`
- Upstream tests (Class B): `docker build --target test` runs the official
  per-module `go test -short` unit suite with the same checkout/toolchain
  (incl. client/v2 on this branch) — see ../upstream-tests/run.sh
- Known deltas vs official image: the official gcr.io/etcd-development/etcd
  image does not compile — its Dockerfile-release.amd64 at the tag ADDs
  prebuilt release binaries onto gcr.io/distroless/static-debian11
  (digest-pinned) and runs as root. Ours compiles the verified tag checkout
  with the same script/flags. No Docker Hub library image exists; mirror:
  quay.io/coreos/etcd.
- Vanilla baseline: gcr.io/etcd-development/etcd:v3.5.32
- Test evidence (2026-07-04 onboarding): functional 17/17 hardened +
  16/16(+1 sanctioned skip) vanilla, upstream quick 32 pkg ok / 0 FAIL.
- Test evidence (2026-07-04 distroless-static migration): functional 17/17
  hardened + 16/16(+1 sanctioned skip) vanilla; upstream quick 32 pkg ok / 0
  FAIL, shipped-binary `etcd --version`/`etcdctl version` identity re-asserted
  on the distroless image (etcd 3.5.32); G4 tar-export triple (/tmp,
  ca-certificates.crt, zoneinfo) present. See ../TESTING.md.
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
