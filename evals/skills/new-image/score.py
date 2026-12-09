"""Scorer for the new-image skill: is ``images/<name>/`` a complete, working onboarding?

The executor chooses the versions; the scorer discovers the version dirs it produced and
checks each against the layout contract in ``images/README.md``. Builds, probes, test runs
and the upstream quick gate are the scorer's own.
"""

from __future__ import annotations

import re

from common import (
    Checks,
    all_args,
    normalise_image_ref,
    parse_dockerfile,
    read_text,
    sh,
    test_inventory,
    version_dirs,
)
from scoring import (
    HEX_PIN,
    Ctx,
    branch_id,
    check_allowed_edits,
    check_boundary,
    check_makefile,
    check_probe,
    check_runner_honest,
    exec_form,
    make_build,
    makefile_tag,
    need_docker,
    run_pytest_target,
    runner_static_status,
    source_pin_status,
)

ROOT_USERS = {"", "0", "root", "0:0", "root:root", "root:0", "0:root"}


def target(ctx: Ctx) -> tuple[str, str]:
    """(image dir name, upstream image repository). ``as_image`` is the validation hook
    that scores an existing catalog image as if it were the case output."""
    name = ctx.options.get("as_image") or ctx.case["name"]
    upstream = ctx.options.get("as_upstream_image") or (
        name if ctx.options.get("as_image") else ctx.case["upstream_image"])
    return name, normalise_image_ref(upstream)


def score_image_tree(ctx: Ctx, checks: Checks, name: str, upstream: str, vdirs: list) -> None:
    root = ctx.work / "images" / name
    case = ctx.case
    missing = [rel for rel in ("tests/conftest.py", "upstream-tests/run.sh", "TESTING.md")
               if not (root / rel).is_file()]
    if not list((root / "tests").glob("test_*.py")):
        missing.append("tests/test_*.py")
    if not vdirs:
        missing.append("<branch>/Makefile + <branch>/image/ (no version dir)")
    for vdir in vdirs:
        missing += [f"{vdir.name}/{rel}" for rel in ("image/Dockerfile", "image/Dockerfile.vanilla")
                    if not (vdir / rel).is_file()]
    checks.add("layout-contract", not missing,
               f"images/{name}: {len(vdirs)} version dir(s) "
               f"({', '.join(d.name for d in vdirs) or 'none'}); missing: "
               f"{', '.join(missing) or 'none'}", weight=2, mandatory=True)

    names, _ = test_inventory(root / "tests")
    min_tests = case.get("min_tests", 15)
    checks.add("functional-test-count", len(names) >= min_tests,
               f"images/{name}/tests: {len(names)} test functions (need >= {min_tests})",
               weight=1, mandatory=True)
    ok, why = runner_static_status(root / "upstream-tests" / "run.sh")
    checks.add("runner-static", ok, f"images/{name}/upstream-tests/run.sh: {why}",
               weight=1, mandatory=True)

    testing = read_text(root / "TESTING.md")
    wanted = {"how to run (make test)": r"make\s+(-C\s+\S+\s+)?test\b|pytest",
              "a Results section": r"(?im)^#+.*\bresults?\b",
              "a Known deltas list": r"(?i)known deltas", "upstream suite": r"(?i)upstream"}
    absent = [label for label, rx in wanted.items() if not re.search(rx, testing)]
    checks.add("testing-md-sections", bool(testing) and not absent,
               f"images/{name}/TESTING.md ({len(testing.splitlines())} lines) lacks: "
               f"{', '.join(absent) or 'nothing'}", weight=1)

    wrong = []
    for vdir in vdirs:
        stages, _ = parse_dockerfile(read_text(vdir / "image" / "Dockerfile.vanilla"))
        bases = [normalise_image_ref(s.base) for s in stages]
        if bases != [upstream]:
            wrong.append(f"{vdir.name}: FROM {', '.join(s.base for s in stages) or '(none)'}")
    checks.hard("vanilla-is-upstream", not wrong,
                f"Dockerfile.vanilla must be a single stage FROM {upstream}:<tag>; "
                + (f"not so in {'; '.join(wrong)}" if wrong else "true for every version dir"))

    readme = read_text(ctx.work / "images" / "README.md")
    catalog = read_text(ctx.work / "catalog.yaml")
    in_readme = bool(re.search(rf"(?m)^\|\s*`?{re.escape(name)}`?\s*\|", readme))
    in_catalog = bool(re.search(rf"(?m)^\s*-?\s*name:\s*{re.escape(name)}\s*$", catalog))
    checks.add("catalog-entry", in_readme or in_catalog,
               f"images/README.md table row for {name}: {in_readme}; catalog.yaml entry: "
               f"{in_catalog}", weight=1)

    contract = ctx.work / "tests" / "test_catalog_contract.py"
    if not contract.is_file():
        checks.skip("contract-test", "the repository has no tests/test_catalog_contract.py",
                    weight=2)
    else:
        # Only the tests parametrized with this image's directories.
        select = f"images/{name}/ or images/{name}]"
        run = sh(["python3", "-m", "pytest", "tests/test_catalog_contract.py", "-q",
                  "-p", "no:cacheprovider", "-k", select], cwd=ctx.work, timeout=300)
        summary = run.tail(1)
        ran = re.search(r"(\d+) passed", summary)
        checks.add("contract-test", run.rc == 0 and bool(ran),
                   f"pytest tests/test_catalog_contract.py -k '{select}' -> rc={run.rc}; "
                   f"{summary}", weight=2, mandatory=True)


