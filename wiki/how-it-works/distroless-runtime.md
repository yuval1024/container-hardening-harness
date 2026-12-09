# The distroless runtime

The final stage of an image decides what an attacker finds inside a running container
and what a scanner reports. This page describes the runtime of the Go images, which is
finished, and the state of the other images, which is not.

## Status

```bash
for f in images/*/*/image/Dockerfile; do grep '^FROM ' "$f" | tail -1; done \
  | sed 's/@sha256:.*/@sha256:<digest>/' | sort | uniq -c
```

```
     24 FROM debian:bookworm-slim
     20 FROM gcr.io/distroless/static-debian13:nonroot@sha256:<digest>
```

| Images | Runtime base |
|---|---|
| alertmanager, blackbox-exporter, caddy, coredns, etcd, nats, node-exporter, prometheus, telegraf, traefik (20 version directories) | Google Distroless `static-debian13`, pinned by digest |
| curl, haproxy, mariadb, memcached, mosquitto, nginx, postgresql, redis, valkey (20 version directories) | `debian:bookworm-slim` |
| gitea, zookeeper (4 version directories) | `debian:bookworm-slim` |

## What the Go images ship

All ten ship statically linked Go binaries: one server binary, plus the project's
command-line tools for alertmanager (`amtool`), prometheus (`promtool`) and etcd
(`etcdctl`, `etcdutl`). Each Dockerfile checks in the builder stage that musl `ldd` reports the binary as
"Not a valid dynamic program" and that its Go build info records `CGO_ENABLED=0`,
then copies it onto the base.

The base contains CA certificates, time-zone data, `/etc/passwd`, `/tmp` and a few
package records. It contains no shell, no package manager and no other program. The
exported filesystem of `localhost/safecontainers/nats:2.14.3-hardened` has exactly one file under
a `bin` directory, `/usr/local/bin/nats-server`:

```bash
docker create --name sc-inspect localhost/safecontainers/nats:2.14.3-hardened
docker export sc-inspect | tar -tf - | grep -E '^(usr/)?(local/)?s?bin/.+'
docker rm sc-inspect
```

### Pinned by digest

All 20 Dockerfiles use the same digest of `gcr.io/distroless/static-debian13:nonroot`. A
digest never changes, so the base is the same on every build. The cost is that it does
not update by itself. The pinned digest reports as Debian 13.5; on 2026-12-09 the
`nonroot` tag pointed at another digest, a Debian 13.8 image. Moving the digest forward
is a deliberate
change with a rebuild and a full test run. The `distroless-migration` skill describes the
bump, including a signature check with `cosign`, and the nightly factory lists it as a
remediation class ([nightly-factory.md](../guides/nightly-factory.md)).

### uid 10001 without `useradd`

The distroless `nonroot` user is uid 65532. This repository uses uid 10001 for every
image, also for those on `debian:bookworm-slim`. Without a shell there is no
`RUN useradd`, so each distroless version directory ships two one-line files that
replace the base's:

```
image/passwd    nats:x:10001:10001:nats:/data:/sbin/nologin
image/group     nats:x:10001:
```

```dockerfile
COPY passwd /etc/passwd
COPY group /etc/group
USER 10001:10001
```

### No `RUN` in the final stage

There is no shell to run it. Everything that used to be a `RUN` moves to the builder:

- A writable data directory is created in the builder and copied with ownership:
  `COPY --from=builder --chown=10001:10001 /out/data-skel /data`.
- A file capability is set in the builder (`setcap cap_net_bind_service=+ep`); it
  survives `COPY --from`. coredns does this to bind port 53 as non-root. caddy and
  traefik bind port 80 without a capability and rely on Docker's unprivileged-port
  setting. Each choice has a cost for the operator:
  [image-layout.md](image-layout.md#runtime-user-and-low-ports).

`tests/test_catalog_contract.py` fails if a distroless final stage is not digest-pinned
or contains a `RUN`.

### No in-container `HEALTHCHECK`

A Docker `HEALTHCHECK` runs a command inside the container, and the image has no
program to run besides the application. None of the 20 distroless Dockerfiles defines a
`HEALTHCHECK`; the 22 that do are all on `debian:bookworm-slim`
(`grep -l '^HEALTHCHECK' images/*/*/image/Dockerfile`). Use the orchestrator's probe
against the service port or its health endpoint instead, for example an HTTP probe on
`/healthz` of the nats monitoring port. No probe tool is bundled to work around this.

On the Debian-based images the probe uses what the runtime already has. nginx and
haproxy ship no HTTP client; their `HEALTHCHECK` is a bash `/dev/tcp` request.

### How the tests adapt

`docker exec` works only for a binary the image ships, so the tests of a distroless image
do not use `exec_run(["id", "-u"])` or `["sh", "-c", ...]`. They check instead:

| Check | Without a shell |
|---|---|
| Runs as non-root | `Config.User == "10001:10001"` and no `root` in the UID column of `docker top` |
| File ownership or content | read the file through the Docker archive API |
| Readiness | TCP or HTTP probe from the test process |
| Application CLI | `exec` of the shipped binary still works |

When the official image differs (it runs as root, or as 65532), the assertion is
per-variant or skipped on vanilla as a sanctioned exception; see
[testing.md](testing.md).

## The other images

### C and C++ images: still on debian-slim

curl, haproxy, mariadb, memcached, mosquitto, nginx, postgresql, redis and valkey link
dynamically against system libraries. Their final stage is `debian:bookworm-slim` plus
the runtime libraries installed with `apt-get`. They keep a shell and the package
manager, and they carry the base image's findings
([cve-comparison.md](cve-comparison.md)).

The approach for moving them is specified but not implemented:

1. Compute the closure of shared libraries the shipped binaries need (`ldd`, plus
   libraries loaded at run time with `dlopen`).
2. Copy exactly those libraries onto `distroless/base` or `distroless/cc`, each with a
   package record so that scanners still attribute it.
3. Verify by running the functional suite with the dynamic loader's debug output on and
   comparing every library it loaded with the copied set.

The specification is `.claude/skills/distroless-migration/references/closure-tool.md`.
The tool it describes does not exist in this repository (`lib/` holds only the shared
test helpers, `lib/test_helpers.py`). mariadb and postgresql have a second obstacle: their first-run
initialisation is a shell entrypoint.

### gitea and zookeeper: not planned

gitea needs `git` and a shell at run time. zookeeper needs a JRE and starts through
bash scripts. Neither fits a base without a shell. They stay on `debian:bookworm-slim`.

See the [roadmap](../roadmap.md) for what is planned.
