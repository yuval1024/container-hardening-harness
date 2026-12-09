# Gotcha reference

Known failure modes met while onboarding and migrating the images in `images/`, by topic.
Each entry gives the image(s) it was seen on, a **Symptom** (error text or observable), a
**Cause** and a **Fix**. Tool and package versions are the ones in play when the entry was
recorded.

Who reads this:
- `new-image`: read the topic that matches a step before doing the step.
- `factory-nightly` Step 2: when a scan fails, look the error up in topic 10.
- `factory-nightly` Step 4: when a build or gate fails, match its output against the Symptom
  text. One match: apply that entry's Fix and nothing else. No match: revert.
- `distroless-migration`: topics 6 and 11 (DL-n and ENV-n).
- `upstream-test-discovery`: topic 9 (UP-n), and the PIN-n and ENV-n entries of topics 1 and 11.

Topics: 1 source pinning · 2 Go builds · 3 C builds · 4 JVM builds · 5 users and permissions ·
6 distroless · 7 entrypoints and signals · 8 functional tests · 9 upstream suites · 10 Trivy ·
11 Docker and build environment · How to add an entry

Most ID prefixes name their topic (PIN, GO, C, JVM, DL, EP, FT, UP, TV, ENV). Topic 5 uses RT
(run time): users, permissions and the privileges a process has when it runs.

## 1. Source pinning and tags

- **PIN-1** (nats, caddy, etcd, prometheus, gitea, mariadb, curl) — Symptom: the in-Dockerfile pin check
  fails: `tag vX resolved to <sha>, expected <sha>`.
  - Cause: `git ls-remote <repo> refs/tags/vX` prints the annotated tag object, not the commit.
  - Fix: pin the peeled hash: `git ls-remote <repo> 'refs/tags/vX^{}'`.
- **PIN-2** (coredns, traefik, valkey, blackbox-exporter) — Symptom: `git ls-remote <repo>
  'refs/tags/vX^{}'` prints nothing.
  - Cause: the tag is lightweight; the plain ref hash is the commit. The tag type can differ per tag in one
    repository (blackbox_exporter v0.28.0 lightweight, v0.27.0 annotated).
  - Fix: query both forms for every tag; use the `^{}` line when it exists, else the plain one.
- **PIN-3** (haproxy) — Symptom: a clone of a release tag fails although the release exists.
  - Cause: the GitHub mirror carries only development tags; stable tags live in per-branch repositories,
    `git.haproxy.org/git/haproxy-<MAJOR.MINOR>.git`.
  - Fix: find where the project hosts its release tags before assuming the tag name is wrong.
- **PIN-4** (memcached, mosquitto, etcd, valkey) — Symptom: `make build-vanilla` cannot pull
  `<image>:<version>`.
  - Cause: the official image lags the upstream release (memcached), exists only as variant tags on one
    branch (mosquitto 2.1: `2.1.2-alpine`), or is not a Docker Hub library image (etcd:
    `gcr.io/etcd-development/etcd`; valkey: `valkey/valkey`).
  - Fix: check the registry's tags per branch. For lag, add a `VANILLA_VERSION` Makefile variable set to the
    newest published tag; version tests parse the version from the image tag.
- **PIN-5** (zookeeper) — Symptom: the source tarball URL returns 404 for the older version.
  - Cause: `downloads.apache.org` keeps only current releases; older ones move to `archive.apache.org`.
    Apache publishes SHA512, not SHA256.
  - Fix: a per-version `SOURCE_URL` default in each Dockerfile; pin the SHA512.

## 2. Go builds

