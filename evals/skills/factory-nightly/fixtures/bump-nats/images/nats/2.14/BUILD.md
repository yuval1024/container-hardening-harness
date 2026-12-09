# Build Recipe: nats-server 2.14.2 (hardened)

- Source: https://github.com/nats-io/nats-server @ tag `v2.14.2`
- Source pin: peeled tag commit `1d065926bb99ed14ebe9cf6a21529d28310fc8d3` (git ls-remote "refs/tags/v2.14.2^{}")
  (verified in-Dockerfile: build FAILS if the tag no longer resolves to this commit —
  Chainguard melange "expected-commit" practice)
- Builder image: golang:1.26-alpine (GO_VERSION build-arg)
- Toolchain: Go 1.26, the line the official binary is built with: `go version -m` on
  `/nats-server` copied out of `nats:2.14.2` prints `go1.26.3`. The official binary's
  stamp outranks go.mod of v2.14.2 (`go 1.25.0`, `toolchain go1.25.10`), which is a
  floor. The `golang:1.26-alpine` tag follows the patch releases of the 1.26 line.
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
- Image build: `docker build --build-arg VERSION=2.14.2 -t localhost/safecontainers/nats:2.14.2-hardened image/`
- Upstream tests (Class B): `docker build --target test` runs `go test ./server/...`
  on the same checkout/toolchain — see ../upstream-tests/run.sh
- Known deltas vs official image: official is FROM scratch with a prebuilt release
  binary; ours is built from source onto distroless static (which adds
  ca-certificates, tzdata and /etc/passwd, but no shell). Neither image can run an
  in-image healthcheck. Official conf includes a sample cluster block; ours doesn't
  (single-node default). Ours runs as uid 10001.
- Vanilla baseline: nats:2.14.2 (scratch-based)
- Test evidence: see ../TESTING.md (dated result blocks)
- Third-party file: `image/nats-server.conf` is derived from nats-io/nats-docker
  `2.14.x/scratch/nats-server.conf` (Apache-2.0); the sample cluster block is removed.
  See the root `NOTICE`.
