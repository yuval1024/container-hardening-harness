# Build Recipe: Apache ZooKeeper 3.9.5 (hardened)

- Source: https://archive.apache.org/dist/zookeeper/zookeeper-3.9.5/apache-zookeeper-3.9.5.tar.gz
  (Apache source release tarball. archive.apache.org keeps every release;
  downloads.apache.org and dlcdn.apache.org no longer serve 3.9.5 — both
  returned 404 on 2026-12-08.)
- Source SHA512:
  `65beaebcb6ef7f69b844c2f0a59dc4d92f42845bdc3a9ca9fd31fe5927d37bab4e99e7009effd833a833e33e4fc81ba5ca0d23ee3a9cdc1990be8b6fc8fb79b7`
  (taken from the upstream `.sha512` file at onboarding 2026-07-04; the tarball
  served by archive.apache.org matched it on 2026-12-08; verified in-Dockerfile
  via `sha512sum -c`.
  Apache publishes SHA512, not SHA256, for release artifacts.)
- Git tag: `release-3.9.5`, peeled commit
  `293c895a8d966a3ecb92872be4a1daf87d725da2`
  (annotated tag — via `git ls-remote 'refs/tags/release-3.9.5^{}'`; recorded for provenance, the tarball is the pinned
  build artifact)
- Version lookup: `git ls-remote --tags --refs https://github.com/apache/zookeeper.git 'release-3.9.*' | sed 's#.*refs/tags/release-##' | grep -Ex '3\.9\.[0-9]+' | sort -V | tail -1`
  (prints the newest 3.9.x release tag as a version number)
- Builder image: eclipse-temurin:17-jdk-jammy (Temurin JDK 17.0.19+10 at
  onboarding) + apt maven (3.6.3, jammy) + curl/ca-certificates
- Runtime image: debian:bookworm-slim + the Temurin 17 JRE copied from
  eclipse-temurin:17-jre-jammy (`COPY --from=jre /opt/java/openjdk`) — the
  same JRE family/version as the official image's base
  (`java -version` → Temurin-17.0.19+10 on both hardened and vanilla).
  No extra apt packages installed in the runtime (bash/zlib1g are in the
  base; JRE ships its own cacerts).
- Build command (origin: the project's own documented build — README.md at
  the tag; the official docker-library image installs the prebuilt Apache
  -bin tarball and contains no build steps to mirror):
  `mvn -B -DskipTests install`
  then unpack `zookeeper-assembly/target/apache-zookeeper-3.9.5-bin.tar.gz`
  (the assembly is the same distribution layout as the official Apache -bin
  release artifact). No custom compiler/assembly flags — jar bytecode is
  fully defined by the pom at the tag; dependency jars come from Maven
  Central at pom-pinned versions.
  Builder also prefetches test-scope deps (`-pl zookeeper-server
  test-compile` + one warm test class) so the `test` stage's quick gate runs
  maven offline.
- Trimmed from the dist: `docs/` (static HTML) and `bin/*.cmd` (Windows).
- Patches: none
- In-Dockerfile assertions: tarball SHA512; runtime-stage `java -version`
  and `zkServer.sh version | grep "version 3.9.5"` (run-the-binary asserts
  live in the runtime stage, so they exercise the shipped base).
- Version stamp: our jars stamp `3.9.5` without a git sha (source tarball has
  no .git); official prints `3.9.5-293c895a...`. Tests match the prefix.
- User: zookeeper (uid/gid 10001); non-root-only model — /data /datalog
  /logs /conf chowned in-image, no root+gosu step-down (gosu not shipped).
- Entrypoint: `image/docker-entrypoint.sh` — official docker-library
  entrypoint (31z4/zookeeper-docker @ 3f6430f695fceae0858824d716654c7e2b38bad3)
  minus the root/gosu branch; honors the same ZOO_* env contract
  (ZOO_TICK_TIME, ZOO_SERVERS, ZOO_4LW_COMMANDS_WHITELIST, ZOO_CFG_EXTRA,
  ZOO_MY_ID, ...). ENTRYPOINT + CMD `["zkServer.sh","start-foreground"]`
  mirror the official image exactly.
- Build: `docker build -t localhost/safecontainers/zookeeper:3.9.5-hardened image/`
  (~4 min; the maven build itself is 1m36s — measured in the onboarding
  trial that decided source-build over the release-tarball fallback)
- Known deltas vs official image (sanctioned; see ../TESTING.md): source
  build vs prebuilt -bin tarball; no gosu/--user step-down (uid 10001 vs
  1000); wget/gnupg/dirmngr/netcat not shipped; docs/ dropped; version stamp
  without git sha; HEALTHCHECK added (official has none).
- Vanilla baseline: zookeeper:3.9.5 (Docker Official,
  eclipse-temurin:17-jre-jammy based)
- Test evidence: see ../TESTING.md (2026-07-04: functional 16/16 ×
  hardened+vanilla, upstream quick 66/0 offline-deterministic, healthcheck
  healthy ×2)
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
- Third-party file: `image/docker-entrypoint.sh` is 31z4/zookeeper-docker
  `3.9.5/docker-entrypoint.sh` at commit `3f6430f695fceae0858824d716654c7e2b38bad3`
  (MIT) with the root + gosu step-down block removed; see the root `NOTICE`.
