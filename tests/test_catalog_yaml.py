"""``catalog.yaml`` is generated from ``images/`` by ``tools/catalog.py`` and must be fresh."""

from __future__ import annotations

import shutil
import os
import subprocess
import sys

import catalog
import pytest
import yaml
from helpers import IMAGES_DIR, REPO_ROOT, VERSION_DIRS, rel

CATALOG = REPO_ROOT / "catalog.yaml"
TOOL = REPO_ROOT / "tools" / "catalog.py"


def test_catalog_yaml_is_not_stale():
    proc = subprocess.run([sys.executable, str(TOOL), "--check"], capture_output=True, text=True,
                          cwd=REPO_ROOT, check=False)
    assert proc.returncode == 0, (
        "catalog.yaml does not match images/. Run `make catalog`.\n" + proc.stdout + proc.stderr)


def test_catalog_yaml_parses_to_the_generated_structure():
    assert yaml.safe_load(CATALOG.read_text()) == catalog.build_catalog(IMAGES_DIR)


def test_catalog_lists_every_version_dir_once():
    data = yaml.safe_load(CATALOG.read_text())
    listed = sorted(f"images/{image['name']}/{version['branch']}"
                    for image in data["images"] for version in image["versions"])
    assert listed == sorted(rel(d) for d in VERSION_DIRS)


def test_check_reports_a_stale_catalog(tmp_path, capsys):
    stale = tmp_path / "catalog.yaml"
    stale.write_text(CATALOG.read_text().replace("-hardened", "-changed", 1))
    assert catalog.main(["--check", "--catalog", str(stale)]) == 1
    out = capsys.readouterr()
    assert "-changed" in out.out and "stale" in out.err


def test_markdown_table_has_one_row_per_image():
    table = catalog.render_markdown(catalog.build_catalog(IMAGES_DIR)).splitlines()
    assert table[0] == "| Image | Versions | Upstream image | Runtime base | Source pin |"
    assert len(table) == 2 + len(catalog.image_dirs(IMAGES_DIR))


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
@pytest.mark.parametrize("vdir", VERSION_DIRS, ids=[rel(d) for d in VERSION_DIRS])
def test_makefile_parser_agrees_with_make(vdir):
    """tools/catalog.py parses Makefiles itself; make is the reference."""
    names = ("VERSION", "VANILLA_VERSION", "TAG", "VANILLA_TAG")
    parsed = catalog.makefile_vars((vdir / "Makefile").read_text())
    for name in names:
        # The parser reads the file's defaults; an exported REGISTRY (as in an eval run)
        # would override them in make, so it is removed from the child environment.
        env = {k: v for k, v in os.environ.items() if k not in ("REGISTRY", "MAKEFLAGS")}
        proc = subprocess.run(
            ["make", "-C", str(vdir), "-s", "--no-print-directory",
             "--eval", "print-%: ; @echo $($*)", f"print-{name}"],
            capture_output=True, text=True, check=False, env=env)
        assert parsed.get(name, "") == proc.stdout.strip(), f"{rel(vdir)}/Makefile: {name}"


# ---------------------------------------------------------------------------
# Parsers, on small inline inputs
# ---------------------------------------------------------------------------

MAKEFILE = """\
IMAGE_NAME ?= demo
REGISTRY ?= localhost/safecontainers
VERSION ?= 1.2.3   # newest patch release
VANILLA_VERSION ?= 1.2.2
TAG = $(REGISTRY)/$(IMAGE_NAME):$(VERSION)-hardened
VANILLA_TAG = ${REGISTRY}/$(IMAGE_NAME):$(VANILLA_VERSION)-vanilla

.PHONY: build test
build:
\tdocker build -t $(TAG) image/
test upstream-test: build
\tX = not-a-variable
"""

DOCKERFILE = """\
ARG VERSION=1.2.3
ARG COMMIT=0123456789abcdef0123456789abcdef01234567
ARG GO_IMAGE=golang:1.25-alpine
FROM ${GO_IMAGE} AS builder
ARG COMMIT
RUN git clone https://example.org/demo.git . \\
    # a comment inside a continued instruction
    && test "$(git rev-parse HEAD)" = "${COMMIT}"
COPY patches/ /patches/
COPY --chmod=0755 entrypoint.sh extra.conf /opt/
COPY --from=other /a /b
ADD https://example.org/file.tar.gz /tmp/
FROM builder AS test
RUN go test ./...
FROM gcr.io/distroless/static-debian13:nonroot@sha256:%s
COPY --from=builder /out/demo /usr/local/bin/demo
COPY ["passwd", "/etc/passwd"]
USER 10001:10001
""" % ("ab" * 32)


