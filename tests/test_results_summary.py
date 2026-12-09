"""Unit tests for tools/results_summary.py (pure functions; no docker, no network)."""

from __future__ import annotations

import json

import results_summary
from helpers import FIXTURES


def _entry(image, version, hardened, upstream, *, h_os=0, u_os=0, shells=(), root=False,
           extra=None):
    def side(total, os_count, shell_list, as_root, size):
        return {"high_critical": total, "os_high_critical": os_count,
                "lang_high_critical": total - os_count, "unique_high_critical_ids": total,
                "shells": list(shell_list), "package_managers": list(shell_list),
                "runs_as_root": as_root, "size_mb": size}
    entry = {"image": image, "version": version, "status": "ok",
             "scanned_at": "2026-12-08T00:00:00Z", "upstream_ref": f"{image}:{version}",
             "hardened": side(hardened, h_os, (), False, 10.0),
             "vanilla": side(upstream, u_os, shells, root, 20.0)}
    if extra is not None:
        entry["vanilla_extracted_binary"] = {"high_critical": extra}
    return entry


def test_delta_formats():
    assert results_summary.delta(5, 10) == "-50%"
    assert results_summary.delta(15, 10) == "+50%"
    assert results_summary.delta(7, 7) == "same"
    assert results_summary.delta(0, 0) == "0"
    assert results_summary.delta(3, 0) == "+3"


def test_upstream_count_includes_the_extracted_binary():
    entry = _entry("demo", "1.0", 4, 2, extra=6)
    assert results_summary.upstream_hc(entry) == 8
    assert results_summary.upstream_app_hc(entry) == 8


def test_newest_per_image_uses_version_order():
    entries = [_entry("demo", "1.9.0", 1, 1), _entry("demo", "1.10.0", 2, 2),
               _entry("other", "3.5.4", 3, 3)]
    newest = results_summary.newest_per_image(entries)
    assert [(e["image"], e["version"]) for e in newest] == [("demo", "1.10.0"), ("other", "3.5.4")]


def test_render_counts_better_equal_worse_and_posture():
    data = {"trivy_version": "0.77.0", "db_updated": "2026-12-08T19:09:48Z", "results": [
        _entry("a", "1.0", 2, 10, u_os=8, shells=("bin/sh",), root=True),
        _entry("b", "1.0", 5, 5),
        _entry("c", "1.0", 9, 3, h_os=9),
        {"image": "d", "version": "1.0", "status": "failed", "error": "boom"},
    ]}
    text = results_summary.render(data, all_versions=False)
    assert "3 version directories of 3 images" in text
    assert "hardened **16**, upstream **18** (-11%)" in text
    assert "fewer findings in **1**, the same number in **1**, more in **1**" in text
    assert "| Runs as a non-root user | 3 | 2 |" in text
    assert "| No shell in the image | 3 | 2 |" in text
    assert "Not scanned: d 1.0" in text


def test_render_on_recorded_fixture_summaries():
    out = FIXTURES / "cve_compare" / "out"
    results = [json.loads(p.read_text()) for p in sorted(out.glob("*/*/summary.json"))]
    text = results_summary.render({"trivy_version": "x", "db_updated": "y", "results": results},
                                  all_versions=True)
    assert "| haproxy | 3.2.5 |" in text
    assert "Not scanned: blackbox-exporter 0.28.0" in text
