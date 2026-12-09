# Build Recipe: gitea 1.26.4 (hardened)

- Source: https://github.com/go-gitea/gitea.git, tag `v1.26.4`
- Source commit (annotated tag, peeled `git ls-remote 'refs/tags/v1.26.4^{}'`):
  `95ba37d9af58db7d9163f9e92e07b5eb4f792bbc` — asserted in-Dockerfile after
  `git clone --depth 1 --branch v1.26.4`.
- Version lookup: `git ls-remote --tags --refs https://github.com/go-gitea/gitea.git 'v1.26.*' | sed 's#.*refs/tags/v##' | grep -Ex '1\.26\.[0-9]+' | sort -V | tail -1`
  (prints the newest 1.26.x release tag as a version number)
- Builder images:
  - Go: `golang:1.26.4-bookworm` — toolchain truth is the release config at
    the tag: the official Dockerfile builds with `golang:1.26-alpine3.23`,
    and the official binary stamps `go1.26.4-X:jsonv2` (go.mod floor is only
    `go 1.26.3`). Exact-patch pin gives stamp parity; our binary stamps the
    identical `go1.26.4-X:jsonv2` (`GOEXPERIMENT ?= jsonv2` is exported by
    the repo Makefile at this tag — parity by construction via `make`).
  - Node: `node:22.23.1-bookworm` — package.json `engines` requires
    node >= 22.18.0; pnpm@10.33.0 pinned by the `packageManager` field and
    resolved via corepack (`COREPACK_ENABLE_DOWNLOAD_PROMPT=0`). The official
    image uses alpine 3.23's unpinned nodejs + pnpm packages.
  - git: from-source `git-builder` stage on `debian:bookworm` (see below).
- Runtime image: `debian:bookworm-slim` + `ca-certificates` + `libcurl4`.
- Build commands (upstream's own build system, mirroring the official image
  Dockerfile at the tag — the official gitea/gitea image is source-built):
  1. frontend stage: `make frontend` (pnpm install --frozen-lockfile via the
     node_modules target, then vite build -> `public/assets`; asserted via
     `public/assets/.vite/manifest.json`).
  2. builder stage: `go mod download` (makes the test stage offline), copy
     `public/assets` from the frontend stage, then `make backend` with
     `TAGS="bindata timetzdata sqlite sqlite_unlock_notify"` (same TAGS as
     the official Dockerfile; CGO auto-enabled by the sqlite tag —
     mattn/go-sqlite3 v1.14.38; ldflags `-s -w -X main.Version -X main.Tags`
     from the Makefile; main.Version stamped from `git describe` on the tag
     checkout, the same mechanism the official image build uses).
- git 2.52.0 (pinned from-source; delta #4 in ../TESTING.md):
  - Tarball: https://mirrors.edge.kernel.org/pub/software/scm/git/git-2.52.0.tar.xz
  - SHA256: `3cd8fee86f69a949cb610fee8cd9264e6873d07fa58411f6060b3d62729ed7c5`
    (verified in-Dockerfile)
  - Why: bookworm's git 2.39 silently disables gitea's SHA-256 repository
    support (feature-gated at git >= 2.42 in modules/git/git.go) and drags in
    the perl stack; the official 1.26.4 image ships alpine git 2.52.0 — same
    version pinned for capability parity.
  - Flags: `make prefix=/usr/local NO_PERL=1 NO_TCLTK=1 NO_GETTEXT=1
    NO_EXPAT=1 NO_PYTHON=1 INSTALL_SYMLINKS=1 DESTDIR=/git-install install`
    (server-side-minimal; https remote helper kept -> runtime dep libcurl4).
  - The same /usr/local tree is used by the upstream `test` stage and the
    shipped runtime image.
- environment-to-ini: wrapper script for
  `gitea config edit-ini --in-place --apply-env` — the exact shape the
  official 1.26 image ships (the standalone contrib tool was removed in 1.26).
- Entrypoint: `docker-entrypoint.sh` mirrors the official root variant's
  s6 setup semantics (same app.ini template keys with the same env defaults;
  SECRET_KEY implies INSTALL_LOCK; environment-to-ini applied every start)
  minus s6/sshd/su-exec; execs gitea as PID 1. Delta: `DISABLE_SSH` defaults
  true (no sshd shipped). ENTRYPOINT + CMD ["gitea","web"].
- Patches: none (`image/patches/` empty).
- Non-root: uid/gid 10001 (`gitea`), HOME=/data/git,
  GITEA_WORK_DIR=GITEA_CUSTOM=/data/gitea (same docker defaults as the
  official wrapper script), VOLUME /data, EXPOSE 3000.
- Build command:
  `docker build --build-arg VERSION=1.26.4 -t localhost/safecontainers/gitea:1.26.4-hardened image/`
- In-Dockerfile assertions (all firing in the build log): tag-commit pin;
  `gitea --version` == `1.26.4` + tags list; runtime-stage re-assert of the
  shipped binary; `git --version` == 2.52.0; git-remote-https ldd clean.
- Vanilla baseline: `gitea/gitea:1.26.4` (root variant; `image/Dockerfile.vanilla`)
- Known deltas: ../TESTING.md "Known deltas (sanctioned exceptions)"
- Test evidence (2026-07-04): functional 15/15 hardened + 15/15 vanilla;
  upstream quick gate (./modules/setting/... ./modules/git/...) exit 0,
  8 pkgs ok, offline rerun ok; healthcheck healthy; sizes 310MB vs 173MB.
  Details: ../TESTING.md.
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
- Third-party content: `image/environment-to-ini` and the `app.ini` template embedded
  in `image/docker-entrypoint.sh` come from go-gitea/gitea at tag `v1.26.4` (MIT); see
  the root `NOTICE`.