def test_makefile_vars_and_targets():
    variables = catalog.makefile_vars(MAKEFILE)
    assert variables["VERSION"] == "1.2.3"
    assert variables["TAG"] == "localhost/safecontainers/demo:1.2.3-hardened"
    assert variables["VANILLA_TAG"] == "localhost/safecontainers/demo:1.2.2-vanilla"
    assert "X" not in variables
    assert catalog.makefile_targets(MAKEFILE) == {"build", "test", "upstream-test"}


def test_dockerfile_stages_copy_sources_and_runtime_facts():
    parsed = catalog.parse_dockerfile(DOCKERFILE)
    assert [s.name for s in parsed.stages] == ["builder", "test", None]
    assert catalog.copy_sources(parsed.stages[0]) == ["patches/", "entrypoint.sh", "extra.conf"]
    assert catalog.copy_sources(parsed.final) == ["passwd"]
    base = catalog.runtime_base(parsed)
    assert base.startswith("gcr.io/distroless/static-debian13:nonroot@sha256:")
    assert catalog.runtime_family(base) == "distroless-static"
    assert catalog.final_user(parsed) == "10001:10001"
    assert parsed.final.values("RUN") == []


def test_final_stage_inherits_base_and_user_from_an_earlier_stage():
    parsed = catalog.parse_dockerfile(
        "FROM debian:bookworm-slim AS base\nUSER app\nFROM base\nCOPY app /app\n")
    assert catalog.runtime_base(parsed) == "debian:bookworm-slim"
    assert catalog.runtime_family("debian:bookworm-slim") == "debian-slim"
    assert catalog.runtime_family("alpine:3.22") == "other"
    assert catalog.final_user(parsed) == "app"


def test_source_pin_detection():
    assert catalog.source_pins(DOCKERFILE) == [("commit", "COMMIT")]
    assert catalog.source_pin_kind(DOCKERFILE) == "commit"

    sha = "ARG SHA256=%s\nFROM debian:bookworm\nARG SHA256\n" % ("0" * 64)
    enforced = sha + 'RUN curl -o s.tgz https://example.org/s.tgz \\\n' \
                     ' && echo "${SHA256}  s.tgz" | sha256sum -c -\n'
    assert catalog.source_pin_kind(enforced) == "sha256"

    optional = sha + 'RUN if [ -n "$SHA256" ]; then echo "${SHA256}  s.tgz" | sha256sum -c -; fi\n'
    assert catalog.source_pin_kind(optional) == "none"
    no_default = "ARG SHA256\nFROM debian:bookworm\n" \
                 'RUN echo "${SHA256}  s.tgz" | sha256sum -c -\n'
    assert catalog.source_pin_kind(no_default) == "none"
    unchecked = "ARG COMMIT=%s\nFROM debian:bookworm\nRUN git clone x\n" % ("a" * 40)
    assert catalog.source_pin_kind(unchecked) == "none"


def test_upstream_image_uses_the_given_version():
    vanilla = "ARG VERSION=1.0.0\nFROM prom/demo:v${VERSION}\nARG VERSION\n"
    assert catalog.upstream_image(vanilla, "1.2.2") == "prom/demo:v1.2.2"
    assert catalog.strip_tag("prom/demo:v1.2.2") == "prom/demo"
    assert catalog.strip_tag("localhost:5000/demo") == "localhost:5000/demo"


def test_version_key_orders_numerically():
    versions = ["3.5.4", "3.13.0", "3.5.4-LTS", "3.9", "3.rc1"]
    assert sorted(versions, key=catalog.version_key) == ["3.5.4", "3.5.4-LTS", "3.9", "3.13.0",
                                                         "3.rc1"]


@pytest.mark.parametrize("value, expected", [
    ("localhost/safecontainers/nats:2.14.3-hardened",
     "localhost/safecontainers/nats:2.14.3-hardened"),
    ("2.14", '"2.14"'), ("16", '"16"'), ("10001:10001", '"10001:10001"'),
    ("none", "none"), ("true", '"true"'), (None, "null"), (True, "true"), ("a b", '"a b"'),
])
def test_yaml_scalar_quotes_what_yaml_would_reinterpret(value, expected):
    rendered = catalog.yaml_scalar(value)
    assert rendered == expected
    assert yaml.safe_load(rendered) == value
