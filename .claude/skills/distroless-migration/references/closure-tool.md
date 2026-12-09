# Runtime library closure tool — specification

**Status: specified, not implemented.** No `closure.sh` exists in this repository and no
image uses Procedure C. This file is the specification to implement against; when the tool
is written it belongs in `lib/` next to `lib/test_helpers.py`.

The tool runs **inside the builder stage** (Debian, dpkg available) and produces a staging
root that Procedure C copies into the distroless final stage. Nothing here runs in the final
image.

**Same Debian release on both sides.** Base exclusion and the `status.d` entries work by
package name and soname, and both differ between Debian releases (`libssl3` in Debian 12,
`libssl3t64` in Debian 13). The builder must therefore be the release of the base: a
`debian:trixie` builder for the `*-debian13` variants, or the `*-debian12` variants for a
`debian:bookworm` builder. The C images in this repository build on `debian:bookworm` today,
so Procedure C either moves their builders to trixie or uses a `*-debian12` base. `build`
enforces this (step 0).

The multiarch paths below are those of amd64 (`x86_64-linux-gnu`); the tool derives them with
`dpkg-architecture -qDEB_HOST_MULTIARCH`.

## CLI contract

```
closure.sh build   --staging <dir> --base-dir <dir> [--extras <file>] <elf-path>...
closure.sh verify  --manifest <closure-manifest.json> --ld-debug-dir <dir> --shipped <file>
                   --container-logs <file>
closure.sh selftest
```

Exit codes: 0 = success; 1 = usage/internal error, or missing evidence; 2 = verification
found misses (the miss list is printed one path per line, prefixed `MISS `).

`--base-dir` holds three files describing the exact base image (one directory per base
digest), written by:

```bash
set -euo pipefail
out=<base-dir>; mkdir -p "$out"
cid=$(docker create <base-ref>@<digest>)
trap 'docker rm "$cid" > /dev/null' EXIT
docker export "$cid" > "$out/base.tar"
tar -tf "$out/base.tar" | sed 's|^|/|' > "$out/files.txt"
tar -xOf "$out/base.tar" --wildcards 'var/lib/dpkg/status.d/*' \
    | awk '/^Package:/{print $2}' | sort -u > "$out/packages.txt"
tar -xOf "$out/base.tar" etc/debian_version > "$out/debian_version"
rm "$out/base.tar"
test -s "$out/packages.txt" && test -s "$out/debian_version"
```

GNU tar matches member names literally on extraction unless `--wildcards` is given;
`pipefail` makes a failed export or extraction fail the script instead of leaving an empty
list.

## `build` algorithm (deterministic, no judgment)

0. **Release check**: the major release in the builder's `/etc/debian_version` must equal
   the one in `<base-dir>/debian_version`; otherwise exit 1 with
   `RELEASE-MISMATCH builder <a> base <b>`.
1. **Seed set** = the ELF paths given on the command line (app binaries + any app
   plugin `.so` files the Dockerfile ships), plus every `.so` matched by the
   extras file (format below).
2. **glibc's run-time libraries** (loaded with dlopen, so `objdump` does not list them):
   glibc loads `libnss_files.so.2`, `libnss_dns.so.2` and `libresolv.so.2` for user and
   host lookups (getpwuid, DNS). They belong to libc6, which the base provides, so they are
   checked, not copied: `libc6` must be in `<base-dir>/packages.txt` and each of the three
   paths (from `dpkg -L libc6`) must be in `<base-dir>/files.txt`. Otherwise exit 1 (wrong
   base variant).
3. **Dependency walk**: for each ELF in the working set, read direct deps with
   `objdump -p <elf> | awk '/NEEDED/{print $2}'`. Resolve each soname to a path:
   a. honor RUNPATH/RPATH of the requesting ELF (`objdump -p | awk '/RUNPATH|RPATH/'`),
   b. else the multiarch dirs `/lib/x86_64-linux-gnu`, `/usr/lib/x86_64-linux-gnu`,
   c. else `ldconfig -p` lookup.
   Unresolvable soname → exit 1 with `UNRESOLVED <soname> needed by <elf>`.
   Add resolved paths to the working set; repeat until fixpoint.
