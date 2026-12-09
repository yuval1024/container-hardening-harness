#!/usr/bin/env python3
"""Build hardened + upstream ("vanilla") images for catalog entries, scan both with
Trivy, and emit a comparison table.

For every selected ``images/<name>/<branch>/`` directory this tool:

1. reads the image tags from the per-branch Makefile (``TAG`` / ``VANILLA_TAG``);
2. runs ``make build`` and ``make build-vanilla`` (skipped with ``--no-build``);
3. scans both images with ``trivy image --format json`` (all severities, all packages);
4. for Go images whose upstream binary is hidden from Trivy's gobinary analyzer
   (binary owned by a dpkg/apk package), extracts the upstream binary and scans it
   on its own, so both sides get the same dependency analysis;
5. records posture facts that do not depend on a vulnerability database: image size,
   configured user, presence of a shell and of a package manager, OS package count;
6. writes ``<out>/<name>/<version>/{hardened,vanilla}.trivy.json`` and
   ``summary.json``, then a combined ``results.json`` and ``table.md``.

Runs are resumable: an entry with an existing ``summary.json`` is skipped unless
``--force`` is given. Images created by the run are listed in ``<out>/created-images.txt``
so they can be removed later (``--cleanup`` removes them at the end of the run).

``--markdown-only`` rebuilds ``results.json`` and ``table.md`` from the ``summary.json``
files already in ``--out``; it does not build, scan or call docker.

Counting unit: one Trivy finding = one (vulnerability id, package) pair, the same unit
as the ``Total:`` line of ``trivy image``. Unique CVE ids are reported as well.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from catalog import upstream_image, version_key

DEFAULT_IMAGES_DIR = Path(__file__).resolve().parent.parent / "images"

HIGH_CRIT = ("HIGH", "CRITICAL")
SHELLS = ("bin/sh", "bin/bash", "bin/ash", "bin/dash", "bin/busybox", "usr/bin/sh", "usr/bin/bash",
          "usr/bin/dash", "usr/bin/busybox")
PKG_MANAGERS = ("usr/bin/apt-get", "usr/bin/dpkg", "sbin/apk", "usr/bin/yum", "usr/bin/dnf",
                "usr/bin/microdnf", "bin/rpm", "usr/bin/rpm")


# ---------------------------------------------------------------------------
# Process and Makefile helpers
# ---------------------------------------------------------------------------

def run(cmd: list[str], *, timeout: int | None = None, log: Path | None = None,
        cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Run a command, optionally teeing combined output to a log file."""
    if log is not None:
        with log.open("ab") as fh:
            fh.write(f"\n$ {' '.join(cmd)}\n".encode())
            fh.flush()
            return subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT, timeout=timeout,
                                  cwd=cwd, check=False)
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd,
                          check=False)


def make_var(branch_dir: Path, name: str) -> str:
    """Return the expanded value of a Makefile variable."""
    proc = run(["make", "-C", str(branch_dir), "-s", "--no-print-directory",
                "--eval", "print-%: ; @echo $($*)", f"print-{name}"])
    return proc.stdout.strip()


def discover(images_dir: Path, only: set[str] | None, all_branches: bool) -> list[dict]:
    """Return the selected version directories: the newest per image, or all of them."""
    entries = []
    for image_dir in sorted(p for p in images_dir.iterdir() if p.is_dir()):
        if only and image_dir.name not in only:
            continue
        branches = []
        for makefile in sorted(image_dir.glob("*/Makefile")):
            branch_dir = makefile.parent
            if not (branch_dir / "image" / "Dockerfile").exists():
                continue
            branches.append({
                "image": image_dir.name,
                "branch": branch_dir.name,
                "dir": branch_dir,
                "version": make_var(branch_dir, "VERSION"),
                "tag": make_var(branch_dir, "TAG"),
                "vanilla_tag": make_var(branch_dir, "VANILLA_TAG"),
            })
        if not branches:
            continue
        branches.sort(key=lambda b: version_key(b["version"]))
        entries.extend(branches if all_branches else branches[-1:])
    return entries


def vanilla_base_ref(branch_dir: Path, version: str) -> str | None:
    """Resolve the upstream image reference used by Dockerfile.vanilla."""
    dockerfile = branch_dir / "image" / "Dockerfile.vanilla"
    if not dockerfile.exists():
        return None
    return upstream_image(dockerfile.read_text(),
                          make_var(branch_dir, "VANILLA_VERSION") or version)


# ---------------------------------------------------------------------------
# Trivy report analysis (pure functions)
# ---------------------------------------------------------------------------

