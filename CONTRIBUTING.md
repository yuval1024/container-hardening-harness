# Contributing

Thank you for helping. This page covers how to run the checks, what an image directory
must contain, how to propose a new image, and what a commit should look like.

Security problems go through [SECURITY.md](SECURITY.md), not through a public issue.

## Run the tests

```bash
python3 -m pip install -r requirements-dev.txt

make lint     # ruff on all Python, scripts/check_publish_hygiene.py, shellcheck if installed
make test     # repository-level tests: no docker, no network, a few seconds
```

`make test` checks the layout of every image directory, that `catalog.yaml` is fresh,
the scripts in `tools/`, the agent skills and the shell scripts. GitHub Actions runs both commands
on every push and pull request (`.github/workflows/checks.yml`); image builds and image suites need
docker and are not run there. For a change to an image, also run its build, its functional suite on
the hardened and the official image, and its upstream quick suite (below).

Tests of a built image need docker:

```bash
make build IMG=nats          # build the hardened image (newest version directory)
make image-test IMG=nats     # run its functional suite against that image
make compare IMG=nats        # build hardened + upstream and scan both (needs trivy)
```

Add `BRANCH=<branch>` to pick another version directory. Every version directory also
has its own Makefile with the full target list (`make -C images/nats/2.14 help`).

## The layout contract

`wiki/how-it-works/image-layout.md` defines what an image directory contains. The contract is enforced by
`tests/test_catalog_contract.py`: required files and Makefile targets, a pinned and
verified source, a non-root final stage, a digest-pinned distroless base, a
`Dockerfile.vanilla` that wraps the upstream image, and build-context paths that exist
in a fresh clone (git does not keep empty directories: put a `.gitkeep` in an empty
`image/patches/`).

`catalog.yaml` is generated from the image directories. After adding or changing an
image, run `make catalog` and commit the result with your change.

## Propose a new image

1. Open an issue that names the upstream image, the versions you want and where the
   source is released.
2. Follow the onboarding procedure: the `new-image` skill
   (`.claude/skills/new-image/SKILL.md`) is the step-by-step version, the wiki
   (`wiki/index.md`) explains the reasoning. The skill is written for a coding agent and
   reads equally well as a checklist for a person.
3. A new image is ready for review when `make test` passes and, for each version
   directory, `make build`, `make test`, `make test-vanilla` and
   `make upstream-test-quick` pass. Record what you ran in the image's `TESTING.md`.

The functional suite runs against both the hardened and the upstream image. The upstream
image is the reference: a test that fails on upstream is a wrong test.

## Commits

- One logical change per commit. Subject in the imperative with a scope prefix:
  `fix(images): ...`, `docs: ...`, `chore: ...`.
- Say why in the body when the diff does not make it obvious.
- Do not commit generated output: build logs, scan results and downloaded upstream
  sources are ignored by `.gitignore`; keep it that way.
- Numbers in documentation (test counts, CVE counts, sizes) come from a command you ran;
  name the command or the file next to the number.

## No secrets, no private paths

Never commit credentials, tokens, personal mail addresses, host names, internal URLs,
ticket ids or paths from your own machine (home directories, checkout locations).

`tests/test_no_private_strings.py` scans every tracked text file for such strings and
fails the build on a match. Paths that exist only inside a container (a build cache
under the container's root home, the home directory of an image's runtime user) are
allow-listed. If a match is a false positive, add an entry to the allow-list in
`tests/helpers.py`; each entry names the file, the pattern, the exact text and a
written justification.

## License

Contributions are accepted under the [Apache License 2.0](LICENSE).
