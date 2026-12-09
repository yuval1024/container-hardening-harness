# Results

This page holds the measured state of the catalog: a dated scan snapshot of every
hardened image next to its upstream image, produced by `tools/cve_compare.py`. Method and
caveats: [how-it-works/cve-comparison.md](how-it-works/cve-comparison.md). Functional and
upstream test results are recorded, dated, in each image's `TESTING.md`.

<!-- BEGIN:results -->
Scanner: Trivy 0.77.0, vulnerability database updated 2026-12-08; images scanned 2026-12-09. A finding is one vulnerability id on one package in one scanned file (a module built into two binaries counts twice); counts are severity HIGH or CRITICAL.

- Scope: 44 version directories of 21 images.
- HIGH+CRITICAL findings: hardened **2,014**, upstream **3,934** (-49%).
- Of which OS-package findings: hardened 987, upstream 2,452 (-60%); application findings: hardened 1,027, upstream 1,482 (-31%).
- Unique vulnerability ids, summed per image version: hardened 1,166, upstream 2,253 (-48%).
- Per version directory: hardened has fewer findings in **30**, the same number in **5**, more in **9**.

| Property | Hardened (of 44) | Upstream (of 44) |
|---|---|---|
| Runs as a non-root user | 44 | 14 |
| No shell in the image | 20 | 6 |
| No package manager in the image | 20 | 6 |
| No HIGH+CRITICAL OS-package finding reported | 20 | 14 |
| ...of which the scanner found no OS package database at all | 0 | 10 |
| Image is smaller than the other side | 23 | 21 |

