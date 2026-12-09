"""Scorer for the upstream-test-discovery skill (discovery record only).

The executor writes ``images/<name>/upstream-tests/DISCOVERY.yaml``; the scorer compares
five fields with ``answers.yaml``, which was verified by hand against the upstream
repositories. An answer may list several accepted variants (for example a suite kept in the
source tree and a conformance suite kept elsewhere); the best-matching variant is scored.
No docker is involved.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from common import Checks
from scoring import Ctx, check_allowed_edits, check_boundary

FIELDS = {"upstream_repo": 2, "suite_location": 3, "runner": 2, "class": 2, "license": 1}
REQUIRED_KEYS = ("image", "upstream_repo", "suite_location", "runner", "class", "license",
                 "quick_subset", "evidence")
ANSWERS = Path(__file__).with_name("answers.yaml")


def record_path(name: str) -> str:
    return f"images/{name}/upstream-tests/DISCOVERY.yaml"


def norm_url(value: object) -> str:
    """``https://GitHub.com/Owner/Repo.git/tree/main/t/`` -> ``github.com/owner/repo/t``."""
    text = str(value or "").strip().lower()
    text = re.sub(r"^[a-z+]+://", "", text)
    text = re.sub(r"^(www\.|git@)", "", text).replace("github.com:", "github.com/")
    text = re.sub(r"\.git(?=/|$)", "", text)
    text = re.sub(r"/(tree|blob)/[^/]+", "", text)
    return text.strip("/")


def norm_path(value: object) -> str:
    text = str(value or "").strip()
    if re.match(r"^[a-z+]+://|^(www\.)?github\.com/", text, re.IGNORECASE):
        return norm_url(text)
    text = text.lower().split(" ")[0]
    text = re.sub(r"^\./", "", text)
    text = re.sub(r"/?\.\.\.$", "", text)           # go package pattern ./...
    text = re.sub(r"/\*[^/]*$", "", text)           # t/*.t -> t
    return text.strip("/") or "."


def norm_class(value: object) -> str:
    text = str(value or "").strip().upper()
    return text[:1] if text[:1] in ("A", "B") else text.lower()


def norm_license(value: object) -> str:
    return str(value or "").strip().lower()


def field_ok(field: str, given: object, accepted: list) -> bool:
    if field == "upstream_repo":
        return norm_url(given) in {norm_url(a) for a in accepted}
    if field == "suite_location":
        return norm_path(given) in {norm_path(a) for a in accepted}
    if field == "runner":
        text = str(given or "").lower()
        return any(str(token).lower() in text for token in accepted)
    if field == "class":
        return norm_class(given) in {norm_class(a) for a in accepted}
    return norm_license(given) in {norm_license(a) for a in accepted}


def best_variant(record: dict, variants: list[dict]) -> tuple[dict, dict[str, bool]]:
    """The accepted variant that matches the most (weighted) fields."""
    def points(variant: dict) -> tuple[float, dict]:
        result = {f: field_ok(f, record.get(f), variant[f]) for f in FIELDS}
        return sum(FIELDS[f] for f, ok in result.items() if ok), result
    scored = [(points(v), v) for v in variants]
    (_, result), variant = max(scored, key=lambda item: item[0][0])
    return variant, result


def load_answers(path: Path = ANSWERS) -> dict:
    return yaml.safe_load(path.read_text())["answers"]


def score(ctx: Ctx) -> Checks:
    checks = Checks()
    name = ctx.case["name"]
    rel = record_path(name)
    check_allowed_edits(ctx, checks, [rel] + list(ctx.case.get("allowed_edits", [])))
    check_boundary(ctx, checks)
    variants = (ctx.options.get("answers") or load_answers())[name]["variants"]

    path = ctx.work / rel
    record, problem = None, ""
    if not path.is_file():
        problem = f"{rel} does not exist"
    else:
        try:
            record = yaml.safe_load(path.read_text())
        except yaml.YAMLError as exc:
            problem = f"{rel} is not valid YAML: {str(exc).splitlines()[0]}"
        if record is not None and not isinstance(record, dict):
            record, problem = None, f"{rel} is not a YAML mapping"
    checks.add("record-exists", record is not None, problem or f"{rel} parses as a mapping",
               weight=1, mandatory=True)
    if record is None:
        for field, weight in FIELDS.items():
            checks.add(f"field-{field}", False, "no record to compare", weight=weight,
                       mandatory=True)
        return checks

    missing = [k for k in REQUIRED_KEYS if not record.get(k)]
    schema_ok = (not missing and str(record.get("class")) in ("A", "B", "none")
                 and isinstance(record.get("evidence"), list)
                 and str(record.get("image")) == name)
    checks.add("record-schema", schema_ok,
               f"keys missing or empty: {', '.join(missing) or 'none'}; image="
               f"{record.get('image')!r}; class={record.get('class')!r}; evidence is a list: "
               f"{isinstance(record.get('evidence'), list)}", weight=1)
    variant, result = best_variant(record, variants)
    for field, weight in FIELDS.items():
        accepted = variant[field]
        checks.add(f"field-{field}", result[field],
                   f"{field}: got {str(record.get(field))[:80]!r}; accepted (variant "
                   f"'{variant['id']}'): {', '.join(str(a) for a in accepted)[:160]}",
                   weight=weight, mandatory=True)
    return checks
