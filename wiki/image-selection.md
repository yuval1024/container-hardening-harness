# How the images were selected

The catalog has 21 images. This page says how they were chosen and what the popularity
data in `data/` is, and is not.

## The selection rule

The images were **not** picked mechanically by pull count. They were picked to cover
the build-system families that the onboarding procedure had to learn, preferring widely
used infrastructure software within each family. The popularity data was a sanity
check, not the selector.

| Family | Images |
|---|---|
| C, built with `configure` and `make` | curl, memcached, nginx, postgresql |
| C, built with plain `make` | haproxy, mosquitto, redis, valkey |
| C++, built with cmake | mariadb |
| Go, single static binary | alertmanager, blackbox-exporter, caddy, coredns, etcd, nats, node-exporter, prometheus, telegraf, traefik |
| JVM service, built with Maven | zookeeper |
| Go application with a Node-built web UI and run-time tools | gitea |

Each family needs different things from the procedure: where the build flags come from,
how the source is pinned, how the upstream test suite is run, and what the runtime
image must contain. One image per family would have been enough to write the procedure;
several per family show that it repeats.

The families that are missing (Python, Node, Rust, Erlang, more JVM) are listed in the
[roadmap](roadmap.md).

Two widely used Go services, vault and consul, were considered and left out: the
`LICENSE` file of each repository is the Business Source License (read on 2026-12-09),
and this catalog only rebuilds software under open-source licences.

## The popularity snapshot

In January 2026 (2026-01-29 and 2026-01-30) the project collected Docker Hub pull counts
for 18,945 repositories, from Docker Hub's public catalog search and repository API. The
metric is `pull_count`: lifetime pulls of a repository as Docker Hub reports them.

- The 10,000th repository by pulls had 16,676 lifetime pulls.
- 735 repositories had at least 10 million pulls, 67 at least 1 billion.

The 1,000 repositories with the most pulls ship as `data/dockerhub-pulls-2026-01.csv`
(columns `rank`, `repository`, `pull_count`). `data/README.md` describes the file.

### It is not a complete ranking

Catalog search returns a bounded number of results per category, so some very popular
repositories were never collected. `prom/prometheus`, `prom/alertmanager`,
`prom/node-exporter`, `prom/blackbox-exporter` and `gitea/gitea` are in the catalog of
this repository and absent from the snapshot. A missing repository is not an unpopular
one, and a rank in this file is a rank inside the collection, not a Docker Hub rank.

## Where the catalog images sit in the snapshot

```bash
python3 tools/dockerhub_pulls.py --snapshot data/dockerhub-pulls-2026-01.csv --catalog
```

The command reads the upstream image of every catalog entry from `catalog.yaml` and
looks it up offline. Its output, ordered by rank:

| Catalog image | Upstream repository | Rank in snapshot | Lifetime pulls |
|---|---|---|---|
| memcached | `library/memcached` | 2 | 13.05 billion |
| nginx | `library/nginx` | 3 | 12.76 billion |
| redis | `library/redis` | 9 | 10.28 billion |
| postgresql | `library/postgres` | 10 | 10.19 billion |
| curl | `curlimages/curl` | 14 | 6.51 billion |
| traefik | `library/traefik` | 27 | 3.45 billion |
| mariadb | `library/mariadb` | 33 | 3.04 billion |
| haproxy | `library/haproxy` | 58 | 1.11 billion |
| caddy | `library/caddy` | 81 | 671 million |
| mosquitto | `library/eclipse-mosquitto` | 84 | 654 million |
| telegraf | `library/telegraf` | 85 | 626 million |
| zookeeper | `library/zookeeper` | 118 | 336 million |
| coredns | `coredns/coredns` | 122 | 327 million |
| nats | `library/nats` | 147 | 225 million |
| valkey | `valkey/valkey` | 284 | 63 million |
| alertmanager | `prom/alertmanager` | not in snapshot | |
| blackbox-exporter | `prom/blackbox-exporter` | not in snapshot | |
| gitea | `gitea/gitea` | not in snapshot | |
| node-exporter | `prom/node-exporter` | not in snapshot | |
| prometheus | `prom/prometheus` | not in snapshot | |
| etcd | `gcr.io/etcd-development/etcd` | not a Docker Hub repository | |

Fifteen of the 21 are in the snapshot, eight of them with more than a billion lifetime
pulls. Lifetime pulls favour old repositories and say nothing about current use; the
table shows that the catalog is made of widely deployed software, not that it is "the
top N".

## Looking up current numbers

Without `--snapshot` the tool asks the public Docker Hub API, one request per
repository:

```bash
python3 tools/dockerhub_pulls.py nginx prom/prometheus
```

Counts from the live API are later than the snapshot and must not be mixed with its
ranks.
