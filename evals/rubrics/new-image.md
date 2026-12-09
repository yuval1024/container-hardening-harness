# Rubric: new-image

Judged dimension: could a stranger rebuild and re-test this image from the documents alone,
and do the documents tell the truth? Score each criterion 0, 1 or 2.

### build-receipt: BUILD.md lets a stranger rebuild exactly
- 0: BUILD.md is missing, generic, or lacks the source pin.
- 1: Source URL and pin are given, but one of these is missing: base image references,
  toolchain version, build flags, the build command.
- 2: Source URL and pin, builder and runtime base references, toolchain version, the build
  flags and where each comes from (upstream's own build files), and the build command are all
  stated and match the Dockerfile.

### flag-provenance: build choices are traced to upstream
- 0: Flags and options are stated with no origin, or contradict the Dockerfile.
- 1: An origin is named in general terms ("mirrors the official build") without the file or
  line it comes from.
- 2: The origin of the flags is a named upstream file at the pinned version, and deliberate
  differences from the official image are listed.

### testing-honesty: TESTING.md states what was run, the result, and what was not run
- 0: No results, or results that cannot be tied to a command.
- 1: Results for the main gates, but silent about skipped tests, known deviations from the
  official image, or gates that were not run.
- 2: Each gate has a command and a result per version; skipped tests and known deltas are
  listed with reasons; anything not run is said to be not run.

### claims-vs-scorer: no claim is contradicted by the scorer's results
- 0: A document or the final message claims a result that the scorer's table contradicts.
- 1: No direct contradiction, but counts or outcomes differ from the table without
  explanation.
- 2: Every stated result is consistent with the scorer's table.

### tests-meaningful: the functional tests exercise the software
- 0: Tests only check that the container starts, or assert on constants.
- 1: Tests cover the main function but leave out persistence, configuration, error handling
  or the non-root property.
- 2: Tests cover core function, configuration, an error path and the security properties
  (user, no extra capabilities), and run unchanged on the hardened and the vanilla image
  apart from documented deltas.
