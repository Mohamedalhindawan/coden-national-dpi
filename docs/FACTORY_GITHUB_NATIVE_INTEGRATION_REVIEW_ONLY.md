# GitHub-native acceleration — review-only integration
## Scope and verification
Existing PR #230 has proven the seven-lane artifact monitor, 671/672 passing contracts, and exact synthetic receipt retention. This candidate refactors the six metadata lanes into one local reusable workflow; enables a branch-limited exact-lock-key pip download cache (hash verification remains mandatory); pins the three formerly floating intake action references to already-used repository commits; adds a one-shot public-repository CodeQL Python/JavaScript and Dependency Review matrix; prepares Dependabot Actions-only monthly proposals and Copilot repository instructions.
No stable branch merge, CodeQL alert/database upload, paid API, package publication, release, local runner enrollment, agent assignment, scheduled run, deployment or runtime admission. Dependabot configuration and Copilot instructions are draft branch files, not activated account services.
## Remaining external control-plane work
- Dependabot: review and adopt configuration on default branch; no auto-merge.
- Code scanning: evaluate local scan results before enabling alert publication/default setup.
- Copilot cloud agent: verify entitlement, budget and repository access, then assign a bounded issue only if authorized and no additional cost.
- Agentic Workflows: official github/gh-aw release v1.2.2 observed; evaluate engine entitlement, exact compiler/actions provenance and dry-run only; do not compile or dispatch an unreviewed agent workflow.
- Codespaces: verify quota and approved immutable devcontainer image before provisioning.
- Projects: create/link board from existing #213/#162/#209 after verifying project API access.
- Packages/GHCR and Releases: wait for admitted, reproducible and reviewed actual build outputs; never publish quarantine bytes or label fixture output as release.
- Self-hosted runners: require operator-managed isolated hardware, scoped runner group and verified cleanup; never enroll an unrestricted personal device.
- Scheduled workflows: require bounded, approved schedule and default-branch adoption; GitHub Actions is not a persistent runtime.
All #162/#209/#213 gates remain in force. Review only.
