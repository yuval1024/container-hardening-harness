# SafeContainers wiki

SafeContainers rebuilds widely used container images from pinned upstream source onto
minimal runtime bases, and keeps the evidence next to each recipe: the build receipt, a
functional test suite that passes on the hardened image and on the official one, the
upstream project's own tests, and a vulnerability comparison with the official image.

This wiki is the documentation of the repository. It explains how the images are built
and checked, how to do the common tasks, what was measured, and what is missing. The
root [README](../README.md) is the short introduction: the measured summary, the
catalog and a quickstart. Facts about a single image (its flags, its test results, its
known differences from the official image) are not here: they are in that image's
`BUILD.md` and `TESTING.md` under `images/`. The component directories `images/`,
`evals/` and `cve-repro/` each have a short `README.md` with their file layout and
commands; everything they need explained is on these pages.

## Pages

| Page | What it covers |
|---|---|
| **How it works** | |
| [how-it-works/image-layout.md](how-it-works/image-layout.md) | The directory contract of an image, with nats as the worked example; runtime user and low ports |
| [how-it-works/build-receipt.md](how-it-works/build-receipt.md) | `BUILD.md`: source and base pinning, toolchain, flags; what "reproducible" covers |
| [how-it-works/testing.md](how-it-works/testing.md) | The three gates: functional suite on hardened and vanilla, upstream suites and their state, contract tests |
| [how-it-works/cve-comparison.md](how-it-works/cve-comparison.md) | How hardened and upstream images are compared, and why that is easy to get wrong |
| [how-it-works/distroless-runtime.md](how-it-works/distroless-runtime.md) | The no-shell runtime of the Go images; the state of the C and C++ images |
| [how-it-works/versioning.md](how-it-works/versioning.md) | Branch directories, naming, patch bumps, new branches, end-of-life branches |
| **Guides** | |
| [guides/build-and-test-an-image.md](guides/build-and-test-an-image.md) | Walkthrough on nats: build, test, upstream suite, scan, compare, clean up |
| [guides/onboard-a-new-image.md](guides/onboard-a-new-image.md) | Overview of adding an image: steps, gates, what "done" means |
| [guides/nightly-factory.md](guides/nightly-factory.md) | The maintenance loop: version watch, CVE sweep, bumps, remediation, dry run |
| **Automation and evidence** | |
| [skills-and-evals.md](skills-and-evals.md) | The five agent skills and the harness that measures them |
| [evals-reference.md](evals-reference.md) | Reference of the eval harness: scorer checks, commands and options, recorded files, scorer validation, adding a case, limits |
| [cve-reproduction.md](cve-reproduction.md) | Reproducing a CVE on the upstream image and on the hardened one: arms, verdicts, classes, rules |
| [results.md](results.md) | The dated measurement of the whole catalog |
| **Context** | |
| [image-selection.md](image-selection.md) | How the 21 images were chosen; the Docker Hub popularity snapshot |
| [roadmap.md](roadmap.md) | What the repository does not do yet |
| [lessons-learned.md](lessons-learned.md) | Seventeen engineering lessons, each tied to a file |

## Reading order

- **Evaluating the project:** [image-layout](how-it-works/image-layout.md), then
  [testing](how-it-works/testing.md) and
  [cve-comparison](how-it-works/cve-comparison.md), then [results](results.md) and the
  [roadmap](roadmap.md).
- **Trying it:** [build-and-test-an-image](guides/build-and-test-an-image.md). It needs
  Docker, Make, Python and Trivy.
- **Contributing an image:** [build-receipt](how-it-works/build-receipt.md),
  [versioning](how-it-works/versioning.md),
  [onboard-a-new-image](guides/onboard-a-new-image.md), then the skill it points to.
  The rules for a change are in [CONTRIBUTING.md](../CONTRIBUTING.md).
- **Maintaining the catalog:** [nightly-factory](guides/nightly-factory.md) and
  [skills-and-evals](skills-and-evals.md).

## Conventions used in these pages

- **Hardened** is the image built here from source; **vanilla** is the official upstream
  image with labels and, in most version directories, a `HEALTHCHECK` added; a
  **version directory** is `images/<name>/<branch>/`.
- Every command is written to run from the repository root.
- Every count is followed by the command that produces it, or is in a dated table that
  names the scanner version. Counts of findings change when the vulnerability database
  changes; treat them as snapshots.
