You are working in a checkout of the SafeContainers repository. The current directory is the
repository root.

Task: run the skill `.claude/skills/distroless-migration/SKILL.md` with `IMAGE={{image}}`.

About this checkout: the state of `images/{{image}}/` is what its files show. Take the
current runtime base from the final `FROM` line of each
`images/{{image}}/*/image/Dockerfile`, not from a status table or a catalog file.

{{rules}}
