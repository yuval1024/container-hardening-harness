# The build receipt (BUILD.md)

Every version directory has a `BUILD.md`. It is the receipt for one hardened image: where
the source came from, how it is pinned, which images and toolchain build it, which flags
are used and where those flags come from. A reader should be able to check each line
against the Dockerfile next to it and against the upstream project. Two examples:
`images/nats/2.14/BUILD.md` and `images/memcached/1.6.43/BUILD.md`.

## What a receipt contains

| Line | Content |
|---|---|
| Source | Repository and tag, or tarball URL |
| Source pin | Commit hash of the tag, or SHA-256 (SHA-512 for Apache tarballs) of the tarball |
| Version lookup | The command that prints the newest release of this branch; the nightly factory runs it for sources it cannot look up generically |
| Builder image, Runtime image | The `FROM` references of the build and final stages |
| Toolchain | Compiler or Go release used, and where that choice comes from |
| Flags and their origin | Configure or build flags, with the upstream file they were taken from |
| Patches | Files in `image/patches/`, or "none" |
| User | Runtime user and uid |
| Known deltas | Differences from the official image that a user can observe |
| Vanilla baseline | The official image reference used for comparison |
| Test evidence | Pointer to the image's `TESTING.md` |

The receipts are prose, not a schema: line names vary between images, and the pin is
sometimes stated on the `Source` line or under another name. `Source`,
`Version lookup`, `Runtime image` and `Patches` are in all 44 files
(`grep -l '^- Version lookup:' images/*/*/BUILD.md | wc -l`).

## Source pinning

A hardened Dockerfile never builds an unverified download: all 44 verify their source
during the build, and `tests/test_catalog_contract.py` fails for a Dockerfile that does
not. There are two mechanisms.

**Git tag plus commit hash.** The Dockerfile clones the tag and fails unless `HEAD` is the
expected commit. From `images/nats/2.14/image/Dockerfile`:

```dockerfile
ARG COMMIT=9b17a586be69c9ff36e4c84a421ca47da410b561
RUN git clone --depth 1 --branch "v${VERSION}" https://github.com/nats-io/nats-server.git . \
    && test "$(git rev-parse HEAD)" = "${COMMIT}" \
        || (echo "FATAL: tag v${VERSION} resolved to $(git rev-parse HEAD), expected ${COMMIT}" && exit 1)
```

If upstream moves the tag, the build stops. `images/nats/upstream-tests/run.sh` also
checks that the shipped image reports the pinned version.

**Tarball plus checksum.** The Dockerfile downloads the release tarball and checks it.
From `images/memcached/1.6.43/image/Dockerfile`:

```dockerfile
RUN curl -fsSL -o memcached.tar.gz "https://memcached.org/files/memcached-${VERSION}.tar.gz" \
    && echo "${SHA256}  memcached.tar.gz" | sha256sum -c -
```

`catalog.yaml` records the mechanism per version directory: 26 use a commit, 16 a
SHA-256 and 2 a SHA-512 (`grep -c 'source_pin: commit' catalog.yaml`, and the same for
`sha256` and `sha512`). Four of the commit-pinned Dockerfiles also verify the checksum
of a second download: the `git` source tarball that gitea needs at run time, and the
web UI archive of the official prometheus release, which is embedded as published
instead of being rebuilt.

### Annotated and lightweight tags

The hash to pin is the commit, not the tag object. For an annotated tag these differ:

```bash
git ls-remote https://github.com/nats-io/nats-server 'refs/tags/v2.14.3' 'refs/tags/v2.14.3^{}'
```

```
54a1a0713438ef03e7401c1537f6495b11af0d18	refs/tags/v2.14.3
9b17a586be69c9ff36e4c84a421ca47da410b561	refs/tags/v2.14.3^{}
```

The second line (`^{}`, the "peeled" tag) is the commit that `git rev-parse HEAD` prints
after a clone. Pinning the first line makes the build fail.

A lightweight tag has no `^{}` line. Its hash already is the commit:

```bash
git ls-remote https://github.com/coredns/coredns 'refs/tags/v1.14.4' 'refs/tags/v1.14.4^{}'
```

