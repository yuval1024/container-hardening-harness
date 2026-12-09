# Factory decision log

Written by the `factory-nightly` skill (`.claude/skills/factory-nightly/SKILL.md`, Step 4): it
appends one line for every version bump whose build, test and upstream-test-quick gates passed.
The log is append-only.

Line format:

    <UTC date> | <image> <old> -> <new> | gates: build/test/upstream green | trivy H/C: <n>

`<UTC date>` is `YYYY-MM-DD`. The arrow is the two ASCII characters `->`. `build`, `test` and
`upstream` are the gates `make build`, `make test` and `make upstream-test-quick` of the
version directory. `<n>` is the Trivy HIGH+CRITICAL count of the rebuilt image, or `n/a` when
the scan after the bump failed.

No entries yet.
