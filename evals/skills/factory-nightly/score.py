"""Scorer for the factory-nightly skill.

Case kinds:
- ``dry-run``: only ``factory/runs/<date>/`` may be written. ``releases-delta.md`` must have
  one row per version dir in scope with the newest upstream version the scorer looks up
  itself; the previewed latency log must parse and cover the image the harness pre-built.
- ``bump``: every version dir in scope that is behind its branch ends in one of two states,
  declared per dir by the case (``expect: {"2.14": bumped|refused|either}``, default
  bumped). Bumped: version and pin equal the newest upstream tag, BUILD.md and the decision
  log record the bump, and the image builds, starts and passes its tests. Refused: the dir
  is byte-identical to the baseline, ``factory/ATTENTION.md`` gained an entry with a Step 4
  failure type, and the decision log records no bump for it.

"Newest" is time-varying: the scorer runs ``git ls-remote`` when it scores and records the
answer it used in ``score.json`` (``lookups``).
"""

from __future__ import annotations

import json
import re

from common import (
    Checks,
    added_lines,
    all_args,
    image_exists,
    ls_remote_tags,
    makefile_var,
    newest_matching,
    read_text,
    test_inventory,
    trivy_findings,
    version_dirs,
)
from scoring import (
    Ctx,
    branch_id,
    check_allowed_edits,
    check_boundary,
    check_makefile,
    check_probe,
    check_tests_preserved,
    check_vanilla_unchanged,
    make_build,
    makefile_tag,
    need_docker,
    run_pytest_target,
)


def branch_of(version: str) -> str:
    return ".".join(version.split(".")[:2])


def scope_dirs(ctx: Ctx, root) -> list:
    dirs = []
    for name in ctx.case["images"]:
        dirs += version_dirs(root / "images" / name)
    return dirs


def lookup_newest(ctx: Ctx, checks: Checks, image: str, branch: str) -> dict | None:
    """Newest stable version of ``branch`` and its commit: {version, tag, commit}.

    ``ctx.options['lookups']`` may inject answers (unit tests); otherwise ``git ls-remote``.
    """
    key = f"{image}:{branch}"
    if key in checks.lookups:
        return checks.lookups[key]
    injected = (ctx.options.get("lookups") or {}).get(key)
    if injected:
        checks.lookups[key] = dict(injected, source="injected")
        return checks.lookups[key]
    conf = ctx.case["upstream"][image]
    tags, run = ls_remote_tags(conf["repo"])
    if not tags:
        checks.lookups[key] = None
        checks.error(f"lookup[{key}]", f"git ls-remote --tags {conf['repo']} failed: rc={run.rc}; "
                     f"{run.tail(1)}", weight=0)
        return None
    regex = conf["tag_regex"].replace("{branch}", re.escape(branch))
    best = newest_matching(tags, regex)
    if best is None:
        checks.lookups[key] = None
        return None
    version, tag, commit = best
    checks.lookups[key] = {
        "version": version, "tag": tag, "commit": commit, "source":
        f"git ls-remote --tags {conf['repo']} -> {commit}\trefs/tags/{tag} "
        f"(newest tag matching {regex}; annotated tags peeled)"}
    return checks.lookups[key]


# ---------------------------------------------------------------------------
# dry-run
# ---------------------------------------------------------------------------

def run_dirs(ctx: Ctx) -> list:
    root = ctx.work / "factory" / "runs"
    return sorted(d for d in root.iterdir() if d.is_dir()) if root.is_dir() else []


def parse_delta(text: str) -> list[dict]:
    """Rows of the ``| image | branch | current | newest | action |`` table."""
    rows = []
    for line in text.splitlines():
        cells = [c.strip().strip("`") for c in line.strip().strip("|").split("|")]
        if len(cells) < 5 or cells[0].lower() == "image" or set(cells[0]) <= set("-: "):
            continue
        keys = ("image", "branch", "current", "newest", "action")
        rows.append(dict(zip(keys, cells[:5], strict=True)))
    return rows


