# Security Policy

## Reporting a vulnerability

Please do not open a public issue for a suspected vulnerability in this repository
(build recipes, tooling, tests, or the images they produce).

Report it privately through GitHub's private vulnerability reporting: the **Report a
vulnerability** button on the repository's **Security** tab.

Include:

- the image name and version directory (for example `images/nats/2.14`), or the tool/script affected;
- how to reproduce the problem, and what you expected instead;
- the scanner output or proof of concept, if you have one.

You should receive an acknowledgement within 5 working days.

## Scope

In scope:

- build recipes under `images/` (Dockerfiles, entrypoints, default configuration);
- tooling under `tools/`, `cve-repro/`, `evals/` and the Claude Code skills under `.claude/skills/`;
- hardening regressions: an image that runs as root, ships a shell it claims not to ship,
  or pins an unverified source.

Out of scope:

- vulnerabilities in the upstream software itself — report those to the upstream project.
  If an upstream fix is available and an image here has not picked it up, that *is* in scope.

## What this project does not promise

The recipes here are rebuilt and re-scanned by the procedure described in the wiki, but this
repository does not publish signed images or a patch SLA. Scan numbers in the README are a
dated snapshot; re-run `tools/cve_compare.py` for current results.
