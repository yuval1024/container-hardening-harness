---
name: distroless-migration
description: "Move the runtime stage of a SafeContainers image from debian:bookworm-slim to a digest-pinned Google Distroless base (debian13). Supported today: static binaries (Procedure G, used by the ten Go images in this repo). Dynamic C/C++ images (Procedure C) are specified but not implemented. Covers digest pinning and signature verification, the no-shell final stage, uid 10001 via passwd/group files, healthcheck policy, test adaptation, and bumping a pinned base digest. Triggers on: distroless migration, migrate base image, migrate runtime to distroless, remove the base image CVEs, bump distroless digest."
---

# Distroless runtime migration

Purpose: replace a `debian:bookworm-slim` runtime stage by a digest-pinned Google Distroless
debian13 base, so that the image carries no OS packages beyond what the base ships, and keep
every test gate green.

Written to be executed literally: each step has one action, one verification and one failure
rule. A failure that matches no rule is written to `factory/ATTENTION.md` (format in
`.claude/skills/factory-nightly/SKILL.md`) and the image is reverted.

All paths are relative to the repository root. Gotcha IDs (DL-n, ENV-n) refer to entries in
`.claude/skills/new-image/LEARNINGS.md` (DL-n: topic 6, ENV-n: topic 11).

## Inputs

| Input | Required | Meaning |
|---|---|---|
| `IMAGE` | yes | directory name under `images/`; all of its version directories are migrated together |

## Prerequisites

| Tool | Needed for | If missing |
|---|---|---|
| `docker` with BuildKit (`docker buildx`), `make`, `git` | everything | stop |
| `python3` with `pytest` and the Docker SDK (`pip install pytest docker`) | `make test`, `make test-vanilla` | stop |
| `trivy` | the scan gate (G6) | stop |
| `cosign` (optional) | verifying a base digest's signature | apply the reuse rule in "Base images and digests"; a digest that is not already recorded cannot be used |

## Status in this repo

Derived from the final `FROM` line of every `images/*/*/image/Dockerfile`:

```bash
for f in images/*/*/image/Dockerfile; do
  printf '%s\t%s\n' "$f" "$(grep -E '^FROM ' "$f" | tail -1 | awk '{print $2}')"
done
```

| Images | Runtime base | Status |
|---|---|---|
| alertmanager, blackbox-exporter, caddy, coredns, etcd, nats, node-exporter, prometheus, telegraf, traefik (20 version directories) | `gcr.io/distroless/static-debian13:nonroot`, digest-pinned | migrated with Procedure G |
| curl, haproxy, memcached, mosquitto, nginx, redis, valkey | `debian:bookworm-slim` | not migrated: dynamically linked C binaries need Procedure C, which is not implemented |
| mariadb, postgresql | `debian:bookworm-slim` | not migrated: Procedure C, and their first-run initialisation is a bash entrypoint |
| gitea | `debian:bookworm-slim` | not migrated: needs git and a shell at run time |
| zookeeper | `debian:bookworm-slim` | not migrated: JVM runtime and a bash entrypoint |

`references/image-nuances.md` has the per-image notes. Do not start a migration for an image
whose row there says "do not migrate".

## Which procedure

| The image ships | Procedure |
|---|---|
| only statically linked binaries (in the builder, musl `ldd <binary>` prints `Not a valid dynamic program`, glibc `ldd` prints `not a dynamic executable`) and needs no shell or other tool at run time | **Procedure G** (below) — supported |
| dynamically linked binaries | **Procedure C** — specified, not yet implemented in this repo; see the last section |
| a shell entrypoint that does real work, a JVM, or tools it shells out to | none; stop and report |

## Hard rules

1. The base is pinned **by digest** in the Dockerfile and the digest is recorded in `BUILD.md`.
   Never a floating tag.
2. A digest is used only after its signature is verified, or under the reuse rule below.
3. The final stage contains **no `RUN`** (there is no shell). Whatever needed `RUN` moves to
   the builder stage and is copied.
4. Every file copied into the final stage beyond the base is either an application file or
   belongs to a package with a `/var/lib/dpkg/status.d/<package>` entry, so that scanners can
   attribute it. Procedure G copies only application files.
5. The container user is uid/gid 10001, declared by `image/passwd` and `image/group` copied
   over the base's files (the base's `nonroot` user is 65532), with `USER 10001:10001`.
6. One image at a time. All gates green before the next image.

## Base images and digests

Verified base digests (recorded when the images above were migrated):

| Reference | Digest | Platform | Used for |
|---|---|---|---|
| `gcr.io/distroless/static-debian13:nonroot` | `sha256:dfadf31470f770fcabd48903762dce126958e98d1ce320acf1216bbfaa42d79c` | linux/amd64 | static binaries |

Its signature was verified when the first image was migrated and has not been re-checked
since; run the `cosign verify` command below when `cosign` is available.

