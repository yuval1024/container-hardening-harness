You are working in a checkout of the SafeContainers repository. The current directory is the
repository root.

Task: run the skill `.claude/skills/new-image/SKILL.md` to onboard a new image.

Inputs:
- name: `{{name}}` (the image directory is `images/{{name}}/`)
- category: {{category}}
- upstream source repository: {{upstream_repo}}
- official image, used as the vanilla baseline: `{{upstream_image}}` on Docker Hub
- default port: {{port}}

Choosing which upstream versions to support is part of the skill.

{{rules}}
