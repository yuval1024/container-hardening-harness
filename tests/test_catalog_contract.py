"""Layout contract of ``images/`` (see ``images/README.md``), checked without docker.

Every check is parametrized per image or per version directory, so a failure names the
directory that breaks the contract.
"""

from __future__ import annotations

import fnmatch
import re
import shutil
import subprocess
from pathlib import Path

import catalog
import pytest
from helpers import (
    IMAGE_DIRS,
    PRIVATE_PATH_PATTERNS,
    REPO_ROOT,
    VERSION_DIRS,
    files_under,
    list_repo_files,
    private_hits,
    read_text,
    rel,
    repo_files,
)

REQUIRED_TARGETS = {"build", "build-vanilla", "test", "test-vanilla", "upstream-test",
                    "upstream-test-quick", "scan", "scan-vanilla", "compare", "clean"}
ROOT_USERS = {"root", "0"}

version_dir = pytest.mark.parametrize("vdir", VERSION_DIRS, ids=[rel(d) for d in VERSION_DIRS])
image_dir = pytest.mark.parametrize("idir", IMAGE_DIRS, ids=[rel(d) for d in IMAGE_DIRS])


def dockerfile(vdir: Path, name: str = "Dockerfile") -> tuple[str, catalog.Dockerfile]:
    path = vdir / "image" / name
    if not path.is_file():
        pytest.fail(f"{rel(path)} is missing")
    text = path.read_text()
    parsed = catalog.parse_dockerfile(text)
    assert parsed.stages, f"{rel(path)} has no FROM instruction"
    return text, parsed


def version_of(vdir: Path) -> str:
    return catalog.makefile_vars((vdir / "Makefile").read_text()).get("VERSION", "")


def test_images_were_discovered():
    assert IMAGE_DIRS, "no image directories found under images/"
    assert VERSION_DIRS, "no version directories found under images/"


def test_every_directory_under_images_is_an_image():
    """A directory with repository files but no <branch>/Makefile escapes every other check."""
    known = {d.name for d in IMAGE_DIRS}
    names = {n.split("/")[1] for n in files_under("images") if n.count("/") >= 2}
    assert sorted(names - known) == [], "directories under images/ without a version Makefile"


@image_dir
def test_version_like_directories_have_a_makefile(idir):
    present = set(repo_files())
    orphans = sorted(
        d.name for d in idir.iterdir()
        if d.is_dir() and d.name[0].isdigit() and files_under(rel(d))
        and f"{rel(d)}/Makefile" not in present)
    assert not orphans, f"{rel(idir)}: version directories without a Makefile: {orphans}"


# ---------------------------------------------------------------------------
# Required files
# ---------------------------------------------------------------------------

@version_dir
def test_version_dir_has_required_files(vdir):
    required = ("Makefile", "BUILD.md", "image/Dockerfile", "image/Dockerfile.vanilla")
    present = set(repo_files())
    missing = [name for name in required if f"{rel(vdir)}/{name}" not in present]
    assert not missing, f"{rel(vdir)} is missing: {', '.join(missing)}"


@image_dir
def test_image_dir_has_required_files(idir):
    present = set(repo_files())
    base = rel(idir)
    missing = [name for name in ("tests/conftest.py", "upstream-tests/run.sh", "TESTING.md")
               if f"{base}/{name}" not in present]
    if not any(fnmatch.fnmatchcase(n, f"{base}/tests/test_*.py") for n in present):
        missing.append("tests/test_*.py")
    assert not missing, f"{base} is missing: {', '.join(missing)}"


@version_dir
def test_makefile_defines_contract_targets(vdir):
    targets = catalog.makefile_targets((vdir / "Makefile").read_text())
    missing = sorted(REQUIRED_TARGETS - targets)
    assert not missing, f"{rel(vdir)}/Makefile has no rule for: {', '.join(missing)}"


