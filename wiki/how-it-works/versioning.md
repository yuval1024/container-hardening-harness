# Versions and branches

An image directory holds one subdirectory per supported upstream branch. This page
explains which branches get a directory, how the directories are named, and what
happens when upstream releases a patch, opens a new branch, or stops maintaining one.

## One directory per branch

```bash
python3 tools/catalog.py --markdown
```

prints the current list: two versions for 19 images, three for mariadb and postgresql,
44 version directories in total.

A version directory is self-contained: its own `Dockerfile`, `Dockerfile.vanilla`,
`Makefile`, `BUILD.md` and configuration files. Two branches of one project often need
different dependencies, flags or build scripts, so they do not share a Dockerfile with
only the `VERSION` argument changed. A change to one branch cannot break another.

The functional suite and the upstream-suite runner are shared by all branches of an
image. They take the image tag or the version as an argument.

## Which branches

The usual pair is the newest stable branch and the previous branch that upstream still
maintains. Where upstream names long-term-support branches, those are used. The first
line of each Makefile states the reason:

```bash
head -1 images/*/*/Makefile | grep '^#'
```

Examples from that output: `Prometheus 3.5 (LTS line)`, `MariaDB 10.11 (LTS branch)`,
`NATS Server 2.12 (previous maintained line)`.

Two directories are deliberately not a maintained branch:

- `images/memcached/1.6.31/` is an older release of the same 1.6 line as
  `images/memcached/1.6.43/`. Its Makefile calls it a backport exercise; no patches
  are applied to it (its `image/patches/` is empty), so it shows what a plain rebuild of an old release gives.
- `images/caddy/2.10/` holds the final release of a line that, according to its
  Makefile, upstream no longer patches.

## Directory names

| Rule | Example |
|---|---|
| `<major>.<minor>` when upstream patches within a minor line | `images/nginx/1.28/`, `images/nats/2.14/` |
| `<major>` when the major number is the branch | `images/postgresql/18/` |
| Full version when two supported versions share a branch | `images/memcached/1.6.31/`, `images/zookeeper/3.9.5/` |

The directory name is the branch. The exact version is `VERSION ?=` in the Makefile, and
it is what appears in the image tag: `images/nats/2.14/` builds
`localhost/safecontainers/nats:2.14.3-hardened`.

There is no `latest` tag and no tag that moves between versions.

## A patch release: bump inside the directory

When upstream releases 2.14.4, `images/nats/2.14/` is edited in place:

1. `VERSION ?=` in the Makefile.
2. `ARG VERSION=` and the pin (`ARG COMMIT=`, `ARG SHA256=` or a SHA-512) in the
   Dockerfile. The pin is resolved again for the new tag; see
   [build-receipt.md](build-receipt.md#annotated-and-lightweight-tags).
3. The source and pin lines of `BUILD.md`, and the new version's pin in
   `upstream-tests/run.sh` when that runner has a per-version pin table (seven Class A
   runners do: `grep -lE '^ +[0-9.]+\) +[A-Z0-9_]+=' images/*/upstream-tests/run.sh`).
4. All gates are run again: build, functional suite on hardened and vanilla, quick
   upstream suite, scan.
5. `make catalog` regenerates `catalog.yaml`.

The official image for the new version may not exist yet on the day of the release. The
memcached Makefiles have a `VANILLA_VERSION` variable for this: the vanilla image stays
at the newest published official tag until the new one appears.

A directory named by a full version (`images/memcached/1.6.43/`) is a fixed pin. A newer
patch release is reported for a person to decide; it is not bumped in place.

The `factory-nightly` skill automates this procedure
([nightly-factory.md](../guides/nightly-factory.md)).

## A new upstream branch: a new directory

A new minor or major branch is never a bump of an existing directory. It gets a new
directory, created like a new image: the Dockerfile is derived from that branch's own
upstream build recipe, not copied blindly from the neighbour. The nightly factory does
not do this by itself; it records `new-branch-available` for a person to decide.

Removing a directory is a manual decision as well. Nothing removes one automatically.

## End-of-life branches

What the repository does:

- It does not record upstream support dates. `catalog.yaml` has no end-of-life field,
  and no test checks whether a branch is still maintained upstream.
- It carries no backported security patches. Every `image/patches/` directory is empty:
  `find images -path '*/patches/*' -type f ! -name .gitkeep | wc -l` prints 0.
- A branch that upstream stopped patching can still be rebuilt. The rebuild refreshes
  the base image and its packages; the application stays at the last upstream release
  with whatever defects that release has.

So an unmaintained branch here gets OS-level updates through rebuilds and nothing else.
Support for end-of-life branches with backported fixes is not offered; see the
[roadmap](../roadmap.md).