| Image | Version | Upstream image | Hardened (OS + app) | Upstream (OS + app) | Change | Shell h / u | Root h / u | Size MB h / u |
|---|---|---|---|---|---|---|---|---|
| alertmanager | 0.32.2 | `prom/alertmanager:v0.32.2` | 48 (0 + 48) | 74 (0 + 74) | -35% | no / yes | no / no | 72 / 72 |
| alertmanager | 0.33.0 | `prom/alertmanager:v0.33.0` | 42 (0 + 42) | 68 (0 + 68) | -38% | no / yes | no / no | 80 / 80 |
| blackbox-exporter | 0.27.0 | `prom/blackbox-exporter:v0.27.0` | 49 (0 + 49) | 49 (0 + 49) | same | no / yes | no / yes | 34 / 34 |
| blackbox-exporter | 0.28.0 | `prom/blackbox-exporter:v0.28.0` | 48 (0 + 48) | 48 (0 + 48) | same | no / yes | no / yes | 36 / 36 |
| caddy | 2.10.2 | `caddy:2.10.2` | 46 (0 + 46) | 112 (44 + 68) | -59% | no / yes | no / yes | 47 / 59 |
| caddy | 2.11.4 | `caddy:2.11.4` | 17 (0 + 17) | 41 (13 + 28) | -59% | no / yes | no / yes | 51 / 63 |
| coredns | 1.13.2 | `coredns/coredns:1.13.2` | 65 (0 + 65) | 67 (0 + 67) | -3% | no / no | no / no | 78 / 78 |
| coredns | 1.14.4 | `coredns/coredns:1.14.4` | 30 (0 + 30) | 39 (0 + 39) | -23% | no / no | no / no | 78 / 77 |
| curl | 8.20.0 | `curlimages/curl:8.20.0` | 77 (77 + 0) | 52 (52 + 0) | +48% | yes / yes | no / no | 91 / 24 |
| curl | 8.21.0 | `curlimages/curl:8.21.0` | 77 (77 + 0) | 47 (47 + 0) | +64% | yes / yes | no / no | 91 / 24 |
| etcd | 3.5.32 | `gcr.io/etcd-development/etcd:v3.5.32` | 42 (0 + 42) | 66 (0 + 66) | -36% | no / no | no / yes | 94 / 66 |
| etcd | 3.6.13 | `gcr.io/etcd-development/etcd:v3.6.13` | 48 (0 + 48) | 72 (0 + 72) | -33% | no / no | no / yes | 91 / 64 |
| gitea | 1.25.5 | `gitea/gitea:1.25.5` | 203 (85 + 118) | 193 (75 + 118) | +5% | yes / yes | no / yes | 320 / 181 |
| gitea | 1.26.4 | `gitea/gitea:1.26.4` | 125 (85 + 40) | 117 (77 + 40) | +7% | yes / yes | no / yes | 310 / 173 |
| haproxy | 3.0.7 | `haproxy:3.0.7` | 22 (22 + 0) | 66 (66 + 0) | -67% | yes / yes | no / no | 101 / 103 |
| haproxy | 3.2.5 | `haproxy:3.2.5` | 22 (22 + 0) | 128 (128 + 0) | -83% | yes / yes | no / no | 104 / 106 |
| mariadb | 10.11.18 | `mariadb:10.11.18` | 23 (23 + 0) | 30 (4 + 26) | -23% | yes / yes | no / yes | 317 / 326 |
| mariadb | 11.4.12 | `mariadb:11.4.12` | 23 (23 + 0) | 30 (4 + 26) | -23% | yes / yes | no / yes | 317 / 326 |
| mariadb | 11.8.8 | `mariadb:11.8.8` | 23 (23 + 0) | 30 (4 + 26) | -23% | yes / yes | no / yes | 324 / 329 |
| memcached | 1.6.31 | `memcached:1.6.31` | 23 (23 + 0) | 63 (63 + 0) | -63% | yes / yes | no / no | 86 / 85 |
| memcached | 1.6.43 | `memcached:1.6.42` | 23 (23 + 0) | 105 (105 + 0) | -78% | yes / yes | no / no | 86 / 85 |
| mosquitto | 2.0.22 | `eclipse-mosquitto:2.0.22` | 28 (28 + 0) | 7 (7 + 0) | +300% | yes / yes | no / yes | 85 / 14 |
| mosquitto | 2.1.2 | `eclipse-mosquitto:2.1.2-alpine` | 34 (34 + 0) | 7 (7 + 0) | +386% | yes / yes | no / yes | 88 / 25 |
| nats | 2.12.12 | `nats:2.12.12` | 6 (0 + 6) | 14 (0 + 14) | -57% | no / no | no / yes | 18 / 17 |
| nats | 2.14.3 | `nats:2.14.3` | 2 (0 + 2) | 15 (0 + 15) | -87% | no / no | no / yes | 19 / 18 |
| nginx | 1.26.3 | `nginx:1.26.3` | 22 (22 + 0) | 203 (203 + 0) | -89% | yes / yes | no / yes | 89 / 192 |
| nginx | 1.28.3 | `nginx:1.28.3` | 22 (22 + 0) | 284 (284 + 0) | -92% | yes / yes | no / yes | 89 / 161 |
| node-exporter | 1.10.2 | `prom/node-exporter:v1.10.2` | 46 (0 + 46) | 46 (0 + 46) | same | no / yes | no / no | 25 / 26 |
| node-exporter | 1.11.1 | `prom/node-exporter:v1.11.1` | 43 (0 + 43) | 43 (0 + 43) | same | no / yes | no / no | 26 / 26 |
| postgresql | 16.14 | `postgres:16.14` | 85 (85 + 0) | 225 (199 + 26) | -62% | yes / yes | no / yes | 157 / 451 |
| postgresql | 17.10 | `postgres:17.10` | 85 (85 + 0) | 327 (301 + 26) | -74% | yes / yes | no / yes | 159 / 454 |
| postgresql | 18.4 | `postgres:18.4` | 90 (90 + 0) | 225 (199 + 26) | -60% | yes / yes | no / yes | 163 / 456 |
| prometheus | 3.5.4 | `prom/prometheus:v3.5.4` | 70 (0 + 70) | 68 (0 + 68) | +3% | no / yes | no / no | 307 / 307 |
| prometheus | 3.13.0 | `prom/prometheus:v3.13.0` | 48 (0 + 48) | 48 (0 + 48) | same | no / yes | no / no | 250 / 250 |
| redis | 7.2.13 | `redis:7.2.13` | 23 (23 + 0) | 104 (44 + 60) | -78% | yes / yes | no / yes | 112 / 117 |
| redis | 7.4.8 | `redis:7.4.8` | 23 (23 + 0) | 104 (44 + 60) | -78% | yes / yes | no / yes | 112 / 117 |
| telegraf | 1.38.4 | `telegraf:1.38.4` | 75 (0 + 75) | 180 (105 + 75) | -58% | no / yes | no / yes | 310 / 534 |
| telegraf | 1.39.1 | `telegraf:1.39.1` | 51 (0 + 51) | 195 (144 + 51) | -74% | no / yes | no / yes | 314 / 538 |
| traefik | 3.6.22 | `traefik:v3.6.22` | 26 (0 + 26) | 46 (12 + 34) | -43% | no / yes | no / yes | 184 / 191 |
| traefik | 3.7.6 | `traefik:v3.7.6` | 27 (0 + 27) | 47 (12 + 35) | -43% | no / yes | no / yes | 182 / 190 |
| valkey | 8.1.8 | `valkey/valkey:8.1.8` | 23 (23 + 0) | 99 (99 + 0) | -77% | yes / yes | no / yes | 113 / 111 |
| valkey | 9.1.0 | `valkey/valkey:9.1.0` | 23 (23 + 0) | 99 (99 + 0) | -77% | yes / yes | no / yes | 116 / 114 |
| zookeeper | 3.9.4 | `zookeeper:3.9.4` | 42 (23 + 19) | 26 (7 + 19) | +62% | yes / yes | no / yes | 236 / 315 |
| zookeeper | 3.9.5 | `zookeeper:3.9.5` | 44 (23 + 21) | 25 (4 + 21) | +76% | yes / yes | no / yes | 238 / 317 |
<!-- END:results -->