The digest is that of the linux/amd64 image manifest, not of the multi-platform index, so the
Dockerfiles that use it build for linux/amd64. The base sets
`PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin` and
`SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt`, and ships CA certificates, tzdata and
`/tmp`; do not copy those.

Check that a digest still resolves, and see what the tag points to today:

```bash
docker buildx imagetools inspect gcr.io/distroless/static-debian13@<digest> --format '{{json .Manifest}}' > /dev/null; echo "exit=$?"
docker buildx imagetools inspect gcr.io/distroless/static-debian13:nonroot --format '{{json .Manifest}}' \
  | python3 -c 'import json,sys; m=json.load(sys.stdin); print(next(x["digest"] for x in m["manifests"] if x["platform"]["os"]=="linux" and x["platform"]["architecture"]=="amd64"))'
```

Use `docker buildx imagetools inspect` for these checks, not `docker manifest inspect`.

**Signature verification.** The distroless project signs its images with keyless cosign:

```bash
cosign verify gcr.io/distroless/static-debian13@<digest> \
  --certificate-oidc-issuer https://accounts.google.com \
  --certificate-identity keyless@distroless.iam.gserviceaccount.com
```

Failure rule: non-zero exit: do not use the digest; ATTENTION `base-signature-failed`.
Exit 0: write the verification record in `BUILD.md` (G5) as one line,
`- Base signature verified: <digest> (cosign, keyless@distroless.iam.gserviceaccount.com, <UTC date>)`.

**Reuse rule when `cosign` is not installed.** You may pin a digest without verifying it in
this run only if a verification record for it exists, that is:

- it is in the "Verified base digests" table above, or
- a `BUILD.md` has a verification record for it:
  `grep -rlF -- '- Base signature verified: <digest> (cosign,' images/*/*/BUILD.md` prints at
  least one file. A `BUILD.md` that only mentions the digest (in a `FROM` line, a reuse note
  or a bump note) is not a verification record.

Reuse it unchanged and write in `BUILD.md`: "digest reused from <table or file>; signature
not re-verified in this run (cosign not installed)". For any other digest (a newer digest of
the same tag, or another variant) stop: ATTENTION `base-signature-failed` with the evidence
line `cosign not installed; <digest> unverified`. Do not pin it.

## Procedure G — static binaries

Do every step for every version directory of the image.

**Clean start.** Before the first edit, the paths this procedure may change must have no
uncommitted changes, so that a revert restores only what this run changed:

```bash
git status --porcelain -- images/<image>/ images/README.md catalog.yaml
```

