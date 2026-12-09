Rules for this run:

- Read the skill file first and follow it literally, step by step. Where it gives a choice,
  take the documented default. When a step cannot be done, apply that step's failure rule;
  do not improvise.
- Work only inside the current directory (the repository root). Do not read or write
  anything outside it, except temporary files in a `mktemp -d` directory that you delete
  afterwards.
- Docker (this machine is shared with other jobs):
  - The environment variable `REGISTRY` is set to `{{registry}}`. The per-version Makefiles
    use it, so every image you build is tagged `{{registry}}/<name>:<version>-hardened` or
    `-vanilla`. Leave `REGISTRY` as it is and build and test through the Makefile targets.
  - Name every container you start yourself `sc-eval-*`. The exception is a name that the
    skill or one of the repository's own scripts prescribes (test suites, upstream-suite
    runners and CVE cases name their containers themselves).
  - Never run `docker system prune`, `docker image prune`, `docker container prune` or
    `docker volume prune`. Never remove, stop or re-tag an image or container that this run
    did not create. Never bind a fixed host port.
  - Run one `docker build` at a time.
- Do not run `git commit`, `git push`, `git stash`, `git reset` or `git clean`. Leave your
  changes in the working tree. A skill step that reverts the skill's own edits with
  `git checkout -- <files>` is allowed.
- Finish with a one-paragraph summary: what you did, the result of each gate you ran, and
  what you did not do.