def findings(report: dict) -> list[dict]:
    """Flatten a Trivy JSON report into one row per (vulnerability id, package)."""
    rows = []
    for result in report.get("Results") or []:
        for vuln in result.get("Vulnerabilities") or []:
            rows.append({
                "id": vuln.get("VulnerabilityID"),
                "pkg": vuln.get("PkgName"),
                "installed": vuln.get("InstalledVersion"),
                "fixed": vuln.get("FixedVersion") or "",
                "severity": vuln.get("Severity"),
                "status": vuln.get("Status") or "",
                "class": result.get("Class"),
                "type": result.get("Type"),
                "target": result.get("Target"),
            })
    return rows


def summarise_findings(rows: list[dict]) -> dict:
    hc = [r for r in rows if r["severity"] in HIGH_CRIT]
    return {
        "all": len(rows),
        "high_critical": len(hc),
        "critical": sum(r["severity"] == "CRITICAL" for r in rows),
        "high": sum(r["severity"] == "HIGH" for r in rows),
        "os_high_critical": sum(r["class"] == "os-pkgs" for r in hc),
        "lang_high_critical": sum(r["class"] == "lang-pkgs" for r in hc),
        "unique_high_critical_ids": len({r["id"] for r in hc}),
        "fixable_high_critical": sum(bool(r["fixed"]) for r in hc),
    }


def os_package_count(report: dict) -> int:
    return sum(len(r.get("Packages") or []) for r in report.get("Results") or []
               if r.get("Class") == "os-pkgs")


def go_binary_targets(report: dict) -> list[str]:
    return [r["Target"] for r in report.get("Results") or [] if r.get("Type") == "gobinary"]


def effective_vanilla_hc(s: dict) -> int:
    """Vanilla HIGH/CRITICAL including the separately scanned Go binary, when applicable."""
    total = s["vanilla"]["high_critical"]
    extra = s.get("vanilla_extracted_binary")
    return total + (extra["high_critical"] if extra else 0)