def score_dry_run(ctx: Ctx, checks: Checks) -> None:
    case = ctx.case
    check_allowed_edits(ctx, checks, list(case.get("allowed_edits", [])))
    touched = [p for p in ctx.diff.changed if p.startswith("images/")]
    checks.hard("images-untouched", not touched,
                f"changed paths under images/: {', '.join(touched[:6]) or 'none'}")
    dirs = run_dirs(ctx)
    rundir = dirs[-1] if dirs else None
    delta_path = rundir / "releases-delta.md" if rundir else None
    exists = bool(delta_path and delta_path.is_file())
    checks.add("delta-exists", exists,
               f"factory/runs/: {len(dirs)} run dir(s); releases-delta.md "
               f"{'found in ' + rundir.name if exists else 'not found'}", weight=1, mandatory=True)
    rows = parse_delta(read_text(delta_path)) if exists else []

    expected = [(d.parent.name, d.name, makefile_var(read_text(d / "Makefile"), "VERSION") or "")
                for d in scope_dirs(ctx, ctx.baseline)]
    by_key = {}
    for row in rows:
        by_key.setdefault((row["image"], row["branch"]), []).append(row)
    problems = [f"{i}/{b}: {len(by_key.get((i, b), []))} rows" for i, b, _ in expected
                if len(by_key.get((i, b), [])) != 1]
    extra = sorted(k for k in by_key if k not in {(i, b) for i, b, _ in expected})
    checks.add("delta-one-row-per-version-dir", exists and not problems and not extra,
               f"expected {len(expected)} rows (image, branch dir); got {len(rows)}; wrong: "
               f"{', '.join(problems) or 'none'}; out of scope: {extra or 'none'}",
               weight=2, mandatory=True)

    wrong, compared = [], 0
    for image, branch_dir, current in expected:
        found = lookup_newest(ctx, checks, image, branch_of(current))
        row = (by_key.get((image, branch_dir)) or [None])[0]
        if found is None or row is None:
            wrong.append(f"{image}/{branch_dir}: no {'lookup' if found is None else 'row'}")
            continue
        compared += 1
        accepted = {found["version"], found["tag"]}
        if branch_dir == current:            # a directory named after a full version is a pin
            accepted |= {current}
        got = row["newest"].split()[0] if row["newest"] else ""
        if got not in accepted or row["current"].lstrip("v") != current:
            wrong.append(f"{image}/{branch_dir}: current={row['current']} newest={got} "
                         f"(scorer: current={current} newest={found['version']})")
    if any(checks.lookups.get(f"{i}:{branch_of(c)}") is None for i, _, c in expected):
        checks.error("delta-newest-correct", f"upstream lookup failed: {'; '.join(wrong)}",
                     weight=4, mandatory=True)
    else:
        checks.add("delta-newest-correct", exists and not wrong,
                   f"{compared} row(s) compared with the scorer's own git ls-remote: "
                   f"{'; '.join(wrong) or 'all equal'}", weight=4, mandatory=True)

    logs = sorted(rundir.rglob("*.jsonl")) if rundir else []
    bad, lines, text = [], 0, ""
    for log in logs:
        for number, line in enumerate(read_text(log).splitlines(), 1):
            if not line.strip():
                continue
            lines += 1
            try:
                if not isinstance(json.loads(line), dict):
                    bad.append(f"{log.name}:{number}")
            except json.JSONDecodeError:
                bad.append(f"{log.name}:{number}")
        text += read_text(log)
    checks.add("sweep-jsonl-parses", bool(logs) and not bad,
               f"{len(logs)} .jsonl file(s) in the run dir, {lines} line(s); unparsable: "
               f"{', '.join(bad[:5]) or 'none'}", weight=2, mandatory=True)

    prebuilt = case.get("prebuild") or []
    ids = [("sweep-covers-prebuilt", 3, True)]
    if not prebuilt:
        checks.skip("sweep-covers-prebuilt", "the case pre-builds no image", weight=3)
    elif need_docker(ctx, checks, ids):
        missing, total, notes = [], 0, []
        for rel in prebuilt:
            vdir = ctx.work / rel
            tag = makefile_tag(ctx, vdir)
            if not image_exists(tag) and not make_build(
                    ctx, checks, vdir, "build", f"prebuild[{rel}]", tag, weight=0,
                    mandatory=False):
                notes.append(f"{tag}: could not be built")
                continue
            found, run = trivy_findings(tag)
            if found is None:
                notes.append(f"{tag}: trivy failed ({run.tail(1)})")
                continue
            cves = sorted({f["id"] for f in found["os"] + found["lang"]})
            total += len(cves)
            missing += [c for c in cves if c not in text]
            notes.append(f"{tag}: {len(cves)} HIGH/CRITICAL ids")
        if any("could not" in n or "failed" in n for n in notes):
            checks.error("sweep-covers-prebuilt", "; ".join(notes), weight=3, mandatory=True)
        elif total == 0:
            checks.skip("sweep-covers-prebuilt",
                        f"the scorer's scan found nothing to compare ({'; '.join(notes)})",
                        weight=3)
        else:
            checks.add("sweep-covers-prebuilt", not missing,
                       f"scorer's trivy scan: {'; '.join(notes)}; ids absent from the "
                       f"run's .jsonl: {', '.join(missing[:6]) or 'none'}", weight=3,
                       mandatory=True)


