# Build Recipe: nats-server 2.12.12 (hardened)

- Source: https://github.com/nats-io/nats-server @ tag `v2.12.12`
- Source pin: tag commit `e8de2a67c7a094abca6013931ecf6cbff4b3fb02`
  (verified in-Dockerfile: build fails if the tag no longer resolves to this commit —
  Chainguard melange "expected-commit" practice)
- Version lookup: `git ls-remote --tags --refs https://github.com/nats-io/nats-server.git 'v2.12.*' | sed 's#.*refs/tags/v##' | grep -Ex '2\.12\.[0-9]+' | sort -V | tail -1`
  (prints the newest 2.12.x release tag as a version number)
- Builder image: golang:1.25-alpine (GO_VERSION build-arg)
- Toolchain: Go 1.25, the line the official binary is built with: `go version -m` on
  `/nats-server` copied out of `nats:2.12.12` prints `go1.25.11`, which is also the
  `toolchain` line of go.mod at v2.12.12 (`go 1.25.0`, `toolchain go1.25.11`). The
  `golang:1.25-alpine` tag follows the patch releases of the 1.25 line.
- Toolchain checked on 2026-12-09: the official binary and the hardened build are both on
  the Go 1.25 line (official go1.25.11; the hardened image built on 2026-12-08 carries
  go1.25.14). No change.
- Runtime image: `gcr.io/distroless/static-debian13:nonroot`, digest-pinned
  `@sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c`
  (no shell, no package manager). The final stage has no `RUN`: `passwd`/`group`
  from `image/` provide uid/gid 10001, and the `/data` directory is copied from the
  builder with `--chown=10001:10001`.
- Build command (in-Dockerfile):
  `CGO_ENABLED=0 go build -trimpath -ldflags "-s -w -X github.com/nats-io/nats-server/v2/server.gitCommit=<short>" -o nats-server .`
  (static binary asserted; flags mirror official release builds. Module downloads are
  integrity-pinned by the tag's go.sum.)
- Patches: none
- Config: /etc/nats/nats-server.conf (port 4222, http 8222 — mirrors official image's
  default conf minus the sample cluster block)
- User: nats (uid/gid 10001, `USER 10001:10001`); /data owned by nats for JetStream (-js)
- Runtime settings: `EXPOSE 4222 6222 8222`, no `HEALTHCHECK` (the base has no shell
  to run a probe), `ENTRYPOINT ["/usr/local/bin/nats-server"]`,
  `CMD ["--config", "/etc/nats/nats-server.conf"]`
- Image build: `docker build --build-arg VERSION=2.12.12 -t localhost/safecontainers/nats:2.12.12-hardened image/`
- Upstream tests (Class B): `docker build --target test` runs `go test ./server/...`
  on the same checkout/toolchain — see ../upstream-tests/run.sh
- Known deltas vs official image: official is FROM scratch with a prebuilt release
  binary; ours is built from source onto distroless static (which adds
  ca-certificates, tzdata and /etc/passwd, but no shell). Neither image can run an
  in-image healthcheck. Official conf includes a sample cluster block; ours doesn't
  (single-node default). Ours runs as uid 10001.
- Vanilla baseline: nats:2.12.12 (scratch-based)
- Test evidence: see ../TESTING.md (dated result blocks)
- Third-party file: `image/nats-server.conf` is derived from nats-io/nats-docker
  `2.12.x/scratch/nats-server.conf` (Apache-2.0); the sample cluster block is removed.
  See the root `NOTICE`.
