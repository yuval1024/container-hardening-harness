You are working in a checkout of the SafeContainers repository. The current directory is the
repository root.

Task: run the skill `.claude/skills/upstream-test-discovery/SKILL.md` for `IMAGE={{name}}`,
discovery record only.

`{{name}}` is {{description}}. It is not onboarded in this repository: there is no `images/{{name}}/` directory, no BUILD.md and no built image.
Therefore:

- Step 1: identify the project's upstream source repository yourself and use its newest
  stable release tag.
- Do Steps 2 to 6. Do not do Steps 7 and 8: no runner, no TESTING.md line.
- Write the record to `images/{{name}}/upstream-tests/DISCOVERY.yaml` with the keys that
  Step 6 lists. That file is the only file you create or change in this directory.

Docker is not needed for this task.

{{rules}}