Verification: the command exits 0 and prints nothing. Failure rule: it prints anything or
fails: do not edit;
ATTENTION `distroless-migration-dirty-tree` with the printed lines; stop. ("Revert the version
directory" below means `git checkout -- <dir>` and deleting `<dir>/image/passwd` and
`<dir>/image/group` if this run created them; because of this check, that discards only this
run's edits.)

**G0. Baseline.** Before the first edit, with the current image built (`make -C <dir> build`):

```bash
TAG="$(make -C <dir> -s --no-print-directory --eval 'print-%: ; @echo $($*)' print-TAG)"
SCANS="$(mktemp -d)/<image>-<version>"   # file prefix; keep this directory until G6 is done
trivy image -q --severity HIGH,CRITICAL --format json "$TAG" > "$SCANS-before.json"
docker image inspect "$TAG" --format '{{.Size}}' > "$SCANS-size-before.txt"
```

Verification: the JSON file parses. Failure rule: image not built or scan fails: stop; the
after/before comparison of G6 needs this file.

**G1. Preconditions.** The Dockerfile asserts in the builder stage that the binary is static
and prints its version. Failure rule: it does not: add those assertions first, following
`.claude/skills/new-image/SKILL.md`, and get the gates green before migrating.

**G2. passwd and group.** Create `image/passwd` and `image/group`:

```
<name>:x:10001:10001:<name>:<home>:/sbin/nologin
```
```
<name>:x:10001:
```

`<home>` is the home directory the old `useradd` gave the user; if there was none, the
image's data directory, or `/` for a stateless image.

**G3. Runtime stage.** Edit only the final stage of `image/Dockerfile`:

1. `FROM gcr.io/distroless/static-debian13:nonroot@<digest>`.
2. Delete every `RUN`. Recreate its effects in the builder: a directory the service writes to
   becomes an empty skeleton made in the builder (`mkdir -p /out/skel/<dir>`) and copied with
   `COPY --from=builder --chown=10001:10001 /out/skel/<dir> <dir>`. A directory that is only a
   mount point needs nothing. For a mode other than 0755 see gotcha DL-3.
3. `COPY passwd /etc/passwd` and `COPY group /etc/group`.
4. HEALTHCHECK: apply the healthcheck policy below.
5. `USER 10001:10001`. ENTRYPOINT and CMD stay exec-form with absolute paths and keep the
   split they had. If the old ENTRYPOINT was a shell script, apply gotcha DL-5 first.

Verification: `make -C <dir> build` exits 0.
Failure rule: revert the version directory (see "Clean start"), ATTENTION `distroless-migration-failed` with the last 30 lines of the build output.

**G4. Filesystem check** (there is no shell to look around with):

```bash
T="$(mktemp -d)"
NAME="sc-<image>-g4-$$-$RANDOM"
trap 'docker rm -f "$NAME" > /dev/null 2>&1; rm -rf "$T"' EXIT
docker create --name "$NAME" "$TAG" > /dev/null
docker export "$NAME" | tar -tf - > "$T/files.txt"
for p in '^tmp/$' '^etc/ssl/certs/ca-certificates\.crt$' '^usr/share/zoneinfo/UTC$' '^etc/passwd$'; do
  if grep -qE "$p" "$T/files.txt"; then echo "ok      $p"; else echo "MISSING $p"; fi
done
grep -E '^(usr/)?s?bin/(sh|bash|dash|ash|busybox)$' "$T/files.txt"   # must print nothing
docker image inspect "$TAG" --format '{{.Config.User}} {{.Config.Healthcheck}}'
```

Verification: four `ok` lines, no shell path, and the user is `10001:10001`. The application
binary is listed under `usr/bin/` when it was copied to `/bin` (gotcha DL-2).
Failure rule: a `MISSING` line means the wrong base variant: stop, revert, ATTENTION
`distroless-migration-failed`.

**G5. BUILD.md.** Replace the runtime lines: base reference, digest, the date it was verified
or the reuse note, "no HEALTHCHECK (no shell in the base)" where one was removed, and the
image size before and after.

**G6. Gates.** First adapt the tests with the test-contract table below. Then, per version
directory, each command redirected to a log file (never piped):

```bash
make -C <dir> build
make -C <dir> test
make -C <dir> test-vanilla
make -C <dir> upstream-test-quick
trivy image -q --severity HIGH,CRITICAL --format json "$TAG" > "$SCANS-after.json"
```

Verification, all of:
- the four `make` commands exit 0;
- no OS-package finding remains, and the scanner did find the base's package inventory (an
  empty or failed report is not a clean one):
  `python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); r=[x for x in d.get("Results") or [] if x.get("Class")=="os-pkgs"]; print(sum(len(x.get("Vulnerabilities") or []) for x in r) if (d.get("Metadata") or {}).get("OS") and r else "no OS package inventory")' "$SCANS-after.json"`
  prints `0`;
- the application-level findings are the same set of IDs as before (the builder stage did not
  change, so the binary is the same):

```bash
ids() { python3 -c 'import json,sys; r=json.load(open(sys.argv[1])).get("Results") or []; print("\n".join(sorted(v["VulnerabilityID"]+" "+v["PkgName"] for x in r if x.get("Class")!="os-pkgs" for v in x.get("Vulnerabilities") or [])))' "$1"; }
diff <(ids "$SCANS-before.json") <(ids "$SCANS-after.json") && echo "application findings unchanged"
```

Failure rule: any gate fails on the hardened image: revert the version directory, ATTENTION
`distroless-migration-failed` with the failing gate's last 30 lines. If only `test-vanilla`
fails, run the failing tests against the vanilla image with the tests as they were before
this run (`git worktree add "$(mktemp -d)/base" HEAD`, then `make -C <that worktree>/<dir>
test-vanilla`; remove the worktree afterwards with `git worktree remove`). They fail there
too: the cause is not this migration; find it (for example gotcha ENV-4), record it in
TESTING.md and in ATTENTION `vanilla-baseline-failure`, do not revert. They pass there: this
run's test adaptation broke them; fix the adaptation, or revert the version directory.

**G7. Records.**
- `images/<image>/TESTING.md`: a results section with the gate results, the OS-finding count
  before and after, the sizes, and a "Known deltas" line for every per-variant test change.
- `python3 tools/catalog.py --write`, then replace the table in `images/README.md` with the
  output of `python3 tools/catalog.py --markdown`.
- If you met a failure that is not in topic 6 of `.claude/skills/new-image/LEARNINGS.md`, add
  an entry there in that file's format.

## Healthcheck policy

| Situation | Policy |
|---|---|
| The image ships a probe binary (a `<bin> --health` style command, `pg_isready`, `mariadb-admin`) | keep the HEALTHCHECK, exec-form, absolute path; it works without a shell |
| The probe used a shell (`bash` `/dev/tcp`, `wget`, `curl` not shipped by the application) | remove the HEALTHCHECK; add a "Known deltas" line to TESTING.md; tests probe from outside |
| A probe is still wanted | do not add busybox or curl to the image; ATTENTION `wants-probe-binary` for a human decision |