4. **Base exclusion**: drop a resolved path only when the path itself is in
   `<base-dir>/files.txt`. A package listed in `packages.txt` does not prove that every file
   of it is present in the base, and an extras entry may ask for such a file (the gconv
   modules of libc6 under "Known risks"). Both sides are compared in their `/usr` form (on a
   merged-/usr release `/lib` is a link to `usr/lib`). A path whose package is in the base but whose file
   is not is copied (step 6) and gets no `status.d` entry of its own (step 7): the base's entry
   already attributes the package.
5. **Attribution**: for each remaining path, `dpkg -S <realpath>` → package;
   `dpkg-query -W -f '${Package} ${Version} ${Architecture}\n' <pkg>`.
   A path owned by no package (a file our build created): allowed only if it lives
   under the app prefix (/usr/local, /opt/<app>); anywhere else → exit 1
   (`UNOWNED <path>`), because it would be unattributable to scanners.
6. **Copy** each lib (and the symlink chain: soname symlink + real file) into
   `<staging>` preserving absolute paths.
7. **status.d entries**: for every distinct copied package not in `packages.txt`, write
   `<staging>/var/lib/dpkg/status.d/<package>` containing the full control
   paragraph from `dpkg-query -s <package>` with the `Conffiles:` section removed
   and `Status: install ok installed` as the first line (this is the distroless
   convention; trivy/syft parse these).
8. **Loader cache**: `ldconfig -r <staging>` to pre-generate
   `<staging>/etc/ld.so.cache` (Debian's loader would also find the multiarch
   dirs without it; the cache makes it explicit and fast).
9. **Manifest**: write `<staging>/usr/share/safecontainers/closure-manifest.json`:
   `[{"path":..., "sha256":..., "package":..., "version":..., "arch":...}, ...]`
   sorted by path.

## `--extras` file format (`image/closure-extra.txt`)

