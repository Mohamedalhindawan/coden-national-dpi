# CODEN v4.0 — OpenAI-native transition review

Status: proposed policy transition, owner-selected strategy recorded in #213; no live admission or spending authorization.

## P0 acceptance sequence
1. Review #239 at exact head c4f7454ce5370dfbe35cf5a747929f3c48caef2b. The supplied SQL transport is offline, synthetic, review-only, not a model identity attestation. CI evidence: 48366434070 (197 tests, one skipped), 48366434128, 48366434044. Independent review and acceptance are outstanding.
2. Codex supervised pilot: owner-authenticated official Codex session, pinned checkout, synthetic task, isolated workspace, restricted tools/network, no secrets or production data, explicit task/time/usage limits, no paid API. Capture task contract, exact diff, before/after tests, commit and review receipt. No unattended scheduling, auto-merge or self-approval.
3. Map existing #162 controls to the actual Codex execution boundary (identity, isolation, resource limits, network, data handling, cleanup). OpenHands-specific controls remain binding for that historical runtime; no false pass or waiver. Obtain scope-specific acceptance before expanding.
4. Reconcile #209 with current main and reviewed candidate; exact queue-alert source/test paths are not present on observed main; identify an existing candidate containing them before dispatch. Reuse its narrow regression acceptance intent. Do not claim SELF-001 completed.
5. Require main protection and appropriate independent review before promotion. Observed branch metadata protected=false and rulesets empty; administrative read returned 403, so verify settings with owner. Keep PRs draft until required review. Public repo: synthetic data only; no secrets, customer data or privileged runtime evidence.
6. Preserve all older evidence; classify historical work using the accompanying snapshot. No mass closure, deletion, merge, execution or dependency changes based on titles alone. Expiring artifact metadata is recorded; archive-byte retention needs a separately authorized safe storage path.

## Reuse mapping
Cognitive: Codex + task contracts; Engineering: phase_zero/project/safe_runner; Discovery: existing adoption registry; Knowledge/skills: AGENTS.md and existing skill candidates; Evolution: reviewed regressions and checkpoints; Assurance: review gates, CI and CODEN Cloud MCP (metadata only); Product: existing Tamam prototype. These are candidate mappings, not seven independently operational engines.

## Spending and execution
Plus first; no GPU, VPS, external providers or paid APIs. No automatic policy modification, merge, release or privilege expansion. Keep previous constraints until reviewable amendments accepted. Official Codex usage is subject to plan limits. GitHub Actions is bounded execution, not a persistent server.
