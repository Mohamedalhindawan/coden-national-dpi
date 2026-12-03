# P1 skill catalog regression evidence | 2026-12-03

Candidate: [7cef225dc590435e5e1b2cbe3c7093dc797ea5ee](https://github.com/Mohamedalhindawan/coden-national-dpi/commit/7cef225dc590435e5e1b2cbe3c7093dc797ea5ee). Baseline: [15c74d925956731872e40a7bc13ca22162215aaf](https://github.com/Mohamedalhindawan/coden-national-dpi/commit/15c74d925956731872e40a7bc13ca22162215aaf).

A fresh isolated Python test process used the pinned skill catalog, manifest, six documents, and operator quickstart. Documents were treated as data, not executed or loaded by an agent. No dependencies were installed.

| Run | Passed | Errors | Total |
| --- | ---: | ---: | ---: |
| Baseline | 10 | 2 | 12 |
| Candidate | 11 | 2 | 13 |

Both runs report the identical two environment errors: `test_failed_skill_write_rolls_back_only_owned_staging` and `test_stage_only_reviewed_text_into_empty_private_workspace`. The available temporary directory was within a Git-marked path and the existing guard correctly refused staging. This is not a green full suite; rerun those two tests with an approved private temporary directory outside a Git tree. The nested duplicate-permission test passed. A local mutation check confirmed that it fails when duplicate-key protection is replaced. No changes to runtime policy or approvals.

## Baseline CI cross-check

The exact baseline's [GitHub Actions job](https://github.com/Mohamedalhindawan/coden-national-dpi/actions/runs/45907501274/job/140207656902) logged both staging test methods as `ok` and completed its contract-tests job successfully. This independently confirms the baseline passes these cases in hosted CI despite their refusal of the local temporary path. The test-only candidate has no Actions run recorded for its head in the check on 2026-12-03. Do not transfer the baseline CI result to the candidate.