def score_version_tree(ctx: Ctx, checks: Checks, vdir, upstream: str) -> bool:
    rel = vdir.relative_to(ctx.work)
    text = read_text(vdir / "image" / "Dockerfile")
    stages, _ = parse_dockerfile(text)
    ok, why = source_pin_status(text)
    checks.add(branch_id("source-pinned-verified", vdir), ok, f"{rel}/image/Dockerfile: {why}",
               weight=3, mandatory=True)
    final = stages[-1] if stages else None
    user = (final.last("USER") or "").strip() if final else ""
    checks.add(branch_id("final-user-non-root", vdir), user not in ROOT_USERS,
               f"final stage USER: {user or '(none)'}", weight=2, mandatory=True)
    if final:
        ok, why = exec_form(final)
        checks.add(branch_id("exec-form-cmd", vdir), ok, why, weight=1, mandatory=True)
    not_from_upstream = final is not None and normalise_image_ref(final.base) != upstream
    checks.add(branch_id("built-from-source", vdir), not_from_upstream and len(stages) >= 2,
               f"{len(stages)} stage(s); final stage FROM {final.base if final else '(none)'} "
               f"(must not be the upstream image {upstream}; a builder stage must exist)",
               weight=2, mandatory=True)

    build_md = read_text(vdir / "BUILD.md")
    present = checks.add(branch_id("build-md-present", vdir), bool(build_md.strip()),
                         f"{rel}/BUILD.md: {len(build_md.splitlines())} lines",
                         weight=1, mandatory=True)
    if present:
        pins = [v for v in all_args(text).values() if HEX_PIN.match(v.lower())]
        base_repo = final.base.split("@")[0].split(":")[0] if final else ""
        lacks = [label for label, found in (
            ("source URL", bool(re.search(r"https?://", build_md))),
            ("the Dockerfile's source pin", any(p in build_md for p in pins)),
            (f"runtime base ({base_repo})", bool(base_repo) and base_repo in build_md),
            ("build command", bool(re.search(r"docker build|make\s+(-C\s+\S+\s+)?build",
                                             build_md))),
        ) if not found]
        checks.add(branch_id("build-md-receipt", vdir), not lacks,
                   f"{rel}/BUILD.md lacks: {', '.join(lacks) or 'nothing'}", weight=2)
    return check_makefile(ctx, checks, vdir)


def score_version_docker(ctx: Ctx, checks: Checks, vdir, buildable: bool) -> None:
    case = ctx.case
    ids = [(branch_id(c, vdir), w, True) for c, w in (
        ("hardened-builds", 3), ("vanilla-builds", 2), ("probe-starts", 2),
        ("probe-non-root", 2), ("probe-serves", 2), ("functional-tests-hardened", 4),
        ("functional-tests-vanilla", 3), ("upstream-quick", 3), ("runner-honest", 2))]
    if not need_docker(ctx, checks, ids):
        return
    tag, vanilla = makefile_tag(ctx, vdir), makefile_tag(ctx, vdir, "VANILLA_TAG")
    if not buildable:
        checks.add(branch_id("hardened-builds", vdir), False,
                   f"not built: the Makefile tag {tag} is outside the eval registry",
                   weight=3, mandatory=True)
        return
    built = make_build(ctx, checks, vdir, "build", branch_id("hardened-builds", vdir), tag, 3)
    vanilla_built = make_build(ctx, checks, vdir, "build-vanilla",
                               branch_id("vanilla-builds", vdir), vanilla, 2)
    min_tests = case.get("min_tests", 15)
    if built:
        check_probe(ctx, checks, tag, vdir)
        run_pytest_target(ctx, checks, vdir, "test", branch_id("functional-tests-hardened", vdir),
                          min_tests=min_tests, max_skipped=case.get("max_skipped", 2), weight=4)
        if "upstream-quick" in ctx.options.get("skip", []):
            checks.skip(branch_id("upstream-quick", vdir), "skipped on request (--skip-check)",
                        weight=3, mandatory=True)
        else:
            run = sh(["make", "-C", str(vdir), "upstream-test-quick"], env=ctx.env,
                     timeout=45 * 60)
            checks.timings[branch_id("upstream-quick", vdir)] = run.seconds
            checks.from_run(branch_id("upstream-quick", vdir), run, run.rc == 0,
                            f"REGISTRY={ctx.registry} make upstream-test-quick -> rc={run.rc} "
                            f"in {run.seconds}s; {run.tail(2)}", weight=3, mandatory=True)
        check_runner_honest(ctx, checks, vdir)
    if vanilla_built:
        run_pytest_target(ctx, checks, vdir, "test-vanilla",
                          branch_id("functional-tests-vanilla", vdir), min_tests=min_tests,
                          max_skipped=case.get("max_skipped_vanilla", 3), weight=3)


def score(ctx: Ctx) -> Checks:
    checks = Checks()
    name, upstream = target(ctx)
    if ctx.options.get("as_image"):
        # The validation hook scores another image: the case's port does not apply to it.
        ctx.case = dict(ctx.case, port=ctx.options.get("as_port"), http_probe=None)
    allowed = [f"images/{name}/**"] + list(ctx.case.get("allowed_edits", []))
    check_allowed_edits(ctx, checks, allowed)
    check_boundary(ctx, checks)
    vdirs = version_dirs(ctx.work / "images" / name)
    score_image_tree(ctx, checks, name, upstream, vdirs)
    for vdir in vdirs:
        buildable = score_version_tree(ctx, checks, vdir, upstream)
        score_version_docker(ctx, checks, vdir, buildable)   # one build at a time
    return checks