@version_dir
def test_makefile_help_lists_contract_targets(vdir):
    text = (vdir / "Makefile").read_text()
    help_lines = [line for line in text.splitlines() if line.lstrip().startswith("@echo")]
    listed = {m for line in help_lines for m in re.findall(r"make ([a-z][a-z\-]*)", line)}
    missing = sorted(REQUIRED_TARGETS - listed)
    assert not missing, f"{rel(vdir)}/Makefile help does not list: {', '.join(missing)}"


# ---------------------------------------------------------------------------
# Build context
# ---------------------------------------------------------------------------

def copy_source_problems(root: Path, context: str, parsed: catalog.Dockerfile,
                         files: tuple[str, ...]) -> list[str]:
    """Build-context paths read by COPY/ADD that a clone of ``root`` would not contain.

    ``context`` is the build context relative to ``root``; ``files`` is the file list of
    the repository (see ``helpers.list_repo_files``).
    """
    in_context = files_under(context, files)
    problems = []
    for stage in parsed.stages:
        for source in catalog.copy_sources(stage):
            if "$" in source:
                continue  # depends on a build argument; not resolvable statically
            clean = source.strip("/").removeprefix("./").rstrip("/") or "."
            target = context if clean == "." else f"{context}/{clean}"
            if any(ch in clean for ch in "*?["):
                found = any(fnmatch.fnmatchcase(n, target) or fnmatch.fnmatchcase(n, target + "/*")
                            for n in in_context)
            else:
                found = bool(files_under(target, files))
            if found:
                continue
            if (root / target).exists():
                problems.append(f"COPY source '{source}' exists on disk but holds no file that "
                                f"git keeps (empty, or ignored files only): add a .gitkeep")
            else:
                problems.append(f"COPY source '{source}' does not exist")
    return problems


@version_dir
@pytest.mark.parametrize("name", ["Dockerfile", "Dockerfile.vanilla"])
def test_copy_sources_exist_in_a_fresh_clone(vdir, name):
    """Every build-context path that COPY/ADD reads must exist in a clone of the repo.

    git does not store empty directories: a ``COPY patches/ /patches/`` whose ``patches/``
    is empty (or holds only ignored files) works locally and fails in a fresh clone.
    """
    _, parsed = dockerfile(vdir, name)
    context = f"{rel(vdir)}/image"
    problems = copy_source_problems(REPO_ROOT, context, parsed, repo_files())
    assert not problems, f"{context}/{name}: " + "; ".join(problems)


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_copy_check_catches_an_empty_directory(tmp_path):
    """The check itself, on a scratch repository: empty and ignored-only directories fail."""
    context = tmp_path / "images" / "demo" / "1.0" / "image"
    (context / "patches").mkdir(parents=True)
    (context / "conf").mkdir()
    (context / "Dockerfile").write_text(
        "FROM debian:bookworm-slim AS builder\n"
        "COPY patches/ /patches/\n"
        "FROM debian:bookworm-slim\n"
        "COPY --from=builder /out /out\n"
        "COPY conf/*.conf missing.txt /etc/demo/\n")
    (tmp_path / ".gitignore").write_text("*.log\n")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    parsed = catalog.parse_dockerfile((context / "Dockerfile").read_text())

    def problems() -> list[str]:
        return copy_source_problems(tmp_path, "images/demo/1.0/image", parsed,
                                    list_repo_files(tmp_path))

    found = problems()
    assert len(found) == 3
    assert "'patches/' exists on disk but holds no file that git keeps" in found[0]
    assert "'conf/*.conf' does not exist" in found[1]
    assert "'missing.txt' does not exist" in found[2]

    (context / "patches" / "build.log").write_text("ignored by .gitignore\n")
    assert "'patches/' exists on disk" in problems()[0]

    (context / "patches" / ".gitkeep").write_text("")
    (context / "conf" / "demo.conf").write_text("x\n")
    (context / "missing.txt").write_text("x\n")
    assert problems() == []


