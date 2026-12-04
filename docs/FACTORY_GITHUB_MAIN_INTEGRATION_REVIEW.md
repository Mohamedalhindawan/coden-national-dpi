# GitHub-native base integration — proposed, review only
Base: ca1eb4e728a8bd09552d8d4b8fdc9594ea5a862a. Reused reviewed configurations from PR #230 at f9ed919c3c5f9e69f0148421eff8db5835334c52, separated from the stacked OpenHands runtime branches. No candidate runtime, dependency lock, OS image, factory code, or release gate changed.
- Dependabot: Actions-only monthly proposals; at most two open PRs; not auto-merged.
- Copilot: repository instructions and two read/search-only proposed profiles; no engine entitlement or activation implied. Verify tool support in the actual client; no paid invocation.
- Issue form and PR template: preserve scope, tests, synthetic data and admission boundaries.
- Readiness monitor: weekly Monday 05:23 UTC on main after reviewed adoption; manual dispatch on main; scoped PR smoke test uses three read-only lanes.
- Actionlint: same-repository PRs targeting main and changing workflow YAML; exact attested tool; bounded offline non-root static lint, no candidate execution; no ShellCheck/Pyflakes. Previously validated 82 workflow files in PR #230, not a test result for this branch.
- Intake: replace floating action tags with existing reviewed SHA pins, disable persisted checkout credential. No new package or API usage.
No merge, deployment, account setting changes, additional spend, new release or agent invocation. #162/#209/#213 remain mandatory; separate review branch is not approval. Codespaces, Projects, runner registration, package publication, agentic compiler admission and Copilot activation remain gated. Review actual CI results before owner decision.
