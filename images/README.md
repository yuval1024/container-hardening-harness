# images: the catalog

Each image lives in `images/<name>/`: one directory per supported upstream branch, a
functional test suite shared by all of its versions, and a runner for the upstream
project's own test suite. There are 21 images and 44 version directories
(`ls -d images/*/*/image | wc -l`).

This file is an orientation. The contract is explained in
[wiki/how-it-works/image-layout.md](../wiki/how-it-works/image-layout.md).

## Layout contract (per image)

```
images/<name>/
  <branch>/            one per supported upstream branch (nginx 1.26, postgresql 18);
                       the full patch version when two supported versions share a
                       branch (memcached 1.6.43, zookeeper 3.9.5)
    Makefile           build / build-vanilla / test / test-vanilla / upstream-test /
                       upstream-test-quick / scan / scan-vanilla / compare / clean / help
    BUILD.md           the build receipt: pinned source, bases, toolchain, flags
    image/             Dockerfile (hardened, built from source), Dockerfile.vanilla
                       (wrapper around the official image), configs, patches/
  tests/               pytest functional suite, run against the hardened and the
                       vanilla image through --image
  upstream-tests/      run.sh: runner for the upstream project's own test suite
  benchmarks/          optional
  TESTING.md           how to run everything, dated results, accepted differences
                       from the official image
```

Tags are `localhost/safecontainers/<name>:<version>-hardened` and `...-vanilla`.

## The list of images

`catalog.yaml` at the repository root is the list: every image with its versions, tags,
upstream image, runtime base, pin type and user. It is generated from these directories.
The table below is not written by hand: it is the output of the first command. After
adding or changing an image, run both commands and replace the table.

```bash
python3 tools/catalog.py --markdown     # print the catalog as a table
make catalog                            # regenerate catalog.yaml
```

| Image | Versions | Upstream image | Runtime base | Source pin |
|---|---|---|---|---|
| alertmanager | 0.33.0, 0.32.2 | `prom/alertmanager` | distroless-static | commit |
| blackbox-exporter | 0.28.0, 0.27.0 | `prom/blackbox-exporter` | distroless-static | commit |
| caddy | 2.11.4, 2.10.2 | `caddy` | distroless-static | commit |
| coredns | 1.14.4, 1.13.2 | `coredns/coredns` | distroless-static | commit |
| curl | 8.21.0, 8.20.0 | `curlimages/curl` | debian-slim | sha256 |
| etcd | 3.6.13, 3.5.32 | `gcr.io/etcd-development/etcd` | distroless-static | commit |
| gitea | 1.26.4, 1.25.5 | `gitea/gitea` | debian-slim | commit |
| haproxy | 3.2.5, 3.0.7 | `haproxy` | debian-slim | sha256 |
| mariadb | 11.8.8, 11.4.12, 10.11.18 | `mariadb` | debian-slim | sha256 |
| memcached | 1.6.43, 1.6.31 | `memcached` | debian-slim | sha256 |
| mosquitto | 2.1.2, 2.0.22 | `eclipse-mosquitto` | debian-slim | sha256 |
| nats | 2.14.3, 2.12.12 | `nats` | distroless-static | commit |
| nginx | 1.28.3, 1.26.3 | `nginx` | debian-slim | sha256 |
| node-exporter | 1.11.1, 1.10.2 | `prom/node-exporter` | distroless-static | commit |
| postgresql | 18.4, 17.10, 16.14 | `postgres` | debian-slim | sha256 |
| prometheus | 3.13.0, 3.5.4 | `prom/prometheus` | distroless-static | commit |
| redis | 7.4.8, 7.2.13 | `redis` | debian-slim | commit |
| telegraf | 1.39.1, 1.38.4 | `telegraf` | distroless-static | commit |
| traefik | 3.7.6, 3.6.22 | `traefik` | distroless-static | commit |
| valkey | 9.1.0, 8.1.8 | `valkey/valkey` | debian-slim | commit |
| zookeeper | 3.9.5, 3.9.4 | `zookeeper` | debian-slim | sha512 |

The upstream test suite of each image is in the table of
[testing.md](../wiki/how-it-works/testing.md#gate-2-the-upstream-projects-own-suite).

## Commands

Run from the repository root.

```bash
make -C images/nats/2.14 help           # the targets of one version directory
make build IMG=nats                     # build the hardened image (newest version directory)
make image-test IMG=nats                # run its functional suite against that image
make compare IMG=nats                   # build hardened and vanilla, scan both (needs trivy)
make test                               # the contract tests for every image directory, no docker
```

## Known gaps

The existing images differ from the current contract in known ways: no discovery
records, four functional suites below the 15-test minimum, a failing full nginx suite,
older runner arguments. The list is in
[image-layout.md](../wiki/how-it-works/image-layout.md#known-gaps-against-the-current-contract).

## Where things are explained

| Question | Read |
|---|---|
| The contract, Makefile targets, tags, runtime user and low ports | [image-layout.md](../wiki/how-it-works/image-layout.md) |
| Version directories and their names | [versioning.md](../wiki/how-it-works/versioning.md) |
| What `BUILD.md` must contain | [build-receipt.md](../wiki/how-it-works/build-receipt.md) |
| The test gates and the upstream suite of each image | [testing.md](../wiki/how-it-works/testing.md) |
| A walkthrough on one image | [build-and-test-an-image.md](../wiki/guides/build-and-test-an-image.md) |
| Adding an image | [onboard-a-new-image.md](../wiki/guides/onboard-a-new-image.md), `.claude/skills/new-image/SKILL.md` |
| Facts about one image | its `BUILD.md` and `TESTING.md` |
