#!/usr/bin/env python3
"""Summarise a ``tools/cve_compare.py`` run for the README and the wiki.

Reads ``<out>/results.json`` (written by ``cve_compare.py``) and prints Markdown:

* headline statistics over every scanned version directory;
* a compact table with one row per image (its newest scanned version);
* a posture table (shell, package manager, user, size) aggregated over all versions.

Nothing is measured here: every number is derived from the JSON, so the output can be
regenerated at any time with::

    python3 tools/results_summary.py --out <dir used for cve_compare.py>
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from catalog import version_key


def upstream_hc(entry: dict) -> int:
    """Upstream HIGH+CRITICAL findings, including a separately scanned Go binary."""
    extra = entry.get("vanilla_extracted_binary") or {}
    return entry["vanilla"]["high_critical"] + extra.get("high_critical", 0)


def upstream_app_hc(entry: dict) -> int:
    extra = entry.get("vanilla_extracted_binary") or {}
    return entry["vanilla"]["lang_high_critical"] + extra.get("high_critical", 0)


def pct(part: int, whole: int) -> str:
    return "n/a" if whole == 0 else f"{100 * part / whole:.0f}%"


def delta(hardened: int, upstream: int) -> str:
    if upstream == 0:
        return "0" if hardened == 0 else f"+{hardened}"
    if hardened == upstream:
        return "same"
    change = 100 * (hardened - upstream) / upstream
    return f"{change:+.0f}%"


def headline(ok: list[dict]) -> list[str]:
    hardened = sum(e["hardened"]["high_critical"] for e in ok)
    upstream = sum(upstream_hc(e) for e in ok)
    h_os = sum(e["hardened"]["os_high_critical"] for e in ok)
    u_os = sum(e["vanilla"]["os_high_critical"] for e in ok)
    h_ids = sum(e["hardened"]["unique_high_critical_ids"] for e in ok)
    u_ids = sum(e["vanilla"]["unique_high_critical_ids"] for e in ok)
    better = sum(e["hardened"]["high_critical"] < upstream_hc(e) for e in ok)
    equal = sum(e["hardened"]["high_critical"] == upstream_hc(e) for e in ok)
    worse = len(ok) - better - equal
    images = len({e["image"] for e in ok})
    return [
        f"- Scope: {len(ok)} version directories of {images} images.",
        f"- HIGH+CRITICAL findings: hardened **{hardened:,}**, upstream **{upstream:,}** "
        f"({delta(hardened, upstream)}).",
        f"- Of which OS-package findings: hardened {h_os:,}, upstream {u_os:,} "
        f"({delta(h_os, u_os)}); application findings: hardened {hardened - h_os:,}, "
        f"upstream {upstream - u_os:,} ({delta(hardened - h_os, upstream - u_os)}).",
        f"- Unique vulnerability ids, summed per image version: hardened {h_ids:,}, "
        f"upstream {u_ids:,} ({delta(h_ids, u_ids)}).",
        f"- Per version directory: hardened has fewer findings in **{better}**, the same number "
        f"in **{equal}**, more in **{worse}**.",
    ]


def posture(ok: list[dict]) -> list[str]:
    n = len(ok)

    def count(side: str, predicate) -> int:
        return sum(bool(predicate(e[side])) for e in ok)

    rows = [
        ("Runs as a non-root user", lambda s: not s["runs_as_root"]),
        ("No shell in the image", lambda s: not s["shells"]),
        ("No package manager in the image", lambda s: not s["package_managers"]),
        ("No HIGH+CRITICAL OS-package finding reported", lambda s: s["os_high_critical"] == 0),
    ]
    lines = [f"| Property | Hardened (of {n}) | Upstream (of {n}) |", "|---|---|---|"]
    for label, predicate in rows:
        lines.append(f"| {label} | {count('hardened', predicate)} | "
                     f"{count('vanilla', predicate)} |")
    blind_h = sum(e["hardened"].get("os_packages", 1) == 0 for e in ok)
    blind_u = sum(e["vanilla"].get("os_packages", 1) == 0 for e in ok)
    smaller = sum(e["hardened"]["size_mb"] < e["vanilla"]["size_mb"] for e in ok)
    lines.append(f"| ...of which the scanner found no OS package database at all | {blind_h} | "
                 f"{blind_u} |")
    lines.append(f"| Image is smaller than the other side | {smaller} | {n - smaller} |")
    return lines


def newest_per_image(ok: list[dict]) -> list[dict]:
    newest: dict[str, dict] = {}
    for entry in ok:
        current = newest.get(entry["image"])
        if current is None or version_key(entry["version"]) > version_key(current["version"]):
            newest[entry["image"]] = entry
    return [newest[name] for name in sorted(newest)]


def yes_no(flag: object) -> str:
    return "yes" if flag else "no"


def compact_table(entries: list[dict]) -> list[str]:
    lines = [
        "| Image | Version | Upstream image | Hardened (OS + app) | Upstream (OS + app) | Change | "
        "Shell h / u | Root h / u | Size MB h / u |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for e in entries:
        h, u = e["hardened"], e["vanilla"]
        lines.append(
            f"| {e['image']} | {e['version']} | `{e.get('upstream_ref') or ''}` | "
            f"{h['high_critical']} ({h['os_high_critical']} + {h['lang_high_critical']}) | "
            f"{upstream_hc(e)} ({u['os_high_critical']} + {upstream_app_hc(e)}) | "
            f"{delta(h['high_critical'], upstream_hc(e))} | "
            f"{yes_no(h['shells'])} / {yes_no(u['shells'])} | "
            f"{yes_no(h['runs_as_root'])} / {yes_no(u['runs_as_root'])} | "
            f"{h['size_mb']:.0f} / {u['size_mb']:.0f} |")
    return lines


def render(data: dict, all_versions: bool) -> str:
    results = data["results"]
    ok = [e for e in results if e.get("status") == "ok"]
    failed = [e for e in results if e.get("status") != "ok"]
    scanned = sorted(e["scanned_at"][:10] for e in ok)
    out = [
        f"Scanner: Trivy {data.get('trivy_version', '?')}, vulnerability database updated "
        f"{str(data.get('db_updated', '?'))[:10]}; images scanned "
        f"{scanned[0] if scanned else '?'}"
        + (f" to {scanned[-1]}" if scanned and scanned[-1] != scanned[0] else "") + ". "
        "A finding is one vulnerability id on one package in one scanned file (a module "
        "built into two binaries counts twice); counts are severity HIGH or CRITICAL.",
        "",
    ]
    out += headline(ok) + [""]
    out += posture(ok) + [""]
    entries = sorted(ok, key=lambda e: (e["image"], version_key(e["version"]))) if all_versions \
        else newest_per_image(ok)
    out += compact_table(entries)
    if failed:
        out += ["", "Not scanned: " + ", ".join(f"{e['image']} {e['version']}" for e in failed)]
    return "\n".join(out) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True,
                        help="directory holding results.json from cve_compare.py")
    parser.add_argument("--all-versions", action="store_true",
                        help="one table row per version directory instead of per image")
    args = parser.parse_args()
    path = args.out / "results.json"
    if not path.is_file():
        print(f"{path} not found; run tools/cve_compare.py first", file=sys.stderr)
        return 2
    sys.stdout.write(render(json.loads(path.read_text()), args.all_versions))
    return 0


if __name__ == "__main__":
    sys.exit(main())