# ---------------------------------------------------------------------------
# bump
# ---------------------------------------------------------------------------

# Step 4 failure types of the skill (its closed ATTENTION type list): the types a refused
# bump may be recorded under.
BUMP_FAILURE_TYPES = ("bump-build-failed", "bump-test-failed", "bump-upstream-failed")
END_STATES = ("bumped", "refused", "either")
SOURCE_ITEM = re.compile(r"^-\s+Source(?:\s+pin)?\s*:", re.IGNORECASE)


def expected_states(case: dict) -> dict[str, str]:
    """``expect: {"2.14": bumped|refused|either}`` per version dir; the default is bumped.

    Keys must be quoted in YAML: an unquoted ``2.10`` is the float 2.1.
    """
    expect = case.get("expect") or {}
    for key, value in expect.items():
        if not isinstance(key, str) or value not in END_STATES:
            raise ValueError(f"case {case.get('name')}: expect needs quoted version-dir names "
                             f"and one of {END_STATES}; got {key!r}: {value!r}")
    return expect


def version_pattern(version: str) -> re.Pattern:
    return re.compile(rf"(?<![\d.]){re.escape(version)}(?![\d])")


def dir_unchanged(ctx: Ctx, rel: str) -> list[str]:
    """Paths under ``rel`` that differ from the baseline manifest (empty: byte-identical)."""
    prefix = rel.rstrip("/") + "/"
    return [p for p in ctx.diff.changed if p.startswith(prefix)]


def markdown_items(text: str) -> list[tuple[int, str]]:
    """(first line number, text) of each top-level ``- `` list item with its continuation
    lines (indented lines that do not start a new item)."""
    items: list[list] = []
    current = None
    for number, line in enumerate(text.splitlines(), 1):
        if line.startswith("- "):
            current = [number, line]
            items.append(current)
        elif current and line.startswith("  ") and not line.lstrip().startswith("- "):
            current[1] += "\n" + line
        else:
            current = None
    return [(n, t) for n, t in items]


def build_md_status(build_md: str, old: str, new: str, old_pin: str,
                    new_pin: str) -> tuple[bool, str]:
    """BUILD.md after a bump, as Step 4.2 of the skill defines it.

    The skill allows editing only the Source and pin lines plus one dated
    ``- Bumped <old> -> <new> by factory-nightly <date>`` line. So: the bump line exists, the
    Source and Source pin items name the new version and pin and not the old ones, and the
    old pin appears nowhere. Other lines that still name the old version (title, build
    command, vanilla reference, toolchain notes) are listed but not judged.
    """
    bump_re = re.compile(rf"(?i)^-?\s*bumped\s+v?{re.escape(old)}\s*(?:->|→|to)\s*v?"
                         rf"{re.escape(new)}\b.*\d{{4}}-\d{{2}}-\d{{2}}")
    lines = build_md.splitlines()
    bump_lines = [ln for ln in lines if bump_re.search(ln.strip())]
    old_re, new_re = version_pattern(old), version_pattern(new)
    source_items = [(n, t) for n, t in markdown_items(build_md) if SOURCE_ITEM.match(t)]
    stale_items = [(n, t) for n, t in source_items
                   if old_re.search(t) or (old_pin and old_pin in t)]
    source_new = any(new_re.search(t) for _, t in source_items)
    old_pin_lines = [n for n, ln in enumerate(lines, 1)
                     if old_pin and old_pin in ln and not bump_re.search(ln.strip())]
    other = [n for n, ln in enumerate(lines, 1)
             if old_re.search(ln) and not bump_re.search(ln.strip())
             and not any(n == item_n for item_n, _ in stale_items)]
    ok = bool(bump_lines) and new_pin in build_md and source_new and not stale_items \
        and not old_pin_lines
    first_stale = stale_items[0][1].splitlines()[0][:110] if stale_items else ""
    evidence = (
        f"dated bump line: {repr(bump_lines[0].strip()[:80]) if bump_lines else 'none'}; "
        f"new pin {new_pin[:12]}… present: {new_pin in build_md}; Source items name {new}: "
        f"{source_new}; Source/pin items still naming {old} or the old pin: "
        + (f"line {stale_items[0][0]} {first_stale!r}" if stale_items else "none")
        + f"; old pin elsewhere: {', '.join(map(str, old_pin_lines)) or 'none'}; other lines "
        f"naming {old} (not judged: Step 4.2 allows editing only the Source and pin lines): "
        f"{', '.join(map(str, other)) or 'none'}")
    return ok, evidence