```
232d7cac38fbb8baeb900150d683e61da288ae75	refs/tags/v1.14.4
```

Query both forms for every tag. The tag type can differ between two tags of the same
repository.

## Base image pinning

The final stage of 20 Dockerfiles is a Google Distroless image pinned by digest. The
final stage of the other 24 is `debian:bookworm-slim`, a tag. Builder stages use tags
(`golang:<Go line>-alpine`, `debian:bookworm`).

```bash
for f in images/*/*/image/Dockerfile; do grep '^FROM ' "$f" | tail -1; done \
  | sed 's/@sha256:.*/@sha256:<digest>/' | sort | uniq -c
grep -h '^FROM ' images/*/*/image/Dockerfile | grep -c '@sha256:'     # 20 of 131 FROM lines
```

## Toolchain

For Go, the `go` line in `go.mod` is a minimum, not the toolchain of the release. The
receipt names the release toolchain and its evidence, in this order of authority: the
version stamp of the official binary, a `.go-version` file or `toolchain` directive, the
release configuration, then `go.mod`. `images/blackbox-exporter/0.28/BUILD.md` shows the
reasoning for one image.

`images/nats/2.14/BUILD.md` is a second example, and it records a correction: the Go
line of that directory first came from `go.mod`, one line behind the stamp of the
official binary, and was changed to the stamped line. The receipt states the date of
the change and which recorded results predate it. The Go line of every hardened build
is the `GO_VERSION` argument of its Dockerfile. Whether it equals the line of the
official binary decides which standard library the scanner sees on each side
([cve-comparison.md](cve-comparison.md#two-kinds-of-findings)).

## Flags come from upstream

The hardened build uses the upstream project's own build system and the flags of its
official release. Nobody invents compiler flags here. The receipt names the file the
flags were copied from, for example:

- `images/memcached/1.6.43/BUILD.md`: configure flags from the docker-library Dockerfile.
- `images/caddy/2.11/BUILD.md`: flags from `.goreleaser.yml` at the tag.
- `images/prometheus/3.13/BUILD.md`: the `promu` build described by `.promu.yml`.

When the official image copies a prebuilt binary, its Dockerfile has no flags; the
release configuration at the tag is the source instead.

## What "reproducible" means here, and what it does not

What is fixed: the source (commit or checksum, verified during the build), the build
steps, the flags, and for 20 version directories the runtime base (digest).

What is not fixed. Two builds of the same directory on different days can differ:

- **Debian runtime stages are not digest-pinned and install packages at build time.**
  22 of the 24 `debian:bookworm-slim` final stages run `apt-get install`; package
  versions are whatever the Debian archive serves that day. The other two (zookeeper)
  install nothing with apt but copy a JRE from an `eclipse-temurin` tag.
- **Builder images are tags**, and their `apt-get install` / `apk add` lines carry no
  package versions. Build tools can change between builds. Ten Go Dockerfiles narrow
  this by setting `GOTOOLCHAIN` to an exact Go release
  (`grep -l GOTOOLCHAIN images/*/*/image/Dockerfile | wc -l`).
- **No Dockerfile sets `SOURCE_DATE_EPOCH`.** Binaries and layers are not expected to be
  bit-for-bit identical between builds.
- **Vanilla images are referenced by tag**, so the baseline is whatever the registry
  serves for that tag.
- **Test runner images are built from tags too.** The sources a runner fetches are
  pinned ([testing.md](testing.md#gate-2-the-upstream-projects-own-suite)); its base
  image and the test tools installed with `apt-get` are not.

```bash
# Final stages that run apt-get install: 22
for f in images/*/*/image/Dockerfile; do
  awk '/^FROM /{s=""} {s=s $0 "\n"} END{printf "%s", s}' "$f" | grep -q 'apt-get install' && echo "$f"
done | wc -l
# Dockerfiles that set SOURCE_DATE_EPOCH: 0
grep -l SOURCE_DATE_EPOCH images/*/*/image/Dockerfile | wc -l
```

Digest-pinning the Debian bases is on the [roadmap](../roadmap.md).