- **GO-1** (coredns, alertmanager, prometheus, node-exporter, blackbox-exporter, telegraf, gitea, nats) —
  Symptom: the shipped binary's `go1.x.y` stamp differs from the official binary's.
  - Cause: the `go` line in go.mod is a floor, not the release toolchain.
  - Fix: toolchain precedence: the official binary's own stamp (`--version` where it prints the Go
    version, else `go version -m <binary>` on the binary copied out of the official image) > `.go-version`
    or `toolchain` directive > release config (`.promu.yml`, CI image, telegraf's `installgo_linux.sh`) >
    go.mod. Pin it as a build-arg; assert it in the Dockerfile.
- **GO-2** (caddy, nats, traefik, coredns, etcd, prometheus family, telegraf, gitea) — Symptom: the official
  image's Dockerfile contains no build flags.
  - Cause: it copies prebuilt release binaries.
  - Fix: take flags from the release config at the tag: `.goreleaser.yml` (caddy, nats, traefik),
    `.promu.yml` (prometheus family), the repository Makefile (coredns), the project's build script (etcd),
    packaging targets (telegraf). Running the project's own build entry point beats transcribing flags and
    inherits settings such as `GOEXPERIMENT` (gitea `make backend`).
- **GO-3** (caddy) — Symptom: `caddy version` prints a bare VCS revision instead of `v<tag>`.
  - Cause: `caddy.Version()` ignores the main module's build info.
  - Fix: `-X github.com/caddyserver/caddy/v2.CustomVersion=v<TAG>`; version tests compare only the first
    token.
- **GO-4** (traefik) — Symptom: version output differs from the official image by a `v` prefix or a missing
  codename.
  - Cause: goreleaser's `{{.Version}}` strips the `v`; the codename is set by the release workflow.
  - Fix: stamp the version without `v`, stamp the codename, assert both in the Dockerfile.
- **GO-5** (alertmanager, prometheus, node-exporter, blackbox-exporter) — Symptom: `--version` differs from
  the official binary in branch, tags line or stripping.
  - Cause: promu recipe details: five `-X github.com/prometheus/common/version.*` flags, `Branch=HEAD` on a
    detached tag clone, tags joined with a comma, binaries not stripped.
  - Fix: reproduce `.promu.yml` exactly; no `-s -w`. Diff `go version -m` of the official binary against
    yours (it caught a missing `-extldflags '-static'` on blackbox-exporter).
- **GO-6** (telegraf) — Symptom: the binary is unstripped while the official one is stripped, or the version
  stamps vanish.
  - Cause: release strip flags live in the Makefile's packaging targets; a command-line `make LDFLAGS=...`
    overrides the file's own assignment and drops the `-X` stamps.
  - Fix: pass them through the environment: `export LDFLAGS="-w -s" && make telegraf`.
- **GO-7** (traefik, alertmanager, prometheus, gitea) — Symptom: the build succeeds but the web UI is broken
  (traefik), or `//go:embed` fails because the asset directory is not in git (alertmanager).
  - Cause: UI assets are built by release CI, not committed.
  - Fix: build them in a node stage pinned like upstream (`.nvmrc`, `packageManager`), or use the project's
    published prebuilt asset pinned by SHA256 (prometheus). Set `COREPACK_ENABLE_DOWNLOAD_PROMPT=0` or
    corepack hangs the build.
- **GO-8** (alertmanager) — Symptom: `certificate has unknown CA` while Elm fetches packages.
  - Cause: `node:*-slim` images ship no ca-certificates; npm bundles its own list, Elm does not.
  - Fix: install `ca-certificates` in the UI stage.
- **GO-9** (etcd) — Symptom: `go test ./client/... ./server/...` from the repository root fails.
  - Cause: one go.mod per component and no go.work.
  - Fix: loop over modules, `(cd <module> && go test <pkgs>)`, as upstream's unit pass does.

## 3. C, autotools and cmake builds

- **C-1** (postgresql) — Symptom: `cannot open shared object file` at start.
  - Cause: the runtime's loader cache predates `COPY --from=builder /usr/local /usr/local`.
  - Fix: `RUN ldconfig` after copying shared libraries, in the runtime image and in test runners.
- **C-2** (postgresql) — Symptom: bundled client tools cannot reach the server's default socket.
  - Cause: a source build keeps upstream's compiled-in socket directory (`/tmp`); distro packages patch it.
  - Fix: never point the server at a directory other than the compiled-in default.
- **C-3** (curl) — Symptom: a builder-stage feature assertion passes, yet the shipped image lacks the
  feature.
  - Cause: in the builder the new binary resolved its library to the distro copy from apt.
  - Fix: run binary assertions in the runtime stage after `COPY` and `ldconfig`; assert the library version
    on the version line too.
- **C-4** (curl, postgresql, valkey, mariadb, mosquitto) — Symptom: flags copied from an official Dockerfile
  do not exist, or do not fit this branch.
  - Cause: the official build happens elsewhere (postgres compiles only in its alpine variant; curl in
    `curl/curl-container` scripts on a per-release branch; valkey in `valkey-io/valkey-container`; mariadb's
    official image installs packages) and differs per branch (mosquitto 2.0 and 2.1 have different
    dependencies and plugin sets).
  - Fix: locate the real build first, starting at `docker-library/official-images/library/<image>`; derive
    each branch from its own recipe and feature lists from the official image's own output at the same tag.
- **C-5** (mariadb) — Symptom: one branch's runtime image is far larger than the others.
  - Cause: the installed test-suite directory was renamed (`mysql-test/` to `mariadb-test/` in 11.x), so an
    exclusion naming only the old directory shipped the whole suite.
  - Fix: exclude both names; explain every size anomaly between branches.
- **C-6** (mariadb) — Symptom: a shipped client tool fails on a missing library while the server starts
  fine.
  - Cause: runtime dependencies were derived from the server binary alone.
  - Fix: run `ldd` over every shipped ELF. A configure-only trial in a throwaway container settles the
    builder dependency list faster than full build iterations.
- **C-7** (gitea) — Symptom: a feature is silently missing and the upstream quick suite fails.
  - Cause: the service shells out to git and gates features on git's version; the distro package is older
    than the git in the official image.
  - Fix: build the tool from a SHA256-pinned tarball at the official image's version; ship the same tree to
    the test stage and the runtime.

## 4. JVM builds

- **JVM-1** (zookeeper) — Symptom: none; this is the working recipe.
  - Cause: jar bytecode is defined by the pom; there are no compiler flags to transcribe.
  - Fix: builder `eclipse-temurin:<N>-jdk-jammy` plus maven, `mvn -B -DskipTests install` from the
    SHA512-pinned source tarball; the runtime takes the JRE with `COPY --from=eclipse-temurin:<N>-jre-jammy
    /opt/java/openjdk /opt/java/openjdk`.
- **JVM-2** (zookeeper) — Symptom: the quick suite downloads dependencies on every rerun.
  - Cause: `--no-cache-filter test` reruns every layer of the test stage, prefetch included.
  - Fix: prefetch in the builder stage (`test-compile` plus one small test class); run the gate with `mvn
    -o`.
- **JVM-3** (zookeeper) — Symptom: a version test fails on `3.9.5` versus `3.9.5-<commit>`.
  - Cause: a source-tarball build has no git metadata to stamp.
  - Fix: assert the version prefix.

## 5. Users and permissions

- **RT-1** (coredns, nginx, haproxy, caddy, traefik) — Symptom: a non-root container cannot bind a port
  below 1024 (`listen tcp :80: bind: permission denied`) where `net.ipv4.ip_unprivileged_port_start` is
  1024, for example with `--sysctl net.ipv4.ip_unprivileged_port_start=1024`.
  - Cause: binding relied on Docker's default `net.ipv4.ip_unprivileged_port_start=0`.
  - Fix: one of two, recorded in the image's TESTING.md. (a) coredns, nginx, haproxy: `setcap
    cap_net_bind_service=+ep` on the binary in the builder; `COPY --from` keeps it. The container then does
    not start under `--cap-drop ALL` (`exec <binary>: operation not permitted`) unless `--cap-add
    NET_BIND_SERVICE` is given. (b) caddy, traefik: no file capability; the dependence on the sysctl is a
    documented delta, and `--cap-add NET_BIND_SERVICE` does not help a non-root process without one.
- **RT-2** (zookeeper) — Symptom: the container exits at start with `permission denied` on the entrypoint
  script.
  - Cause: `COPY` preserves the host file mode and the script was 0644.
  - Fix: `COPY --chmod=755` for every shipped script.
- **RT-3** (all) — Symptom: the container user cannot read a mounted config file.
  - Cause: `NamedTemporaryFile` creates files 0600.
  - Fix: `os.chmod(path, 0o644)` before mounting.
- **RT-4** (blackbox-exporter) — Symptom: the ICMP prober fails as non-root even with `--cap-add NET_RAW`.
  - Cause: a non-root process gets no ambient capabilities.
  - Fix: skip the module with a documented delta, or set a file capability on the binary.

## 6. Distroless specifics

- **DL-1** (caddy, coredns, traefik, etcd, prometheus, node-exporter, alertmanager, telegraf) — Symptom:
  `exec_run(["id","-u"])`, `["sh","-c",...]`, `grep` or `stat` fail: no such executable.
  - Cause: the image contains only the application binaries.
  - Fix: assert `Config.User == "10001:10001"` and a non-root UID column from `docker top`; read ownership
    or file content through the archive API (`get_archive`). Exec of a shipped binary works; a bare name
    resolves only if its directory is in the base's `PATH` (read `Config.Env`).
- **DL-2** (blackbox-exporter, prometheus, node-exporter) — Symptom: `docker export | tar -tf - | grep
  '^bin/<binary>$'` finds nothing.
  - Cause: `/bin` is a symlink to `/usr/bin` in the base.
  - Fix: grep for `usr/bin/<binary>`; an ENTRYPOINT of `/bin/<binary>` still resolves.
- **DL-3** (etcd, alertmanager) — Symptom: etcd warns `check file permission ... recommended permission
  -rwx------`; a 0775 skeleton arrives 0755.
  - Cause: `COPY` of a directory creates the destination 0755 and `--chown` resets its mode.
  - Fix: copy the parent directory so the mode-sensitive directory is a copied entry; for group write use
    `COPY --chmod=0775 --chown=...`.
- **DL-4** (prometheus, nats, coredns, blackbox-exporter) — Symptom: a persistence test fails because the
  server cannot write its volume.
  - Cause: a new volume takes its ownership from the image directory.
  - Fix: stateful images ship a builder-made skeleton directory with `COPY --chown=10001:10001`. Stateless
    images need none: Docker creates bind-mount targets.
- **DL-5** (traefik, telegraf) — Symptom: after replacing a shell entrypoint by the binary, `<bin> <bin>
  <subcommand>` is executed.
  - Cause: the old wrapper prepended the binary name; tests and CMD still pass it.
  - Fix: probe `docker run --entrypoint <bin> <official image> <bin> version` first. If the CLI accepts its
    own name (traefik) keep CMD; if it prints `unknown command` (telegraf) drop CMD and branch the argv per
    variant in subcommand tests.

## 7. Entrypoints and signals

- **EP-1** (caddy, coredns, traefik, valkey) — Symptom: a `command=` override behaves differently on
  hardened and vanilla.
  - Cause: the ENTRYPOINT/CMD split differs from the official image's.
  - Fix: mirror the official split (CMD-only, ENTRYPOINT-only, or entrypoint script plus CMD).
- **EP-2** (nats, prometheus) — Symptom: a test that passes extra flags loses a default listener or the
  configured data path.
  - Cause: `command=[...]` replaces the whole default CMD.
  - Fix: restate the default flags before the extras; never repeat the binary name when the ENTRYPOINT is
    the binary.
- **EP-3** (mosquitto) — Symptom: `exec /docker-entrypoint.sh: no such file or directory`.
  - Cause: the official script's shebang is `#!/bin/ash`, absent on Debian; the missing file is the
    interpreter.
  - Fix: change the shebang to `#!/bin/sh` when the body is POSIX.
- **EP-4** (mariadb) — Symptom: `docker run <image> mariadbd --version` initialises a data dir.
  - Cause: the entrypoint's first-run guard does not exclude help and version arguments.
  - Fix: skip initialisation for `-?`, `--help`, `--print-defaults`, `-V`, `--version`.
- **EP-5** (node-exporter) — Symptom: `docker stop` exit code is 2, not 0 or 143.
  - Cause: a Go daemon with no SIGTERM handler, running as PID 1, falls through to `exit(2)`.
  - Fix: probe the official image first and assert what it does.
- **EP-6** (caddy, traefik, alertmanager, mariadb) — Symptom: the vanilla wrapper's HEALTHCHECK never
  becomes healthy.
  - Cause: the probe needs a tool the official base lacks (bash on alpine) or a 200 on `/`.
  - Fix: fit the probe to the official base: busybox `wget`, an `nc` connect, or none on scratch and
    distroless. `mariadb-admin ping` exits 0 without credentials.

## 8. Functional tests

- **FT-1** (nats, mosquitto) — Symptom: a hand-written protocol client desynchronises.
  - Cause: message frames interleave with the acknowledgements the client waits for.
  - Fix: buffer message frames while waiting. A `BrokenPipeError` during an oversize publish is a valid
    "rejected" signal.
- **FT-2** (valkey, mosquitto, alertmanager, prometheus) — Symptom: the non-root assertion reports root on
  vanilla although the server dropped privileges.
  - Cause: `id -u` through exec reports the exec user, not the server process.
  - Fix: read `Uid:` from `/proc/1/status` where a shell exists; prefer per-variant assertions to skips.
- **FT-3** (alertmanager, prometheus) — Symptom: anonymous volumes accumulate on the host.
  - Cause: the image declares `VOLUME`; `cleanup_container` in `lib/test_helpers.py` removes the container
    without its volumes.
  - Fix: remove such containers with `container.remove(force=True, v=True)`.
- **FT-4** (postgresql) — Symptom: the persistence test fails on the newest official image only.
  - Cause: official postgres 18 moved PGDATA to a versioned path below `/var/lib/postgresql`.
  - Fix: mount the parent directory.
- **FT-5** (coredns) — Symptom: an "invalid config" test passes garbage, or a forward test cannot reach its
  upstream.
  - Cause: stray tokens parse as zone names; the `forward` plugin takes IP addresses, not names.
  - Fix: use an unknown directive inside a block; read the peer's IP from the container's network
    attributes.
- **FT-6** (etcd) — Symptom: a failed-transaction assertion raises `KeyError`; a watch test flakes.
  - Cause: proto3 JSON omits false fields; watch-then-put races with registration.
  - Fix: `body.get("succeeded", False)`; start the watch at revision+1, then put.
- **FT-7** (gitea) — Symptom: a bad-credentials clone succeeds; the vanilla server loses write access to its
  database after a CLI exec.
  - Cause: API-created repositories are public; the CLI in the official image runs as root.
  - Fix: test against a private repository; exec the CLI as the server's user.
- **FT-8** (zookeeper) — Symptom: an ephemeral node outlives the client; a substring assertion matches log
  noise.
  - Cause: a one-shot `zkCli.sh` exits without closing its session; client logs interleave.
  - Fix: poll past the session timeout; assert on `splitlines()`.

## 9. Upstream suites (Class A and Class B)

- **UP-1** (haproxy) — Symptom: the test framework fails to build, e.g. at `src/vtc_h2_dectbl.h`.
  - Cause: it was cloned from a moving branch and lacks build dependencies (python3; VTest2 also needs
    libpcre2-dev and zlib1g-dev). VTest2's GitHub repository is a tombstone; the live one is
    `code.vinyl-cache.org/vtest/VTest2`.
  - Fix: pin every cloned test tool to a commit; mirror the project's own CI install scripts.
- **UP-2** (memcached) — Symptom: every test fails at server start.
  - Cause: the harness starts `memcached-debug` with a debug-only `-o relaxed_privileges`.
  - Fix: symlink the shipped binary over `memcached` and `memcached-debug`; delete the option line from
    `t/lib/MemcachedTest.pm`.
- **UP-3** (memcached, mariadb, valkey, mosquitto) — Symptom: the suite hangs on a many-core host although
  tests pass one by one.
  - Cause: unbounded parallelism (`prove -j $(nproc)`).
  - Fix: bounded parallelism, a `timeout` around the suite and a serial retry; use the suite's own driver
    when it already bounds parallelism (mosquitto).
- **UP-4** (postgresql) — Symptom: cascading `relation ... does not exist`, or the server cannot open a test
  data file.
  - Cause: a custom subset lacks its dependency tests; `COPY FROM` paths and helper libraries are read by
    the server process.
  - Fix: start subsets with `test_setup`, then `create_function_c`, `create_type`, `create_misc`,
    `create_aggregate`; mount the regress tree into the server at the same absolute path. Under `set -e`,
    capture the suite's exit code before printing diffs.
- **UP-5** (mosquitto, gitea) — Symptom: `Permission denied` in persistence tests, or the suite refuses to
  run as root.
  - Cause: upstream CI runs as an unprivileged user that owns the checkout.
  - Fix: create a `tester` user that owns the tree and run as it.
- **UP-6** (nats, caddy and every Class B image) — Symptom: a failing `go test` in the test stage does not
  fail the build.
  - Cause: `go test ... | tee log` returns tee's status.
  - Fix: `set -o pipefail &&` on alpine builders (ENV-1 for Debian and Ubuntu builders). Rerun tests with
    `--no-cache-filter test`.
- **UP-7** (coredns, alertmanager, node-exporter, blackbox-exporter) — Symptom: no proof that the quick
  subset is deterministic offline.
  - Cause: test-only modules are downloaded during the test stage.
  - Fix: `RUN go mod download` in the builder; rerun the suite inside the built test-stage image with
    `--network none` and `GOPROXY=off` (ENV-2).
- **UP-8** (alertmanager, node-exporter) — Symptom: full-mode tests skip, or build their own binary instead
  of using the shipped one.
  - Cause: they exec a path relative to the repository root or `$GOPATH/bin`.
  - Fix: in the test stage, link or copy the shipped binary to that path.
- **UP-9** (node-exporter) — Symptom: fixture extraction aborts: `sed unable to handle null bytes`.
  - Cause: busybox sed on an alpine builder.
  - Fix: `apk add bash sed`; mirror the Makefile's extraction steps before `go test`.
- **UP-10** (zookeeper, etcd) — Symptom: `docker build` fails on a two-line context path when `run.sh` gets
  a relative image directory.
  - Cause: `IMAGE_DIR="$(cd A && pwd || cd B && pwd)"` prints two paths.
  - Fix: `case "$IMAGE_DIR" in /*) ;; *) IMAGE_DIR="$(cd "$IMAGE_DIR" && pwd)" ;; esac`.

## 10. Trivy and scanning pitfalls

- **TV-1** (valkey) — Symptom: trivy 0.50.0 crashes with a nil-pointer error on the official image.
  - Cause: the image embeds an SPDX file that trivy's SBOM parser cannot read.
  - Fix: `--skip-files /usr/local/valkey.spdx.json`, or a newer trivy.
- **TV-2** (telegraf) — Symptom: the official image shows no Go dependency findings although it ships the
  same binary.
  - Cause: trivy skips language analysis for files owned by an OS package.
  - Fix: extract the binary into a directory and scan it with `trivy rootfs <dir>` (`trivy fs <file>`
    reports nothing); state this in the comparison.
- **TV-3** (blackbox-exporter, prometheus family, nats) — Symptom: a busybox or scratch official image scans
  at zero OS findings.
  - Cause: there is no package database to scan.
  - Fix: report it as a scanner limit, not as a clean result.
- **TV-4** (alertmanager, prometheus, etcd) — Symptom: totals do not add up.
  - Cause: every shipped binary is scanned; shared dependencies count once per binary.
  - Fix: report per-binary counts and their sum.
- **TV-5** (caddy, coredns and every Go or JVM image) — Symptom: findings in third-party dependencies are
  identical on hardened and vanilla.
  - Cause: the tag selects the dependency versions (go.mod for Go, with go.sum holding their checksums;
    the pom for JVM), and both images build from the same tag.
  - Fix: none without a new upstream release. This does not apply to Go standard-library findings
    (`stdlib` in Trivy): they follow the Go toolchain the binary was built with, so they differ when the
    hardened build pins a different toolchain than the official release (gotcha GO-1). To prove a change
    left the dependencies untouched, diff the lists of vulnerability IDs, not the counts.
- **TV-6** (nats, mariadb, curl, mosquitto, memcached) — Symptom: hardened shows more OS findings than an
  official image on a fresher or empty base.
  - Cause: the result is decided by the freshness of each side's base image and of the distro packages
    installed as runtime dependencies.
  - Fix: record it in TESTING.md as a base delta; static Go images move to a distroless base.

## 11. Docker and build environment

- **ENV-1** (zookeeper, gitea) — Symptom: `set: Illegal option -o pipefail` (exit 2) in a `RUN`.
  - Cause: `/bin/sh` is dash on Debian and Ubuntu builder images.
  - Fix: `SHELL ["/bin/bash", "-o", "pipefail", "-c"]` in that stage.
- **ENV-2** (coredns, alertmanager) — Symptom: `docker build --network=none` reruns every stage and fails at
  package installation.
  - Cause: the network mode is part of the layer cache key.
  - Fix: prove offline behaviour with `docker run --network none` on the built test image.
- **ENV-3** (gitea) — Symptom: a failed gate is reported as passed.
  - Cause: its output was piped (`make upstream-test-quick 2>&1 | tail`); the pipeline returned the last
    command's status.
  - Fix: never pipe a gate; redirect to a file and read the file.
- **ENV-4** (traefik) — Symptom: `no space left on device` while adding a file watcher on a busy host.
  - Cause: `fs.inotify.max_user_watches` is a per-UID limit shared by all root containers.
  - Fix: a host limit, not an image defect; confirm by running the test alone.

## How to add an entry

Add an entry only for a failure you reproduced, under its topic, with the next free number of
that topic's prefix:

```
- **<PREFIX>-<n>** (<image>[, <image>...]) — Symptom: <exact error text or observable>.
  - Cause: <root cause, one sentence>.
  - Fix: <the change that resolved it; a command or Dockerfile line where possible>.
```

Rules: one failure per entry. No run narrative, dates or pass counts. Quote error text exactly
so that it can be matched. When a failure reappears on another image, add the image to the
existing entry instead of writing a new one.
