# Build Recipe: gitea 1.25.5 (hardened)

- Source: https://github.com/go-gitea/gitea.git, tag `v1.25.5`
- Source commit (annotated tag, peeled `git ls-remote 'refs/tags/v1.25.5^{}'`):
  `f913d90ab664c1deccdfbe8c563abb13e897d62b` — asserted in-Dockerfile after
  `git clone --depth 1 --branch v1.25.5`.
- Version lookup: `git ls-remote --tags --refs https://github.com/go-gitea/gitea.git 'v1.25.*' | sed 's#.*refs/tags/v##' | grep -Ex '1\.25\.[0-9]+' | sort -V | tail -1`
  (prints the newest 1.25.x release tag as a version number)
- Builder images:
  - Go: `golang:1.25.8-bookworm` — toolchain truth is the release config at
    the tag: the official Dockerfile builds with `golang:1.25-alpine3.22`,
    go.mod pins `toolchain go1.25.8`, and the official binary stamps
    `go1.25.8`. Exact-patch pin gives stamp parity; our binary stamps the
    identical go1.25.8. `gitea --version` differs from the official binary
    only in the GNU Make version it reports (4.3 vs 4.4.1).
  - Node: `node:22.23.1-bookworm` — package.json `engines` requires
    node >= 22.6.0; pnpm@10.0.0 pinned by the `packageManager` field and
    resolved via corepack. (The official 1.25 image uses alpine nodejs +
    `npm install -g pnpm@10`.)
  - git: from-source `git-builder` stage on `debian:bookworm` (see below).
- Runtime image: `debian:bookworm-slim` + `ca-certificates` + `libcurl4`.
- Build commands (upstream's own build system; the official 1.25 Dockerfile
  runs `make clean-all build` — i.e. `make frontend` + `make backend` — in a
  single golang-alpine stage; the same two targets are split into two stages
  here):
  1. frontend stage: `make frontend` (pnpm install --frozen-lockfile, then
     webpack -> `public/assets`; asserted via `public/assets/js/index.js` +
     `public/assets/css/index.css`).
  2. builder stage: `go mod download`, copy `public/assets`, then
     `make backend` with `TAGS="bindata timetzdata sqlite
     sqlite_unlock_notify"` (same TAGS as the official Dockerfile; CGO
     auto-enabled by the sqlite tag; main.Version stamped from
     `git describe`), then
     `go build contrib/environment-to-ini/environment-to-ini.go` — exactly as
     the official 1.25 Dockerfile does.
- git 2.49.1 (pinned from-source; delta #4 in ../TESTING.md):
  - Tarball: https://mirrors.edge.kernel.org/pub/software/scm/git/git-2.49.1.tar.xz
  - SHA256: `310831de967f1c8c5e8ff55f92807dea89f83dc3d3d2a5d16c209bd01a31def1`
    (verified in-Dockerfile)
  - Why: bookworm's git 2.39 silently disables gitea's SHA-256 repository
    support (feature-gated at git >= 2.42) and drags in the perl stack; the
    official 1.25.5 image ships alpine git 2.49.1 — same version pinned.
  - Flags: `make prefix=/usr/local NO_PERL=1 NO_TCLTK=1 NO_GETTEXT=1
    NO_EXPAT=1 NO_PYTHON=1 INSTALL_SYMLINKS=1 DESTDIR=/git-install install`.
  - The same /usr/local tree is used by the upstream `test` stage and the
    shipped runtime image.
- environment-to-ini: compiled contrib binary at /usr/local/bin (official
  1.25 layout). It is a separate executable, built from the same checkout and
  the same go.mod; the scanner reports its dependency findings separately from
  the gitea binary's.
- Entrypoint: `docker-entrypoint.sh` follows the official root variant's s6
  setup script without s6, sshd and su-exec, and execs gitea as PID 1.
  ENTRYPOINT + CMD ["gitea","web"].
  - The app.ini template sets REVERSE_PROXY_LIMIT=1 and
    REVERSE_PROXY_TRUSTED_PROXIES=* under [security], as the official 1.25
    template does.
  - Delta: `DISABLE_SSH` defaults to true because no sshd is shipped
    (../TESTING.md "Known deltas" #2).
- Patches: none (`image/patches/` empty).
- Non-root: uid/gid 10001 (`gitea`), HOME=/data/git,
  GITEA_WORK_DIR=GITEA_CUSTOM=/data/gitea, VOLUME /data, EXPOSE 3000.
- Build command:
  `docker build --build-arg VERSION=1.25.5 -t localhost/safecontainers/gitea:1.25.5-hardened image/`
- In-Dockerfile assertions (all firing in the build log): tag-commit pin;
  `gitea --version` == `1.25.5` + tags list; environment-to-ini --help smoke;
  runtime-stage re-assert of the shipped binary; `git --version` == 2.49.1;
  git-remote-https ldd clean.
- Vanilla baseline: `gitea/gitea:1.25.5` (root variant; `image/Dockerfile.vanilla`)
- Known deltas: ../TESTING.md "Known deltas (sanctioned exceptions)"
- Test evidence (2026-07-04): functional 15/15 hardened + 15/15 vanilla;
  upstream quick gate exit 0, 7 pkgs ok, offline rerun ok; healthcheck
  healthy; sizes 320MB vs 181MB. Details: ../TESTING.md.
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
- Third-party content: `image/docker-entrypoint.sh` embeds the `app.ini` template of
  go-gitea/gitea at tag `v1.25.5` (MIT); see the root `NOTICE`.