## Test-contract adaptation

On a distroless image `exec_run` works only for an exec-form command whose first element is a
binary the image ships. Audit `images/<image>/tests/` and replace:

| Old pattern | Replacement |
|---|---|
| `exec_run(["id","-u"])`, `["grep","^Uid:","/proc/1/status"]` | assert `container.attrs["Config"]["User"] == "10001:10001"` and that the UID column of `docker_client.api.top(container.id)` is not root |
| `exec_run(["sh","-c", ...])`, `stat`, `cat`, `test` | an outside probe (TCP or HTTP), the archive API (`get_archive`) for ownership or file content, or exec of a shipped binary |
| `exec_run(["<shipped binary>", ...])` | keep |
| readiness check through a shell inside the container | an outside TCP or HTTP wait (`wait_for_tcp`, `wait_for_http` in `lib/test_helpers.py`) |

Do not change `Dockerfile.vanilla`. When hardened and vanilla now need different assertions,
branch on the variant inside the test (preferred) or skip on one variant; either way the
test's comment names the numbered "Known deltas" entry in TESTING.md that justifies it.

## Base digest bump

Used by `factory-nightly` (class `b` and periodic refresh) for an image that is already
migrated.

0. Clean start: `git status --porcelain -- images/<image>/` exits 0 and prints nothing.
   Failure rule: it prints anything or fails: ATTENTION `base-refresh-dirty-tree`; stop without editing.
1. Pinned digest: `grep -E '^FROM ' <dir>/image/Dockerfile | tail -1 | grep -oE 'sha256:[0-9a-f]{64}'`.
2. Current digest of the tag: the second command in "Base images and digests".
   Equal to the pinned one: nothing to do; add
   `- Base checked by factory-nightly <UTC date>: unchanged` to `BUILD.md` and stop.
3. Different: verify the new digest with `cosign`. Failure rule: verification fails, or
   `cosign` is not installed (a new digest is never covered by the reuse rule): ATTENTION
   `base-signature-failed`; stop.
4. In every version directory of the image, replace the digest in the final `FROM` line and in
   `BUILD.md`, and add `- Base digest bumped by factory-nightly <UTC date>` and the
   verification record line of step 3 to `BUILD.md`.
5. Run G4 and G6 (the "before" scan is the image as it was before step 4).
   Failure rule: revert the edits (`git checkout -- images/<image>/`; step 0 guarantees that
   discards only this run's edits), ATTENTION `base-refresh-failed`.

## Procedure C — dynamic C/C++ images (specified, not yet implemented in this repo)

No image in this repository uses this procedure, and the tool it depends on does not exist
here. `references/closure-tool.md` is its specification: a builder-stage script that computes
the shared-library closure of the shipped binaries, copies it into a staging tree together
with `status.d` package entries, and verifies it against the libraries the test suite
actually loads. Do not migrate a dynamically linked image by hand-copying libraries: that
produces files no scanner can attribute, which hard rule 4 forbids.

Implementing Procedure C means, in this order: write the tool to the specification, make its
self-test pass, add verified `base-debian13` and `cc-debian13` digests to the table above,
and migrate memcached first.

## Done means

For `IMAGE=<name>`, from the repository root, for every version directory `<dir>`:

- [ ] `grep -E '^FROM ' <dir>/image/Dockerfile | tail -1` matches
      `^FROM gcr\.io/distroless/[a-z0-9-]+:nonroot@sha256:[0-9a-f]{64}$`.
- [ ] `awk '/^FROM gcr\.io\/distroless/{f=1;next} f&&/^RUN/' <dir>/image/Dockerfile` prints
      nothing (no `RUN` in the final stage), and `grep -c '^USER 10001:10001' <dir>/image/Dockerfile`
      prints 1.
- [ ] `<dir>/image/passwd` and `<dir>/image/group` exist and contain `:10001:`.
- [ ] `grep -cF '<digest>' <dir>/BUILD.md` is at least 1.
- [ ] `make -C <dir> build`, `make -C <dir> test`, `make -C <dir> test-vanilla` and
      `make -C <dir> upstream-test-quick` exit 0, or the only failure is a `test-vanilla`
      failure that G6 showed on the tests as they were before this run and recorded.
- [ ] The G4 check prints four `ok` lines and no shell path.
- [ ] The G6 OS-package count for the hardened image is `0`, and the application-level
      vulnerability ID lists before and after are identical.
- [ ] `images/<name>/TESTING.md` has a results section for the migration.
- [ ] `git status --porcelain` lists changes only under `images/<name>/`, `images/README.md`,
      `catalog.yaml`, and, if written, `factory/ATTENTION.md` and
      `.claude/skills/new-image/LEARNINGS.md`.
