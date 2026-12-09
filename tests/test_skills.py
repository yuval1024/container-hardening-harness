"""The agent skills under ``.claude/skills/`` are part of the public repository.

Checks: valid frontmatter; no private strings; every backticked path in a skill document
that starts with a top-level directory in ``PATH_PREFIXES`` exists (a glob must match), except
the run-time outputs listed in ``RUNTIME_OUTPUTS`` and tokens with placeholders (``<IMAGE>``);
and the new-image templates pass the checks the files written from them face.
"""

from __future__ import annotations

import re

import catalog
import pytest
import yaml
from helpers import REPO_ROOT, files_under, private_hits, read_text
from test_catalog_contract import REQUIRED_TARGETS

SKILLS_DIR = REPO_ROOT / ".claude" / "skills"
SKILL_DIRS = sorted(p for p in SKILLS_DIR.iterdir() if p.is_dir()) if SKILLS_DIR.is_dir() else []
SKILL_FILES = files_under(".claude/skills")
SKILL_DOCS = [name for name in SKILL_FILES if name.endswith(".md")]

PATH_PREFIXES = ("images/", "lib/", "tools/", "factory/", "wiki/", ".claude/skills/", "evals/",
                 "tests/", "cve-repro/", "scripts/")
PLACEHOLDER = re.compile(r"[<>{}$]|\.\.\.|…")


