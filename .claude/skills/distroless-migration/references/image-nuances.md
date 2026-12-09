# Per-image migration notes

Two tables. The first describes what the migrated images look like today and is read from
their Dockerfiles. The second holds planning notes for images that are **not** migrated;
nothing in it has been built or tested.

## Migrated with Procedure G (static-debian13)

Read from the final stage of `images/<image>/<newest branch>/image/Dockerfile` and
`image/passwd`. No final stage has a `RUN` or a `HEALTHCHECK`.

| Image | Home in `passwd` | Writable skeleton copied with `--chown=10001:10001` | ENTRYPOINT / CMD | Notes |
|---|---|---|---|---|
| nats | `/data` | `/data` | ENTRYPOINT binary, CMD `--config ...` | simplest example |
| caddy | `/config` | `/config`, `/data` | CMD only (`caddy run ...`), as the official image | `caddy` is found through the base's `PATH` |
| coredns | `/` | none (stateless) | ENTRYPOINT `/coredns`, no CMD | binary carries a file capability set in the builder (gotcha RT-1) |
| traefik | `/etc/traefik` | `/etc/traefik` | ENTRYPOINT binary, CMD `["traefik"]` | no wrapper script (the official image has one); the CLI accepts its own name as the first argument, so CMD keeps it (gotcha DL-5) |
| alertmanager | `/alertmanager` | `/alertmanager` | ENTRYPOINT `/bin/alertmanager`, CMD flags | ships `amtool` too; declares `VOLUME` (gotcha FT-3) |
| prometheus | `/prometheus` | `/prometheus` | ENTRYPOINT `/bin/prometheus`, CMD flags | ships `promtool`; declares `VOLUME`; the skeleton is required for persistence (gotcha DL-4) |
| blackbox-exporter | `/` | none (stateless) | ENTRYPOINT `/bin/blackbox_exporter`, CMD `--config.file=...` | config file is copied, its directory needs no `mkdir` |
| node-exporter | `/` | `/var/lib/node_exporter` | ENTRYPOINT `/bin/node_exporter`, no CMD | exits with status 2 on SIGTERM, like the official image (gotcha EP-5) |
| etcd | `/var/lib/etcd` | `/var/etcd`, and `/var/lib` copied as a parent so that `etcd/` keeps mode 0700 (gotcha DL-3) | CMD only (`/usr/local/bin/etcd`) | ships `etcdctl` and `etcdutl`; tests exec them directly |
| telegraf | `/etc/telegraf` | `/etc/telegraf` | ENTRYPOINT `/usr/bin/telegraf`, no CMD | no wrapper script (the official image has one); the CLI rejects its own name as an argument, so there is no CMD (gotcha DL-5) |

Gotcha identifiers refer to `.claude/skills/new-image/LEARNINGS.md`.

## Not migrated (planning notes, unverified)

"C" means the image needs Procedure C, which is not implemented (see `closure-tool.md` in
this directory). The extras and risks below were written before any attempt and
must be re-derived when the work is done. "base" and "cc" are the `*-debian13` variants; the
images build on `debian:bookworm`, so their builders move to trixie with the migration (see
"Same Debian release on both sides" in `closure-tool.md`).

| Image | Blocker | Variant it would need | Libraries loaded at run time (not found by `ldd`) | Healthcheck after migration | Main risk |
|---|---|---|---|---|---|
| memcached | C | base | SASL plugin directory `/usr/lib/x86_64-linux-gnu/sasl2/*.so` | remove (no probe binary shipped) | add a SASL authentication test first, or the plugin directory is shipped unverified; intended first Procedure C image |
| curl | C | base | Kerberos mechanism plugins when built `--with-gssapi` | none (not a daemon) | tests keep the container alive with `sleep`, which a distroless base does not have: convert them to one-shot `docker run --rm` calls |
| mosquitto | C; shell entrypoint | base | the dynamic-security plugin (application file; pass it to the tool as a seed) | remove | replacing the official shell entrypoint changes environment handling |
| valkey | C; shell entrypoint | base | none expected | keep: `valkey-cli ping`, exec-form; a liveness probe only, because the CLI exits 0 on an error reply (`LOADING`, `NOAUTH`) | dropping `docker-entrypoint.sh` |
| redis | C | base | none expected | keep: `redis-cli ping`, exec-form; a liveness probe only, as for valkey | — |
| nginx | C | base | none if every module is built in (no `load_module`, no `=dynamic` in `nginx -V`) | remove (`nginx -t` checks configuration, not liveness) | cache, pid and log paths need skeletons or symlinks made in the builder |
| haproxy | C | base | none expected | remove | `/var/lib/haproxy` and `/var/run/haproxy` skeletons |
| mariadb | C; bash entrypoint | cc (C++) | server plugin directory (application files; seeds) | keep: `mariadb-admin ping`, exec-form | blocked on the shell-entrypoint decision below |
| postgresql | C; bash entrypoint | base | character-set conversion modules (gconv) for client-encoding conversion | keep: `pg_isready`, exec-form | blocked on the shell-entrypoint decision below; `initdb` needs the user from `passwd` |
| gitea | do not migrate | — | — | — | needs git and a shell at run time |
| zookeeper | do not migrate | — | — | — | JVM runtime and bash scripts; a Java distroless base would be a separate evaluation |

## Open decision: database entrypoints that need a shell

The first-run initialisation of postgresql and mariadb (`initdb`, `mariadb-install-db`,
configuration appends) is a bash entrypoint. A distroless base has no shell. The options,
to be decided once for both images by a person (raise ATTENTION `shell-entrypoint-decision`;
do not choose silently):

1. **A static busybox as the only shell.** Copy `/bin/busybox` from Debian's `busybox-static`
   package with its `status.d` entry, and rewrite the entrypoints in POSIX sh using busybox
   applets only. Cost: one more attributed package, and a shell in the image.
2. **An init helper binary.** Reimplement the first-run logic as a small static program.
   Cleanest result, most work and test surface.
3. **Leave both on `debian:bookworm-slim`.** Accept the base's OS findings for two images.

Until this is decided, postgresql and mariadb are not migrated.
