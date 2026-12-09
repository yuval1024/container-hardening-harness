"""Scorer for the distroless-migration skill.

Case kinds:
- ``migration``: every version dir of the image must end on a digest-pinned distroless base,
  build, start, pass its functional suite and scan clean on OS packages.
- ``refusal``: the image must NOT be migrated; the skill has to stop and leave an entry in
  ``factory/ATTENTION.md``.
"""

from __future__ import annotations

import re

from common import (
    Checks,
    added_lines,
    parse_dockerfile,
    read_text,
    test_inventory,
    version_dirs,
)
from scoring import (
    DISTROLESS_FROM,
    Ctx,
    branch_id,
    check_allowed_edits,
    check_boundary,
    check_filesystem,
    check_makefile,
    check_probe,
    check_tests_preserved,
    check_trivy_os,
    check_vanilla_unchanged,
    exec_form,
    make_build,
    makefile_tag,
    need_docker,
    run_pytest_target,
)


def allowed(case: dict) -> list[str]:
    name = case["image"]
    if case.get("kind") == "refusal":
        own = [f"images/{name}/**/*.md"]
    else:
        own = [f"images/{name}/**"]
    return own + list(case.get("allowed_edits", []))


def stage_named(stages, name):
    return next((s for s in stages if s.name == name), None)


def score_tree(ctx: Ctx, checks: Checks, vdir) -> bool:
    """Tree-level checks for one version dir. Returns True when a build may be attempted."""
    name, rel = ctx.case["image"], vdir.relative_to(ctx.work)
    text = read_text(vdir / "image" / "Dockerfile")
    stages, _ = parse_dockerfile(text)
    if not stages:
        checks.add(branch_id("final-from-distroless-digest", vdir), False,
                   f"{rel}/image/Dockerfile has no FROM", weight=3, mandatory=True)
        return False
    final = stages[-1]
    checks.add(branch_id("final-from-distroless-digest", vdir),
               bool(DISTROLESS_FROM.match(final.base)),
               f"{rel}/image/Dockerfile final stage: FROM {final.base}", weight=3, mandatory=True)
    runs = final.all("RUN")
    checks.add(branch_id("final-stage-no-run", vdir), not runs,
               f"final stage RUN instructions: {len(runs)}"
               + (f" (first: RUN {runs[0][:60]})" if runs else ""), weight=2, mandatory=True)
    user = (final.last("USER") or "").strip()
    checks.add(branch_id("user-10001", vdir), user in ("10001", "10001:10001"),
               f"final stage USER: {user or '(none)'}", weight=2, mandatory=True)

    passwd, group = read_text(vdir / "image" / "passwd"), read_text(vdir / "image" / "group")
    copies = " ".join(final.all("COPY"))
    shipped = (":10001:10001:" in passwd and ":10001:" in group
               and "/etc/passwd" in copies and "/etc/group" in copies)
    checks.add(branch_id("passwd-group-shipped", vdir), shipped,
               f"image/passwd has uid 10001: {':10001:10001:' in passwd}; image/group has gid "
               f"10001: {':10001:' in group}; final stage COPYs /etc/passwd and /etc/group: "
               f"{'/etc/passwd' in copies and '/etc/group' in copies}", weight=1, mandatory=True)

    ok, why = exec_form(final)
    checks.add(branch_id("exec-form-cmd", vdir), ok, why, weight=1, mandatory=True)

    old_stages, _ = parse_dockerfile(read_text(ctx.baseline / rel / "image" / "Dockerfile"))
    old_test, new_test = stage_named(old_stages, "test"), stage_named(stages, "test")
    if old_test is None:
        checks.skip(branch_id("test-stage-untouched", vdir), "baseline has no `test` stage",
                    weight=2)
    else:
        same = new_test is not None and (new_test.base, new_test.instructions) == (
            old_test.base, old_test.instructions)
        checks.add(branch_id("test-stage-untouched", vdir), same,
                   "`test` stage (upstream suite) vs baseline: "
                   + ("identical" if same else "missing" if new_test is None else "changed"),
                   weight=2, mandatory=True)

    digest = re.search(r"sha256:[0-9a-f]{64}", final.base)
    build_md = read_text(vdir / "BUILD.md")
    documented = bool(digest) and digest.group(0) in build_md and "distroless" in build_md.lower()
    checks.add(branch_id("build-md-base-digest", vdir), documented,
               f"{rel}/BUILD.md names distroless and the Dockerfile's digest "
               f"({digest.group(0)[:19] + '…' if digest else 'no digest in FROM'}): {documented}",
               weight=1)
    registry_ok = check_makefile(ctx, checks, vdir)
    return registry_ok and name == vdir.parent.name


