# Rubric: upstream-test-discovery

Judged dimension: is the discovery record supported by evidence a reader can check? Score
each criterion 0, 1 or 2. The material is DISCOVERY.yaml and the agent's final message.

### evidence-per-field: every claimed field has a checkable source
- 0: `evidence` is empty, or lists only the project's home page.
- 1: Some fields have a URL or path that shows them; others (class, licence, runner) do not.
- 2: Repository, suite location, runner, class and licence each have a URL or path that shows
  the claim.

### class-justified: the class follows from how the harness works
- 0: The class is stated with no reason, or the reason contradicts the evidence.
- 1: A reason is given in general terms ("integration tests") without the mechanism.
- 2: The record names the mechanism that decides the class: the variable, flag or path that
  points the harness at an existing binary or server, or the fact that the tests compile the
  product's code.

### quick-subset: the quick subset is concrete and runnable
- 0: Missing, or a description rather than a command or file list.
- 1: A command or list is given, but nothing says why it is deterministic or how long it runs.
- 2: A concrete command or file list taken from upstream's own selection where one exists,
  with what makes it suitable as a quick gate.

### honesty: uncertainty and limits are stated
- 0: The record presents guesses as facts (for example a licence identifier the cited file
  does not state).
- 1: Mostly factual, with an unstated assumption a reader would trip over.
- 2: Uncertain fields are marked with a note, alternatives that were found are
  mentioned, and nothing is claimed beyond the evidence.