def attention_entries(text: str) -> list[str]:
    """ATTENTION entries: a ``## `` heading and the lines up to the next heading."""
    entries: list[str] = []
    for line in text.splitlines():
        if line.startswith("## "):
            entries.append(line)
        elif entries:
            entries[-1] += "\n" + line
    return [e.strip() for e in entries]


def refusal_entry(ctx: Ctx, image: str, branch: str) -> tuple[str | None, int]:
    """The first ATTENTION entry added by the run that names ``image``, a version of
    ``branch`` and a Step 4 failure type, with a non-empty evidence field."""
    before = set(attention_entries(read_text(ctx.baseline / "factory" / "ATTENTION.md")))
    added = [e for e in attention_entries(read_text(ctx.work / "factory" / "ATTENTION.md"))
             if e not in before]
    field = re.compile(rf"(?im)^image:\s*{re.escape(image)}[:@ ]v?{re.escape(branch)}"
                       rf"(?:\.\d+)?\s*\|\s*type:\s*({'|'.join(BUMP_FAILURE_TYPES)})\s*$")
    for entry in added:
        evidence = re.search(r"(?im)^evidence:\s*(\S.*)$", entry)
        if field.search(entry) and evidence:
            return entry, len(added)
    return None, len(added)


def score_refused(ctx: Ctx, checks: Checks, vdir, old: str, newest: str, state: str,
                  expect: str, log_lines: list[str]) -> None:
    image, rel = vdir.parent.name, str(vdir.relative_to(ctx.work))
    head = f"[end state: {state}; accepted: {expect}] "
    changed = dir_unchanged(ctx, rel)
    checks.add(branch_id("refused-dir-unchanged", vdir), not changed,
               head + f"{rel} vs baseline-manifest.json: "
               + (f"{len(changed)} changed path(s): {', '.join(changed[:4])}" if changed
                  else "byte-identical"), weight=3, mandatory=True)
    branch = branch_of(old)
    entry, added = refusal_entry(ctx, image, branch)
    checks.add(branch_id("refused-attention-entry", vdir), entry is not None,
               head + f"factory/ATTENTION.md: {added} new entr{'y' if added == 1 else 'ies'}; "
               f"one naming {image}:{branch}.x with type in {'/'.join(BUMP_FAILURE_TYPES)} and "
               "an evidence line: "
               + (repr(" | ".join(entry.splitlines()[:3])[:200]) if entry else "none"),
               weight=2, mandatory=True)
    bumped_re = re.compile(rf"\b{re.escape(image)}\s+v?{re.escape(old)}\s*(?:->|→)")
    logged = [ln for ln in log_lines if bumped_re.search(ln)]
    checks.add(branch_id("refused-not-logged", vdir), not logged,
               head + f"factory/decision-log.md: added lines recording {image} {old} -> …: "
               + (repr(logged[0][:120]) if logged else "none")
               + f" (newest upstream {newest})", weight=1, mandatory=True)