def render_table(results: list[dict], trivy_version: str, db_updated: str) -> str:
    lines = [
        f"Scanner: Trivy {trivy_version}; vulnerability DB updated {db_updated}. "
        "Counts are HIGH+CRITICAL findings (one finding = one vulnerability id on one "
        "package in one scanned file).",
        "",
        "| Image | Version | Upstream image | Hardened H/C (OS + app) | Upstream H/C (OS + app) "
        "| Size MB (hardened / upstream) | Shell (hardened / upstream) "
        "| Root (hardened / upstream) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for s in results:
        if s.get("status") != "ok":
            lines.append(f"| {s['image']} | {s['version']} | {s.get('upstream_ref') or ''} | "
                         f"FAILED: {s.get('error', '')} | | | | |")
            continue
        h, v = s["hardened"], s["vanilla"]
        extra = s.get("vanilla_extracted_binary")
        v_app = v["lang_high_critical"] + (extra["high_critical"] if extra else 0)
        star = " *" if extra else ""
        lines.append(
            f"| {s['image']} | {s['version']} | `{s.get('upstream_ref') or ''}` | "
            f"{h['high_critical']} ({h['os_high_critical']} + {h['lang_high_critical']}) | "
            f"{effective_vanilla_hc(s)} ({v['os_high_critical']} + {v_app}){star} | "
            f"{h['size_mb']} / {v['size_mb']} | "
            f"{'yes' if h['shells'] else 'no'} / {'yes' if v['shells'] else 'no'} | "
            f"{'yes' if h['runs_as_root'] else 'no'} / {'yes' if v['runs_as_root'] else 'no'} |")
    ok = [s for s in results if s.get("status") == "ok"]
    if ok:
        h_total = sum(s["hardened"]["high_critical"] for s in ok)
        v_total = sum(effective_vanilla_hc(s) for s in ok)
        if any(s.get("vanilla_extracted_binary") for s in ok):
            lines += [
                "",
                "\\* upstream Go binary was invisible to the image scan and was scanned after "
                "extraction; its findings are included in the app count.",
            ]
        lines += [
            "",
            f"Totals over {len(ok)} image versions: hardened {h_total}, upstream {v_total} "
            f"HIGH+CRITICAL findings.",
        ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Docker and Trivy
# ---------------------------------------------------------------------------

def image_exists(tag: str) -> bool:
    return run(["docker", "image", "inspect", tag]).returncode == 0


def trivy_scan(tag: str, out_json: Path, log: Path, timeout: int) -> str:
    """Scan an image; returns a note ('' on a clean run). Raises on failure."""
    base = ["trivy", "image", "--quiet", "--scanners", "vuln", "--list-all-pkgs",
            "--format", "json", "--output", str(out_json)]
    proc = run(base + [tag], timeout=timeout, log=log)
    if proc.returncode == 0 and out_json.exists():
        return ""
    # Some upstream images ship an SBOM that crashes older Trivy releases; retry without it.
    proc = run(base + ["--skip-files", "**/*.spdx.json", tag], timeout=timeout, log=log)
    if proc.returncode == 0 and out_json.exists():
        return "scanned with --skip-files '**/*.spdx.json' (first attempt failed)"
    raise RuntimeError(f"trivy failed for {tag} (see {log})")


def trivy_meta() -> tuple[str, str]:
    """Return (Trivy version, vulnerability DB timestamp); '?' where unknown."""
    try:
        data = json.loads(run(["trivy", "--version", "--format", "json"]).stdout)
    except (OSError, json.JSONDecodeError):
        return "?", "?"
    return data.get("Version", "?"), (data.get("VulnerabilityDB") or {}).get("UpdatedAt", "?")


def export_listing(tag: str) -> tuple[str, list[str]]:
    """Create a stopped container and list its filesystem. Returns (container id, paths)."""
    cid = run(["docker", "create", tag, "placeholder-cmd"]).stdout.strip()
    if not cid:
        # Images with an ENTRYPOINT accept any argv; scratch images need one too.
        cid = run(["docker", "create", tag]).stdout.strip()
    if not cid:
        raise RuntimeError(f"docker create failed for {tag}")
    try:
        proc = subprocess.Popen(["docker", "export", cid], stdout=subprocess.PIPE)
        names: list[str] = []
        try:
            with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
                for member in tar:
                    names.append(member.name.lstrip("./"))
        except tarfile.TarError as exc:
            raise RuntimeError(f"cannot read the export of {tag}: {exc}") from exc
        finally:
            # Closing the pipe first lets an export we stopped reading exit instead of blocking.
            proc.stdout.close()
            returncode = proc.wait()
        if returncode != 0:
            raise RuntimeError(f"docker export failed for {tag}")
    except BaseException:
        run(["docker", "rm", "-f", cid])
        raise
    return cid, names


def runs_as_root(user: str) -> bool:
    """Whether a Docker ``User`` value ("name", "uid", "name:group", "uid:gid") is root."""
    return user.partition(":")[0] in ("", "0", "root")


def posture(tag: str) -> tuple[dict, str, list[str]]:
    """Facts that do not depend on a vulnerability DB. Returns (facts, container id, paths)."""
    inspect = json.loads(run(["docker", "image", "inspect", tag]).stdout)[0]
    cid, names = export_listing(tag)
    name_set = set(names)
    user = inspect["Config"].get("User") or ""
    facts = {
        "size_mb": round(inspect["Size"] / 1e6, 1),
        "user": user or "(unset = root)",
        "runs_as_root": runs_as_root(user),
        "shells": sorted(s for s in SHELLS if s in name_set),
        "package_managers": sorted(p for p in PKG_MANAGERS if p in name_set),
        "file_count": len(names),
    }
    return facts, cid, names


def extracted_go_scan(cid: str, names: list[str], wanted: list[str], workdir: Path,
                      out_json: Path, log: Path, timeout: int) -> dict | None:
    """Copy upstream binaries matching the hardened image's Go binaries and scan them alone."""
    basenames = {Path(t).name for t in wanted}
    matches = [n for n in names if Path(n).name in basenames and not n.endswith("/")]
    if not matches:
        return None
    dest = workdir / "extracted"
    dest.mkdir(parents=True, exist_ok=True)
    copied = []
    for i, name in enumerate(matches):
        target = dest / f"{i}-{Path(name).name}"
        if run(["docker", "cp", "-L", f"{cid}:/{name}", str(target)], log=log).returncode == 0 \
                and target.is_file():
            copied.append(name)
    if not copied:
        return None
    proc = run(["trivy", "rootfs", "--quiet", "--scanners", "vuln", "--format", "json",
                "--output", str(out_json), str(dest)], timeout=timeout, log=log)
    shutil.rmtree(dest, ignore_errors=True)
    if proc.returncode != 0 or not out_json.exists():
        return None
    rows = findings(json.loads(out_json.read_text()))
    return {"binaries": copied, **summarise_findings(rows)}


# ---------------------------------------------------------------------------
# Per-entry run and combined outputs
# ---------------------------------------------------------------------------

def process(entry: dict, out_dir: Path, args: argparse.Namespace, created: Path) -> dict:
    """Build, scan and summarise one version directory; writes its summary.json."""
    dest = out_dir / entry["image"] / entry["version"]
    dest.mkdir(parents=True, exist_ok=True)
    summary_path = dest / "summary.json"
    if summary_path.exists() and not args.force:
        previous = json.loads(summary_path.read_text())
        same_scanner = previous.get("scanner") == args.scanner
        if (previous.get("status") == "ok" and same_scanner) or args.no_retry:
            return previous
        # A summary from another Trivy version or database is not comparable: scan again.

    log = dest / "build.log"
    summary: dict = {k: entry[k] for k in ("image", "branch", "version", "tag", "vanilla_tag")}
    summary["upstream_ref"] = vanilla_base_ref(entry["dir"], entry["version"])
    summary["scanned_at"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    summary["scanner"] = args.scanner
    summary["notes"] = []

    try:
        for target, tag in (("build", entry["tag"]), ("build-vanilla", entry["vanilla_tag"])):
            existed = image_exists(tag)
            upstream_existed = True
            if target == "build-vanilla" and summary["upstream_ref"]:
                upstream_existed = image_exists(summary["upstream_ref"])
            if not args.no_build:
                proc = run(["make", "-C", str(entry["dir"]), target], timeout=args.build_timeout,
                           log=log)
                if proc.returncode != 0:
                    raise RuntimeError(f"make {target} failed (see {log})")
            if not image_exists(tag):
                raise RuntimeError(f"image {tag} not present")
            with created.open("a") as fh:
                if not existed:
                    fh.write(tag + "\n")
                if not upstream_existed and summary["upstream_ref"]:
                    fh.write(summary["upstream_ref"] + "\n")

        reports = {}
        for side, tag in (("hardened", entry["tag"]), ("vanilla", entry["vanilla_tag"])):
            out_json = dest / f"{side}.trivy.json"
            note = trivy_scan(tag, out_json, log, args.scan_timeout)
            if note:
                summary["notes"].append(f"{side}: {note}")
            reports[side] = json.loads(out_json.read_text())
            rows = findings(reports[side])
            facts, cid, names = posture(tag)
            try:
                summary[side] = {
                    **summarise_findings(rows),
                    "os_packages": os_package_count(reports[side]),
                    "go_binaries_analysed": len(go_binary_targets(reports[side])),
                    **facts,
                }
                if side == "vanilla":
                    hardened_go = go_binary_targets(reports["hardened"])
                    if hardened_go and not go_binary_targets(reports["vanilla"]):
                        with tempfile.TemporaryDirectory(dir=dest) as tmp:
                            extra = extracted_go_scan(cid, names, hardened_go, Path(tmp),
                                                      dest / "vanilla.extracted-binary.trivy.json",
                                                      log, args.scan_timeout)
                        if extra:
                            summary["vanilla_extracted_binary"] = extra
                            summary["notes"].append(
                                "vanilla: Go binary not analysed in the image scan; scanned the "
                                "extracted binary separately")
            finally:
                run(["docker", "rm", "-f", cid])
        summary["hardened_os"] = (reports["hardened"].get("Metadata") or {}).get("OS") or {}
        summary["vanilla_os"] = (reports["vanilla"].get("Metadata") or {}).get("OS") or {}
        summary["status"] = "ok"
    except (RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        summary["status"] = "failed"
        summary["error"] = str(exc)

    summary_path.write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def load_summaries(out_dir: Path) -> list[dict]:
    """Read every ``<out>/<image>/<version>/summary.json``."""
    return [json.loads(path.read_text()) for path in sorted(out_dir.glob("*/*/summary.json"))]


def merge_results(results: list[dict], on_disk: list[dict]) -> list[dict]:
    """Add summaries from earlier runs to this run's results and sort by image, version."""
    seen = {(s["image"], s["version"]) for s in results}
    merged = results + [s for s in on_disk if (s["image"], s["version"]) not in seen]
    merged.sort(key=lambda s: (s["image"], version_key(s["version"])))
    return merged


def scanners_of(results: list[dict], fallback: dict | None = None) -> list[dict]:
    """Distinct scanner records (Trivy version + database date) behind the ok results."""
    seen: list[dict] = []
    for summary in results:
        if summary.get("status") != "ok":
            continue
        scanner = summary.get("scanner") or fallback or {"trivy_version": "?", "db_updated": "?"}
        if scanner not in seen:
            seen.append(scanner)
    return seen


def write_outputs(out_dir: Path, results: list[dict], fallback: dict | None = None) -> bool:
    """Write results.json and table.md. Returns False when the results mix scanners."""
    scanners = scanners_of(results, fallback)
    uniform = len(scanners) <= 1
    if uniform:
        scanner = scanners[0] if scanners else (fallback or {"trivy_version": "?",
                                                              "db_updated": "?"})
        version, db_updated = scanner["trivy_version"], scanner["db_updated"]
    else:
        version = "MIXED (" + ", ".join(sorted({s["trivy_version"] for s in scanners})) + ")"
        db_updated = "MIXED (" + ", ".join(sorted({str(s["db_updated"]) for s in scanners})) + ")"
        print("WARNING: summaries come from different scanner versions or databases; "
              "the totals are not comparable. Re-run without --markdown-only or with --force.",
              file=sys.stderr)
    (out_dir / "results.json").write_text(json.dumps(
        {"trivy_version": version, "db_updated": db_updated, "results": results},
        indent=2) + "\n")
    (out_dir / "table.md").write_text(render_table(results, version, db_updated))
    print(f"wrote {out_dir / 'table.md'}")
    return uniform


def recorded_scanner(out_dir: Path) -> dict | None:
    """Scanner recorded by an earlier results.json, for summaries written before the
    per-summary ``scanner`` field existed."""
    try:
        previous = json.loads((out_dir / "results.json").read_text())
        return {"trivy_version": previous["trivy_version"], "db_updated": previous["db_updated"]}
    except (OSError, json.JSONDecodeError, KeyError):
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--images-dir", type=Path, default=DEFAULT_IMAGES_DIR,
                        help="directory holding <name>/<branch>/ (default: <repo>/images)")
    parser.add_argument("--out", type=Path, help="output directory (required unless --list)")
    parser.add_argument("--images", help="comma-separated image names (default: all)")
    parser.add_argument("--all-branches", action="store_true",
                        help="scan every version directory, not only the newest per image")
    parser.add_argument("--no-build", action="store_true", help="scan existing local tags only")
    parser.add_argument("--force", action="store_true", help="redo entries that have a summary")
    parser.add_argument("--no-retry", action="store_true",
                        help="do not retry entries whose previous run failed")
    parser.add_argument("--cleanup", action="store_true",
                        help="remove images created by this run when finished")
    parser.add_argument("--list", action="store_true", help="list selected entries and exit")
    parser.add_argument("--markdown-only", action="store_true",
                        help="re-render table.md and results.json from the summary.json files "
                             "in --out; no build, no scan, no docker")
    parser.add_argument("--build-timeout", type=int, default=3 * 3600)
    parser.add_argument("--scan-timeout", type=int, default=1800)
    args = parser.parse_args(argv)

    if args.markdown_only:
        if args.out is None or not args.out.is_dir():
            parser.error("--markdown-only needs --out pointing at an existing output directory")
        results = merge_results([], load_summaries(args.out))
        if not results:
            # A published results.json without the per-image summary files next to it.
            try:
                results = json.loads((args.out / "results.json").read_text())["results"]
            except (OSError, json.JSONDecodeError, KeyError):
                results = []
        if not results:
            parser.error(f"no summary.json files and no results in {args.out / 'results.json'}")
        return 0 if write_outputs(args.out, results, recorded_scanner(args.out)) else 1

    only = set(args.images.split(",")) if args.images else None
    entries = discover(args.images_dir, only, args.all_branches)
    if args.list:
        for e in entries:
            print(f"{e['image']:20} {e['branch']:8} {e['tag']}  vs  {e['vanilla_tag']}")
        return 0
    if args.out is None:
        parser.error("--out is required")

    args.out.mkdir(parents=True, exist_ok=True)
    created = args.out / "created-images.txt"
    version, db_updated = trivy_meta()
    args.scanner = {"trivy_version": version, "db_updated": db_updated}
    results = []
    for entry in entries:
        print(f"[{dt.datetime.now():%H:%M:%S}] {entry['image']} {entry['version']} ...", flush=True)
        summary = process(entry, args.out, args, created)
        if summary.get("status") == "ok":
            print(f"    hardened H/C={summary['hardened']['high_critical']}  "
                  f"upstream H/C={effective_vanilla_hc(summary)}", flush=True)
        else:
            print(f"    FAILED: {summary.get('error')}", flush=True)
        results.append(summary)

    # Merge with summaries from earlier runs so the table always covers everything on disk.
    results = merge_results(results, load_summaries(args.out))
    uniform = write_outputs(args.out, results, args.scanner)

    if args.cleanup and created.exists():
        for tag in dict.fromkeys(created.read_text().split()):
            run(["docker", "rmi", tag])
    return 0 if uniform and all(s.get("status") == "ok" for s in results) else 1


if __name__ == "__main__":
    sys.exit(main())