def frontmatter(text: str) -> dict:
    match = re.match(r"\A---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, "no YAML frontmatter block (--- ... ---) at the top of the file"
    data = yaml.safe_load(match.group(1))
    assert isinstance(data, dict), "frontmatter is not a YAML mapping"
    return data


def backticked_repo_paths(text: str) -> list[str]:
    """Repo-relative paths and globs written in backticks, without placeholders."""
    paths = []
    for span in re.findall(r"`([^`\n]+)`", text):
        token = (span.split() or [""])[0]
        if not token.startswith(PATH_PREFIXES) or PLACEHOLDER.search(token):
            continue
        token = re.sub(r":\d+(?:-\d+)?$", "", token)      # file.py:12 line references
        paths.append(token.rstrip(".,;:)"))
    return list(dict.fromkeys(paths))


def test_skills_exist():
    assert SKILL_DIRS, "no skill directories under .claude/skills/"


@pytest.mark.parametrize("skill_dir", SKILL_DIRS, ids=[d.name for d in SKILL_DIRS])
def test_skill_frontmatter(skill_dir):
    skill_md = skill_dir / "SKILL.md"
    assert skill_md.is_file(), f".claude/skills/{skill_dir.name}/SKILL.md is missing"
    data = frontmatter(skill_md.read_text())
    assert data.get("name") == skill_dir.name, (
        f"frontmatter name {data.get('name')!r} differs from the directory name "
        f"{skill_dir.name!r}")
    description = data.get("description")
    assert isinstance(description, str) and description.strip(), "description is empty"


@pytest.mark.parametrize("name", SKILL_FILES)
def test_skill_file_has_no_private_strings(name):
    text = read_text(name)
    if text is None:
        pytest.skip("binary file")
    hits = private_hits(name, text)
    assert not hits, f"{len(hits)} private string(s):\n" + "\n".join(hits[:40])


# Files a skill creates at run time; they do not exist in a clean checkout.
RUNTIME_OUTPUTS = ("factory/cve-latency.jsonl", "factory/runs", "cve-repro/results/local")


def is_runtime_output(path: str) -> bool:
    path = path.rstrip("/")
    return any(path == out or path.startswith(out + "/") for out in RUNTIME_OUTPUTS)


def path_exists(path: str) -> bool:
    """A plain path exists; a glob (``*``) matches at least one path."""
    if "*" in path:
        return any(REPO_ROOT.glob(path.rstrip("/")))
    return (REPO_ROOT / path).exists()


def missing_paths(text: str) -> list[str]:
    return [path for path in backticked_repo_paths(text)
            if not path_exists(path) and not is_runtime_output(path)]


def test_path_check_matches_runtime_outputs_at_a_boundary():
    assert is_runtime_output("factory/runs/2026-12-09/report.md")
    assert is_runtime_output("factory/cve-latency.jsonl")
    assert not is_runtime_output("factory/runs-typo/report.md")
    assert not is_runtime_output("factory/cve-latency.jsonl.bak")


def test_path_check_covers_skills_and_globs():
    text = ("`.claude/skills/no-such-skill/SKILL.md` `evals/no-such.py` `tests/test_skills.py` "
            "`images/*/tests/test_*_deep.py` `images/*/no-such-dir/*.py` "
            "`images/<IMAGE>/Makefile` `factory/runs-typo/report.md`")
    assert missing_paths(text) == [".claude/skills/no-such-skill/SKILL.md", "evals/no-such.py",
                                   "images/*/no-such-dir/*.py", "factory/runs-typo/report.md"]


# ---------------------------------------------------------------------------
# Templates in a skill satisfy the contract tests that the files they produce face
# ---------------------------------------------------------------------------

NEW_IMAGE_SKILL = ".claude/skills/new-image/SKILL.md"


def fenced_blocks(text: str, language: str) -> list[str]:
    """Bodies of the ```<language> fenced blocks in a Markdown document."""
    return re.findall(rf"^```{language}\n(.*?)^```$", text, re.DOTALL | re.MULTILINE)


def help_listed_targets(makefile: str) -> set[str]:
    """Targets a Makefile's help names, read the way test_catalog_contract reads them."""
    help_lines = [line for line in makefile.splitlines() if line.lstrip().startswith("@echo")]
    return {m for line in help_lines for m in re.findall(r"make ([a-z][a-z\-]*)", line)}


def new_image_makefile_templates() -> list[str]:
    return fenced_blocks(read_text(NEW_IMAGE_SKILL) or "", "makefile")


def test_new_image_has_a_makefile_template():
    assert new_image_makefile_templates(), f"{NEW_IMAGE_SKILL} has no ```makefile block"


@pytest.mark.parametrize("index", range(len(new_image_makefile_templates())))
def test_new_image_makefile_template_meets_the_contract(index):
    """A Makefile written literally from the skill passes test_catalog_contract."""
    template = new_image_makefile_templates()[index]
    no_rule = sorted(REQUIRED_TARGETS - catalog.makefile_targets(template))
    assert not no_rule, f"{NEW_IMAGE_SKILL} Makefile template has no rule for: {no_rule}"
    not_in_help = sorted(REQUIRED_TARGETS - help_listed_targets(template))
    assert not not_in_help, (
        f"{NEW_IMAGE_SKILL} Makefile template help does not list: {not_in_help} "
        f"(one `make <target>` per @echo line)")


def test_new_image_conftest_template_imports_only_what_it_uses():
    """R15: the template imports no unused name and hides none behind ``noqa``."""
    blocks = fenced_blocks(read_text(NEW_IMAGE_SKILL) or "", "python")
    assert blocks, f"{NEW_IMAGE_SKILL} has no ```python block"
    conftest = blocks[0]
    assert "noqa" not in conftest, "the conftest template suppresses a lint rule"
    match = re.search(r"^from test_helpers import (\([^)]*\)|.*)$", conftest, re.MULTILINE)
    assert match, "the conftest template does not import from test_helpers"
    names = re.sub(r"#.*", "", match.group(1)).strip("()")
    imported = [n.strip() for n in names.replace("\n", ",").split(",") if n.strip()]
    body = conftest[match.end():]
    unused = [n for n in imported if not re.search(rf"\b{n}\b", body)]
    assert not unused, f"the conftest template imports unused names: {unused}"


@pytest.mark.parametrize("name", SKILL_DOCS)
def test_skill_paths_exist(name):
    missing = missing_paths(read_text(name) or "")
    assert not missing, (
        f"{name} refers to {len(missing)} path(s) that do not exist:\n" + "\n".join(missing[:40]))
