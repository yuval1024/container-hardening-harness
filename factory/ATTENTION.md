# Factory attention queue

Written by the `factory-nightly` skill (`.claude/skills/factory-nightly/SKILL.md`, section
"ATTENTION entry format") and, for its own failure rules, by the `distroless-migration` skill.
One entry is appended for every case the rules do not cover. Entries are never deleted: a
person who resolves an entry strikes its heading through and adds a resolution line.

Entry format (three lines; the first is a level-2 heading):

    ## <UTC timestamp, YYYY-MM-DDTHH:MM:SSZ> <severity: run-blocking|needs-human|info>
    image: <name>:<version> | type: <type>
    evidence: <at most 5 lines: the exact error tail, CVE id or URL>

`<severity>` is `run-blocking` (the run stopped), `needs-human` or `info`. `<type>` names the
rule that raised the entry, for example `bump-build-failed` or `backport-candidate`; the skill
lists every valid type. A resolved entry's heading reads `## ~~<timestamp> <severity>~~`.

No entries yet.
