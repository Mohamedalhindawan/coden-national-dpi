# GitHub activation decision checkpoint — 2026-12-05

Evidence-only PR #235. No runtime authorization. Keep candidate Draft.

## gh-aw alternative
- Immutable upstream prerelease v1.4.6 (source 79cfc942b7f16ca851047a70edb151279523d6c6; Linux amd64 SHA256 1de61b3934ddfd74b5948f1395867cac487bdbf8b9388b683c9e9a8544fbb262).
- Binary Go build metadata, exact checksums and third-party vulnerability scan 66/66 passed (47429341477). OSV stdlib lookup returned 0 records with positive control; static ELF no INTERP/NEEDED (47430507827). Source notices acquired 66/66 (47431121148): archive and 75 individual file digests verified, 58 unique contents. Unclassified YAML label traced to exact NOTICE. These are review evidence, not independent legal approval or SLSA.
- Do not repeatedly rerun successful trials or add new speculative PRs. Next decision is explicit acceptance/rejection of prerelease and documented independent technical and legal/security dispositions. If accepted, separately authorize bounded compiler-only synthetic smoke test, no engine invocation. A subsequent engine test requires entitlement, verified no additional spend and isolated scope; no unrestricted writes or secrets.

## Native control plane
- main 43c9f7317da303a823ab2a791cb37e9bdba204a8: eight workflow files. Manual readiness run 47430696931 (3/3) and artifact monitor run 47430603705 (9/9, 14/14 metadata available) passed. Scheduled execution not observed yet.
- Existing GitHub connector does not expose account billing, Projects creation, Codespaces provisioning, runner registration, or workflow dispatch. Assignees listing endpoint rejected, so Copilot eligibility unknown; repository admin permission does not prove access or entitlement.
- Owner account: confirm Copilot eligibility and remaining bundled AI credits; budget settings must stop usage at limit. See https://github.com/settings/copilot and https://github.com/settings/billing. Copilot cloud/agentic workflows consume credits. No agent invocation or new paid plan until allowance verified and policy permits.
- Codespaces: use existing included quota only, stop/delete unused disposable environments; https://github.com/codespaces. No production secrets, privileged mounts or unadmitted runtime.
- Projects: use existing account board or create one, link #162, #209, #213, #229, #230, #235; no duplicate task issues. https://github.com/Mohamedalhindawan?tab=projects
- Self-hosted runners: public repository requires separate disposable isolated host and approval; never attach personal/production host. No runner registration performed.
- Packages/GHCR and Releases: blocked until actual admitted build, independent validation and owner publication approval. No publish permissions added.

The first factory self-development task remains #209, after #162 qualification. Do not assign that blocked task to a cloud engine as a substitute for official local-model OpenHands. No paid APIs; build_authorized=false; release_authorized=false.
