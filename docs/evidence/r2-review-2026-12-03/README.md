# CODEN R2 | review-only evidence | 2026-12-03

No build, installation, runtime, merge, or release authorization. The active decision is [#162](https://github.com/Mohamedalhindawan/coden-national-dpi/issues/162), with the candidate at [PR #212](https://github.com/Mohamedalhindawan/coden-national-dpi/pull/212) head `7d66a6c1293f4e02f191badc7e0cc08492765abe`.

| File | What it establishes |
| --- | --- |
| [Historical reconciliation](historical-reconciliation.csv) | 123 exact package identities matched; 123 METADATA and 152 notice payload hashes rechecked. The evidence archives contained no corresponding wheel binaries. |
| [Missing wheel inventory](missing-wheel-inventory.csv) | Exact filenames, sizes and SHA-256 for the 123 payloads not found in the inspected archives; not an acquisition list or approval. |
| [Platform and intake check](platform-and-intake-check.json) | Static filename-tag compatibility; the current scanner's cap is lower than two individual wheel sizes. Not an actual installation or load test. |

The earlier [GitHub Actions run](https://github.com/Mohamedalhindawan/coden-national-dpi/actions/runs/46092068616) built synthetic fixtures only. No live OpenHands session is claimed. Raw archives, binary packages and unapproved candidate patches are not distributed with this checkpoint.

Next: use the historical evidence to narrow any justified byte-recovery scope, obtain independent review of exact inputs and runner, and wait for an approved isolated target build. The first synthetic live-agent task is separately gated in [#209](https://github.com/Mohamedalhindawan/coden-national-dpi/issues/209).
