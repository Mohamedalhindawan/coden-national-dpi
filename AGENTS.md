# Instructions for AI coding agents working in CODEN

## Project context
**CODEN AI Factory approved planning baseline:** [CODEN AI Factory Master Plan v1.0](docs/CODEN_AI_FACTORY_MASTER_PLAN_v1.0_APPROVED.md) — 80 sections in 26 parts, founder-approved as an **internal plan**, frozen by [decision record](docs/decisions/CODEN_FACTORY_V1_0_FOUNDER_APPROVAL.md). Its approval **does not authorize production**, change running agent privileges, merge Draft PRs, access citizen data, spend money or waive independent testing. Preserve v1.0 and open a new version for substantive changes. This factory-specific plan supplements rather than replaces the broader CODEN master guide.

**Master guide:** See [CODEN_MASTER_ENGINEERING_PLAYBOOK.md](CODEN_MASTER_ENGINEERING_PLAYBOOK.md) for the complete vision, 31-sector/DPI scope, agent workflow, safety gates, and implementation status.

**Visual documentation skills:** For playbooks, architecture diagrams, dashboards, proposals, and PDFs, follow [skills/visual-documentation/README.md](skills/visual-documentation/README.md) and the relevant skill file. The owner-approved CODEN reference image is the visual source of truth; do not substitute a generic brand.

CODEN is a proposed Yemeni GovTech / Digital Public Infrastructure project. Tamam is a prototype citizen-facing super-app. This repository is a prototype and planning workspace, not an approved government production system.

## Rules
- Start by reading `README.md`, relevant files under `docs/`, the target code, and tests.
- Work on one small, clearly scoped task at a time.
- Follow test-driven development: add or update tests first for behavior changes, run them to confirm the expected failure when feasible, implement the smallest change, then run the full relevant test suite.
- Never claim tests passed unless they were actually executed and the result was observed. If execution is unavailable, say so clearly and provide the exact command to run.
- Use synthetic/demo data only. Never add real citizen, beneficiary, identity, financial, or health data.
- Never add API keys, passwords, access tokens, private keys, or production secrets to source files, issues, logs, or commits.
- Do not make automated eligibility decisions or represent a demo request as an official benefit application.
- Keep the prototype's Arabic language and right-to-left layout intact unless a task explicitly changes this requirement.
- Prefer accessible, responsive, minimal dependencies and secure defaults.
- Explain changes and limitations in plain Arabic where practical.

## Human approval required
Do not independently deploy to production, change identity or payment rules, decide benefit eligibility, modify security controls, spend money, add paid services, or merge high-impact changes. Prepare a reviewable patch or pull request instead.

## CODEN AI Factory V6 sessions
- Resume the existing CODEN-SELF-001 mission under the owner's R2 directive. Work exclusively on the factory. Preserve all product assets until the owner explicitly changes scope.
- Read the newest verified `docs/evidence/CODEN_V6_*CHECKPOINT_*.json` by UTC timestamp. Check its base, draft heads, decisions and private receipt pins before selecting the next task. Keep live state out of this file.
- Use Codex as the engineering engine. Reuse the reviewed queue, sandbox and GitHub evidence tools. Never replay completed work or infer permission to run from a checkpoint, installed tool or passing test.
- Keep pilot admission, independent review, usage limits and human integration decisions separate. Require explicit authorization for additional spending. No self-approval or changes to the factory's own controls.
- Report supervised tasks, automated dispatch and elapsed continuity separately. Keep the V6 plan, R2 operational gates and cloud configuration versions distinct.

## Current prototype constraints
- The Tamam demo is a static client-side prototype.
- Submissions remain in browser memory and disappear on refresh.
- No backend, database, authentication, or server submission is currently provided.
- Existing contract checks are under `tests/`; the GitHub Actions workflow is `.github/workflows/prototype-checks.yml`.

## Completion report
For each task, report:
1. What changed (file paths).
2. Tests actually run and exact outcomes.
3. Security/privacy considerations.
4. Known limitations and next step.