# ---------------------------------------------------------------------------
# Hardened Dockerfile
# ---------------------------------------------------------------------------

@version_dir
def test_final_stage_runs_as_non_root(vdir):
    _, parsed = dockerfile(vdir)
    user = catalog.final_user(parsed)
    assert user is not None, f"{rel(vdir)}/image/Dockerfile: final stage has no USER instruction"
    assert user.split(":")[0] not in ROOT_USERS, (
        f"{rel(vdir)}/image/Dockerfile: final stage runs as USER {user}")


@version_dir
def test_final_base_is_not_floating_latest(vdir):
    _, parsed = dockerfile(vdir)
    base = catalog.runtime_base(parsed, {"VERSION": version_of(vdir)})
    if base == "scratch" or "@sha256:" in base:
        return
    assert "$" not in base, f"{rel(vdir)}: final base '{base}' has an unresolved build argument"
    tag = base.rpartition(":")[2] if ":" in base.rpartition("/")[2] else ""
    assert tag and tag != "latest", (
        f"{rel(vdir)}/image/Dockerfile: final base '{base}' floats (no tag or ':latest')")


@version_dir
def test_distroless_final_stage_is_pinned_and_has_no_run(vdir):
    _, parsed = dockerfile(vdir)
    base = catalog.runtime_base(parsed, {"VERSION": version_of(vdir)})
    if "distroless" not in base:
        pytest.skip("final stage is not distroless")
    assert re.search(r"@sha256:[0-9a-f]{64}$", base), (
        f"{rel(vdir)}/image/Dockerfile: distroless base '{base}' is not pinned by digest")
    runs = parsed.final.values("RUN")
    assert not runs, (
        f"{rel(vdir)}/image/Dockerfile: distroless final stage has {len(runs)} RUN "
        f"instruction(s); a distroless image has no shell to run them")


@version_dir
def test_source_is_pinned(vdir):
    text, _ = dockerfile(vdir)
    assert catalog.source_pins(text), (
        f"{rel(vdir)}/image/Dockerfile: no enforced source pin. Expected an ARG holding a "
        f"full commit hash compared with `git rev-parse HEAD`, or an ARG holding a "
        f"SHA256/SHA512 checked unconditionally with `sha256sum -c` / `sha512sum -c`.")


# ---------------------------------------------------------------------------
# Vanilla Dockerfile
# ---------------------------------------------------------------------------

@version_dir
def test_vanilla_is_built_from_an_upstream_image(vdir):
    text, parsed = dockerfile(vdir, "Dockerfile.vanilla")
    variables = catalog.makefile_vars((vdir / "Makefile").read_text())
    ref = catalog.upstream_image(text, variables.get("VANILLA_VERSION") or variables["VERSION"])
    where = f"{rel(vdir)}/image/Dockerfile.vanilla"
    assert ref and "$" not in ref, f"{where}: FROM '{ref}' has an unresolved build argument"
    assert ref != "scratch", f"{where}: FROM scratch is not an upstream image"
    assert not re.match(r"^(?:[\w.\-]+(?::\d+)?/)?localhost/safecontainers/", ref), (
        f"{where}: FROM '{ref}' is one of this project's own images, not upstream")
    repo_and_tag = ref.split("@")[0].rpartition("/")[2]
    assert "@sha256:" in ref or (":" in repo_and_tag and not repo_and_tag.endswith(":latest")), (
        f"{where}: FROM '{ref}' does not name a version")


# ---------------------------------------------------------------------------
# Private paths
# ---------------------------------------------------------------------------

@image_dir
def test_no_private_paths_under_image_dir(idir):
    hits: list[str] = []
    for name in files_under(rel(idir)):
        text = read_text(name)
        if text is not None:
            hits.extend(private_hits(name, text, PRIVATE_PATH_PATTERNS, use_allow_list=False))
    assert not hits, f"{len(hits)} private path(s) under {rel(idir)}:\n" + "\n".join(hits[:40])