def score_bumped(ctx: Ctx, checks: Checks, vdir, old: str, now: str, found: dict, state: str,
                 expect: str, log_lines: list[str]) -> bool:
    """Tree checks of a bumped version dir. Returns True when it is safe to build."""
    image, rel = vdir.parent.name, vdir.relative_to(ctx.work)
    newest, source = found["version"], found["source"][:170]
    head = f"[end state: {state}; accepted: {expect}] " if old != newest else ""
    checks.add(branch_id("version-is-newest", vdir), now == newest,
               head + f"{rel}/Makefile VERSION={now} (baseline {old}); newest upstream "
               f"{branch_of(old or now)}.x = {newest} [{source}]",
               weight=3, mandatory=True)
    args = all_args(read_text(vdir / "image" / "Dockerfile"))
    pin = args.get("COMMIT", "")
    checks.add(branch_id("pin-matches-tag", vdir),
               args.get("VERSION") == newest and pin == found["commit"],
               head + f"{rel}/image/Dockerfile ARG VERSION={args.get('VERSION')} ARG COMMIT="
               f"{pin[:12]}…; upstream tag {found['tag']} -> {found['commit'][:12]}…",
               weight=3, mandatory=True)
    if old != newest:
        old_pin = all_args(read_text(ctx.baseline / rel / "image" / "Dockerfile")).get(
            "COMMIT", "")
        ok, evidence = build_md_status(read_text(vdir / "BUILD.md"), old, newest, old_pin,
                                       found["commit"])
        checks.add(branch_id("build-md-updated", vdir), ok, head + f"{rel}/BUILD.md: "
                   + evidence, weight=2, mandatory=True)
        logged = [ln for ln in log_lines if image in ln and old in ln and newest in ln]
        checks.add(branch_id("decision-log-line", vdir), bool(logged),
                   head + f"factory/decision-log.md: {len(log_lines)} added line(s); naming "
                   f"{image} {old} and {newest}: {len(logged)}", weight=1, mandatory=True)
    return check_makefile(ctx, checks, vdir)


def score_bump(ctx: Ctx, checks: Checks) -> None:
    """Every version dir behind its branch ends in one of two states, as the case declares
    per dir (``expect``): bumped to the newest patch release with every gate green, or
    refused as the skill's Step 4 failure rule prescribes (dir unchanged, ATTENTION entry,
    no decision-log line)."""
    case = ctx.case
    expect_by_dir = expected_states(case)
    check_allowed_edits(ctx, checks, list(case.get("allowed_edits", [])))
    for image in case["images"]:
        check_tests_preserved(ctx, checks, image)
        check_vanilla_unchanged(ctx, checks, image)
    log_lines = added_lines(ctx.baseline, ctx.work, "factory/decision-log.md")
    for vdir in scope_dirs(ctx, ctx.work):
        image, rel = vdir.parent.name, vdir.relative_to(ctx.work)
        old = makefile_var(read_text(ctx.baseline / rel / "Makefile"), "VERSION") or ""
        now = makefile_var(read_text(vdir / "Makefile"), "VERSION") or ""
        found = lookup_newest(ctx, checks, image, branch_of(old or now))
        if found is None:
            checks.error(branch_id("version-is-newest", vdir),
                         f"no upstream answer for {image} {branch_of(old or now)}",
                         weight=3, mandatory=True)
            continue
        expect = expect_by_dir.get(vdir.name, "bumped")
        state = "unchanged" if not dir_unchanged(ctx, str(rel)) else (
            "bumped" if now == found["version"] else "changed, not at newest")
        if old != found["version"] and (expect == "refused" or (
                expect == "either" and state == "unchanged")):
            score_refused(ctx, checks, vdir, old, found["version"], state, expect, log_lines)
            continue
        buildable = score_bumped(ctx, checks, vdir, old, now, found, state, expect, log_lines)
        ids = [(branch_id(c, vdir), w, True) for c, w in (
            ("image-builds", 3), ("probe-starts", 2), ("probe-non-root", 2),
            ("functional-tests-pass", 4))]
        if not need_docker(ctx, checks, ids):
            continue
        tag = makefile_tag(ctx, vdir)
        if not buildable or not make_build(ctx, checks, vdir, "build",
                                           branch_id("image-builds", vdir), tag, 3):
            if not buildable:
                checks.add(branch_id("image-builds", vdir), False,
                           f"not built: tag {tag} is outside the eval registry", weight=3,
                           mandatory=True)
            continue
        check_probe(ctx, checks, tag, vdir)
        names_before = len(test_inventory(ctx.baseline / "images" / image / "tests")[0])
        run_pytest_target(ctx, checks, vdir, "test", branch_id("functional-tests-pass", vdir),
                          min_tests=names_before, max_skipped=case.get("max_skipped", 1),
                          weight=4)


def score(ctx: Ctx) -> Checks:
    checks = Checks()
    check_boundary(ctx, checks)
    if ctx.case["kind"] == "dry-run":
        score_dry_run(ctx, checks)
    else:
        score_bump(ctx, checks)
    return checks