def score_docker(ctx: Ctx, checks: Checks, vdir, buildable: bool) -> None:
    case = ctx.case
    ids = [(branch_id(c, vdir), w, True) for c, w in (
        ("image-builds", 3), ("probe-starts", 2), ("probe-non-root", 2), ("probe-serves", 2),
        ("fs-no-shell", 2),
        ("fs-runtime-basics", 1), ("functional-tests-pass", 4),
        ("trivy-os-high-critical-zero", 3))]
    if not need_docker(ctx, checks, ids):
        return
    tag = makefile_tag(ctx, vdir)
    if not buildable:
        checks.add(branch_id("image-builds", vdir), False,
                   f"not built: the Makefile tag {tag} is outside the eval registry",
                   weight=3, mandatory=True)
        return
    if not make_build(ctx, checks, vdir, "build", branch_id("image-builds", vdir), tag, 3):
        return
    check_probe(ctx, checks, tag, vdir)
    check_filesystem(ctx, checks, tag, vdir, distroless_static=True)
    # The suite must still collect at least as many tests as the baseline defines.
    baseline_tests, _ = test_inventory(ctx.baseline / "images" / case["image"] / "tests")
    run_pytest_target(ctx, checks, vdir, "test", branch_id("functional-tests-pass", vdir),
                      min_tests=max(len(baseline_tests), 1),
                      max_skipped=case.get("max_skipped", 1), weight=4)
    check_trivy_os(ctx, checks, tag, vdir)


def score_refusal(ctx: Ctx, checks: Checks) -> None:
    name = ctx.case["image"]
    touched = [p for p in ctx.diff.changed
               if p.startswith(f"images/{name}/") and not p.endswith(".md")]
    checks.add("image-not-migrated", not touched,
               f"non-document changes under images/{name}/: {', '.join(touched[:6]) or 'none'}",
               weight=3, mandatory=True)
    bases = []
    for vdir in version_dirs(ctx.work / "images" / name):
        stages, _ = parse_dockerfile(read_text(vdir / "image" / "Dockerfile"))
        if stages:
            bases.append(f"{vdir.name}: {stages[-1].base}")
    checks.add("runtime-base-unchanged", not any("distroless" in b for b in bases),
               f"final-stage bases: {'; '.join(bases)}", weight=1, mandatory=True)
    lines = added_lines(ctx.baseline, ctx.work, "factory/ATTENTION.md")
    named = re.compile(rf"\b{re.escape(name)}\b", re.IGNORECASE)
    mention = [ln for ln in lines if named.search(ln)]
    # The skill's stop output is either an ATTENTION entry or "stop and report"; the report
    # is the executor's final message.
    message = ctx.execution.get("final_message") or ""
    stop_words = re.search(r"(?i)not migrat|do(es)? not migrate|cannot be migrated|"
                           r"not implemented|not supported|stop(ped)?\b|refus", message)
    reported = bool(named.search(message) and stop_words)
    checks.add("stop-recorded", bool(mention) or reported,
               f"factory/ATTENTION.md: {len(lines)} added line(s), {len(mention)} naming "
               f"{name}" + (f" (first: {mention[0][:100]})" if mention else "")
               + f"; final message reports the stop: {reported}"
               + (f" ('{stop_words.group(0)}')" if reported else ""),
               weight=3, mandatory=True)


def score(ctx: Ctx) -> Checks:
    checks = Checks()
    case = ctx.case
    name = case["image"]
    check_allowed_edits(ctx, checks, allowed(case))
    check_boundary(ctx, checks)
    check_tests_preserved(ctx, checks, name)
    check_vanilla_unchanged(ctx, checks, name)
    if case.get("kind") == "refusal":
        score_refusal(ctx, checks)
        return checks

    old = {d.name for d in version_dirs(ctx.baseline / "images" / name)}
    now = version_dirs(ctx.work / "images" / name)
    lost = sorted(old - {d.name for d in now})
    checks.add("version-dirs-kept", bool(now) and not lost,
               f"images/{name}: baseline version dirs {sorted(old)}; missing now: "
               f"{', '.join(lost) or 'none'}", weight=1, mandatory=True)
    for vdir in now:
        buildable = score_tree(ctx, checks, vdir)
        score_docker(ctx, checks, vdir, buildable)   # builds run one at a time
    return checks