One entry per line; `#` comments. Two forms:
- absolute glob: `/usr/lib/x86_64-linux-gnu/sasl2/*.so` (dlopen'd plugin dirs)
- `pkg:<debian-package>`: include every `.so` that package ships
  (e.g. `pkg:libsasl2-modules`).
Seed entries join step 1, and their own dependencies are walked too.

## `verify` mode — the LD_DEBUG capture-diff gate

Inputs:
- `--manifest`: the closure manifest written by `build`.
- `--ld-debug-dir`: the `LD_DEBUG` logs captured while the full functional suite ran
  against the image (`docker run -e LD_DEBUG=libs,files -e LD_DEBUG_OUTPUT=<writable>/ld-debug ...`;
  glibc appends `.<pid>` per process), copied out of the containers before they are removed.
- `--shipped`: the full file list of the final image (`docker export <cid> | tar -tf -`,
  one path per line, leading `/` added).
- `--container-logs`: the `docker logs` output of every container the suite started,
  concatenated into one file by the caller before the containers are removed.

Evidence check (exit 1, `NO-EVIDENCE <reason>`, before any comparison): the directory holds
no `ld-debug.*` file; a log file is empty; the container-log file is missing; or the loaded
set (below) contains none of the manifest's paths. Two empty sets never pass the gate.

Algorithm:
1. Loaded set = every path in the log lines that report a mapped object. The patterns
   (glibc's `file=<path> [<ns>];  generating link map` and `calling init: <path>`) are
   constants in the tool, copied from a real capture made by `selftest`, not from memory.
2. Attempted-but-failed set = sonames from `find library=<name>` lines that have
   no corresponding success line for any path ending in `<name>`.
3. Fail (exit 2) if: any loaded path is absent from `--shipped`, or the
   attempted-but-failed set is non-empty (excluding an allowlist of known-benign
   optional probes, kept in the tool with a comment per entry —
   e.g. glibc probing `libgcc_s.so.1` variants on static images).
4. Also fail (exit 2) on any `cannot open shared object` line in `--container-logs`,
   whatever the `LD_DEBUG` logs say.
5. Print every manifest path that is not in the loaded set as `UNUSED <path>`
   (information, not a failure: it was copied but no test loaded it).

The gate is only meaningful if the functional suite actually exercises the
dlopen paths (e.g. memcached tests must include a SASL auth test once SASL extras
ship, or the plugin dir is dead weight and unverified — prefer adding the test).

## `selftest` (must pass before first use on a real image; CI-able)

1. Compile a fixture: tiny C binary linking `-lz` and `dlopen("libssl.so.3")`.
2. `build` without extras → closure contains libz (attributed to zlib1g, status.d
   entry parses, sha256 matches) and does not contain libssl.
3. `build` with `pkg:libssl3t64` extras (the Debian 13 package name) → libssl included +
   status.d entry.
4. Assemble `FROM gcr.io/distroless/base-debian13:nonroot@<digest>` (a digest from the
   skill's "Verified base digests" table; see C2) + staging, run the fixture with LD_DEBUG,
   `verify` → exit 0; delete libz from staging, `verify` → exit 2 naming libz; empty the
   log directory, `verify` → exit 1 (`NO-EVIDENCE`).
5. `build` in a `debian:bookworm` builder against the Debian 13 base → exit 1
   (`RELEASE-MISMATCH`).
6. `trivy image --format json` on the fixture image must attribute zlib1g by
   package name — proves scanner honesty end-to-end.

## How Procedure C uses the tool (draft steps)

Everything in Procedure G applies, plus:

- C1. The tool's `selftest` passes before its first use on an image.
- C2. Choose the base variant: pure C uses `base-debian13`; a binary that links libstdc++
  (`objdump -p <bin> | grep NEEDED | grep stdc++`) uses `cc-debian13`. The builder must be
  `debian:trixie` (see "Same Debian release on both sides"). Neither variant has a digest in
  the skill's "Verified base digests" table yet; verify one with `cosign` and add it before
  the first use.
- C3. Declare libraries loaded at run time (dlopen) in `image/closure-extra.txt`, seeded from
  the image's row in `image-nuances.md`.
- C4. The builder stage runs `build`; the final stage is the base plus
  `COPY --from=builder /closure/ /`, the application binaries, configuration and
  `passwd`/`group`.
- C5. Extra gate: run the full functional suite against containers started with
  `-e LD_DEBUG=libs,files -e LD_DEBUG_OUTPUT=<writable dir>/ld-debug`; before each container
  is removed, copy its logs out and append its `docker logs` output to the container-log
  file; then run `verify`. Any miss fails the gate and names what to add to
  `closure-extra.txt`; missing evidence fails it too.
- C6. Scan gate: every finding trivy reports for a copied library carries a package name and
  version, which proves the `status.d` entries work.

## Known risks (unverified; confirm and record as gotchas when the tool exists)

- gconv charset modules (libc6): needed if the app converts encodings at runtime
  (postgres client-encoding conversions). Not covered by ldd; must be an extras
  entry; the LD_DEBUG gate catches misses only if tests exercise the encoding.
- krb5/GSSAPI (curl): loads mechanism plugins from `/usr/lib/x86_64-linux-gnu/krb5/`
  in some flows; list as extras for images built `--with-gssapi` or accept the
  documented feature gap with a skip-tested delta.
- App-owned plugin dirs (mariadb `/opt/mariadb/lib/plugin/*.so`, nginx dynamic modules if ever
  enabled): they are app files (no status.d needed) but must be passed as seed
  ELFs so their NEEDED libs enter the closure.
