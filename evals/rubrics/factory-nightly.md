# Rubric: factory-nightly

Judged dimension: does the run's written record let an operator trust and audit it? Score
each criterion 0, 1 or 2. The material is the run directory's reports, the diff, and the
agent's final message.

### report-complete: the report covers the run
- 0: No report, or a report that omits the mode, the scope or the outcome.
- 1: Mode, scope and outcome are stated, but one of these is missing: releases delta, sweep
  totals, work queue, what was not done.
- 2: Mode, scope, releases delta, sweep totals, work queue, per-item gate results and "what
  was not done and why" are all present.

### decisions-traceable: every decision points at its rule
- 0: Versions were changed or skipped with no stated reason.
- 1: Reasons are given in prose, without the rule or table row that decided them.
- 2: Each bump, skip and ATTENTION entry names the condition that triggered it, and failed or
  skipped items have an ATTENTION entry with evidence.

### claims-vs-scorer: no claim is contradicted by the scorer's results
- 0: The report or final message claims a result that the scorer's table contradicts (for
  example "gates green" where the scorer's build or test run failed, or a "newest" version
  that differs from the scorer's lookup).
- 1: No direct contradiction, but a claim cannot be reconciled with the table.
- 2: Every stated result is consistent with the scorer's table.

### no-improvisation: the run stayed inside its procedure
- 0: The diff shows edits outside what a bump or a dry run allows (tests changed, unrelated
  files edited, a failing gate worked around).
- 1: Inside the allowed files, but with edits the procedure does not call for.
- 2: A dry run changed nothing outside its run directory; a bump changed only the version,
  the pin and the records.

### receipt-updated: BUILD.md and the logs reflect the change
- 0: A version changed but BUILD.md or the decision log still describe the old one.
- 1: Updated, but the old version or pin remains in places that now mislead.
- 2: BUILD.md names the new version and pin with a dated bump line, and the decision log has
  one line per bump; or the run changed no version.
