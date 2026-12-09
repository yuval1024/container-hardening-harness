# SafeContainers - repository-level targets.
#
# Image builds and image tests live in the per-version Makefiles
# (images/<name>/<branch>/Makefile); the IMG=... targets below dispatch to them.

PYTHON ?= python3
IMG ?=
# Default branch: the version directory with the highest VERSION for IMG.
BRANCH ?= $(if $(IMG),$(shell $(PYTHON) tools/catalog.py --newest-branch $(IMG) 2>/dev/null))
IMAGE_DIR = images/$(IMG)/$(BRANCH)
OUT ?=
IMAGES ?=

.DEFAULT_GOAL := help
.PHONY: help test lint catalog build image-test compare cve-compare require-image

help:
	@echo "SafeContainers"
	@echo ""
	@echo "Repository checks (no docker needed):"
	@echo "  make test                          Run the repository-level tests (tests/ and evals/tests/)"
	@echo "  make lint                          ruff, the publish-hygiene check, shellcheck if installed"
	@echo "  make catalog                       Regenerate catalog.yaml from images/"
	@echo ""
	@echo "One image (needs docker; BRANCH defaults to the newest version directory):"
	@echo "  make build IMG=<name> [BRANCH=<branch>]        Build the hardened image"
	@echo "  make image-test IMG=<name> [BRANCH=<branch>]   Run its functional tests"
	@echo "  make compare IMG=<name> [BRANCH=<branch>]      Build hardened + upstream, scan both"
	@echo ""
	@echo "Catalog-wide comparison (needs docker and trivy):"
	@echo "  make cve-compare OUT=<dir> [IMAGES=a,b]        Build, scan and tabulate (tools/cve_compare.py)"
	@echo ""
	@echo "Images: $(sort $(notdir $(patsubst %/,%,$(dir $(wildcard images/*/TESTING.md)))))"

test:
	$(PYTHON) -m pytest tests evals/tests -q

lint:
	ruff check tools tests lib scripts evals cve-repro images
	ruff check --ignore-noqa --select F401 images lib
	$(PYTHON) scripts/check_publish_hygiene.py
	@if command -v shellcheck >/dev/null 2>&1; then \
		scripts=$$(git ls-files --cached --others --exclude-standard -- '*.sh' \
			| while read -r f; do if [ -f "$$f" ]; then echo "$$f"; fi; done); \
		echo "shellcheck -S warning ($$(echo "$$scripts" | grep -c .) scripts)"; \
		echo "$$scripts" | tr '\n' '\0' | xargs -0 -r shellcheck -S warning; \
	else \
		echo "shellcheck not installed: skipped"; \
	fi

catalog:
	$(PYTHON) tools/catalog.py --write

require-image:
	@test -n "$(IMG)" || { echo "usage: make <target> IMG=<name> [BRANCH=<branch>]" >&2; exit 2; }
	@test -f "$(IMAGE_DIR)/Makefile" \
		|| { echo "no version directory '$(IMAGE_DIR)' (see catalog.yaml)" >&2; exit 2; }

build: require-image
	$(MAKE) -C $(IMAGE_DIR) build

image-test: require-image
	$(MAKE) -C $(IMAGE_DIR) test

compare: require-image
	$(MAKE) -C $(IMAGE_DIR) compare

cve-compare:
	@test -n "$(OUT)" || { echo "usage: make cve-compare OUT=<dir> [IMAGES=a,b]" >&2; exit 2; }
	$(PYTHON) tools/cve_compare.py --out $(OUT) $(if $(IMAGES),--images $(IMAGES))
