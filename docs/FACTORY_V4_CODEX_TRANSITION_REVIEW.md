# CODEN v4.0 — OpenAI-native transition review

Status: proposed policy transition, owner-selected strategy recorded in #213; no live admission or spending authorization.

## P0 acceptance sequence
1. Review #239 at exact head c4f7454ce5370dfbe35cf5a747929f3c48caef2b. The supplied SQL transport is offline, synthetic, review-only, not a model identity attestation. CI evidence: 48366434070 (197 tests, one skipped), 48366434128, 48366434044. Independent review and acceptance are outstanding.
2. Codex supervised pilot: owner-authenticated official Codex session, pinned checkout, synthetic task, isolated workspace, restricted tools/network, no secrets or production data, explicit task/time/usage limits, no paid API. Capture task contract, exact diff, before/after tests, commit and review receipt. No unattended scheduling, auto-merge or self-approval. The owner's 2026-12-22 decision in #213 removes a second-human-review prerequisite for this single pilot only; the owner retains final decision authority, and independent technical validation remains mandatory.
3. Map existing #162 controls to the actual Codex execution boundary (identity, isolation, resource limits, network, data handling, cleanup). OpenHands-specific controls remain binding for that historical runtime; no false pass or waiver. Obtain scope-specific acceptance before expanding.
4. Reconcile #209 with current main after pilot admission. The existing queue-alert source and test are present and remain unchanged; preserve the narrow test-only regression scope and do not dispatch before the pilot gate. Do not claim #209 completed.
5. Require main protection and appropriate review before promotion. Ruleset listing returned empty; branch-protection read returned 403 to this integration, so protection and required checks remain unverified and must be confirmed by an authorized owner. Keep PRs draft until required review. Public repo: synthetic data only; no secrets, customer data or privileged runtime evidence.
6. Preserve all older evidence; classify historical work using the accompanying snapshot. No mass closure, deletion, merge, execution or dependency changes based on titles alone. Expiring artifact metadata is recorded; archive-byte retention needs a separately authorized safe storage path.

## Reuse mapping
Cognitive: Codex + task contracts; Engineering: phase_zero/project/safe_runner; Discovery: existing adoption registry; Knowledge/skills: AGENTS.md and existing skill candidates; Evolution: reviewed regressions and checkpoints; Assurance: review gates, CI and CODEN Cloud MCP (metadata only); Product: existing Tamam prototype. These are candidate mappings, not seven independently operational engines.

## Spending and execution
Plus first; no GPU, VPS, external providers or paid APIs. No automatic policy modification, merge, release or privilege expansion. Keep previous constraints until reviewable amendments accepted. Official Codex usage is subject to plan limits. GitHub Actions is bounded execution, not a persistent server.

## GitHub-side V6 readiness audit — 2026-12-22

- Main is `35a326ae8176975334f01e00e3ee4dacbd767ade`; #258–#261 are integrated, with 11 successful pre-merge workflow runs and a successful post-merge Prototype checks run. Their implementations are not repeated here.
- Existing CI, dependency review, daily evidence metadata monitor, weekly readiness status, Dependabot's monthly Actions-only proposals, and read-only workflow permissions are retained. The evidence monitor's scheduled failure is a real missing-evidence signal: three of its nine pinned source runs currently expose no artifacts. Do not suppress the failure or replace those historical bytes.
- No CodeQL workflow or code-scanning analysis was present in the default-branch tree. This branch adds a pinned, read-only CodeQL workflow for Python and JavaScript/TypeScript with weekly and PR/push scans; it does not make these checks required. The repository API reports secret scanning disabled; enabling it is an owner/admin setting and is not changed here.
- GitHub reported no Dependabot alerts. Rulesets were empty; the branch-protection endpoint returned 403 to this integration, so branch protection, required checks, and repository Actions permissions cannot be certified from this session.
- The latest V6 checkpoint records Codex `account/rateLimits/read` as `account_read_failed`, with included usage unknown and no authenticated worker turn. Repository changes cannot repair or verify owner authentication, entitlement, or allowance. An authorized Codex environment must establish these before any pilot.
- #209 remains blocked. Its queue-alert regression scope stays limited to the existing test file after pilot admission; no task was dispatched. External product work, automatic dispatch, merge, deployment, release, and additional spending remain disabled.
