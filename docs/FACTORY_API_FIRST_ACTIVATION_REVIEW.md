# CODEN API-first activation — owner-directed candidate, 2026-12-09

Status: REVIEW ONLY / BLOCKED FOR LIVE EXECUTION. Owner requested transition to API-first and CPU VPS. This is not a deployment, spending approval, provider admission or change to live controls. Existing #162, #209, #213, R5 restrictions and release_authorized=false remain in force.

## Adopt existing components first
- Keep existing ai_factory/runtime_contract.py, recovery_policy.py, budget_guard.py, durable_queue.py, project.py and the current GitHub evidence monitors. The companion configs/model_recovery.api-first.example.json is a disabled credential-free example using the existing schema, not a service configuration. Its zero cost is a deny-by-default placeholder, not a claim of free provider usage.
- Prefer one official API provider initially (OpenAI candidate), with LiteLLM and OpenHands as independently admitted upstream candidates from configs/factory_components_proposed.json. Do not duplicate the router, queue or agent framework. Avoid GPU provisioning. Keep local Qwen as optional fallback only after qualification.
- VPS candidate: Ubuntu LTS, CPU only, 8 vCPU/16–32 GiB RAM, 200–400 GB NVMe, no public agent or database ports. Exact provider, region, cost, owner account and access are pending. Do not purchase or provision automatically.

## First bounded live pilot (not authorized by this file)
1. Record scoped policy amendment permitting official API transport for synthetic tasks only, provider account/region eligibility, data retention and usage rights; record an explicitly approved per-run and monthly cost ceiling. Select exact supported model and current prices; no subscription-cookie transport or quota bypass.
2. Obtain owner-controlled project key via provider secret management; never commit it, print it, or pass it into generated code. Restrict egress to approved API endpoints via controller; isolated candidate has no network, secrets, host socket or production mounts. No private/citizen data.
3. Admit exact upstream version and immutable image, verify transitive license/SBOM/security, CPU/RAM/PID/disk/wall-clock caps and cleanup. Reuse existing sandbox and test evaluator. Existing R5 evidence is not admission for any replacement.
4. Implement or adopt a separately reviewed official inference adapter producing the existing runtime request/report schemas. Existing phase_zero Codex artifact reader only reads completed artifacts; it does not start inference. Implement real-time fail-closed token/cost reservations before requests, accounting for retries/concurrent calls; post-hoc budget_guard/runtime_contract are not spend enforcement. No automatic retries for initial pilot.
5. Select one synthetic task with disjoint visible and held-out tests; one bounded attempt. Capture sanitized model ID, usage, actual cost, output SHA-256, isolation evidence, logs and independent test results. Return review artifact only; no merge/release/deployment.
6. After independent technical acceptance and owner scope-specific authorization, qualify OpenHands multi-file synthetic session per #162; then separately qualify SELF-001 per #209. Only afterward consider scheduled work, one gateway, n8n (license review), PostgreSQL, monitoring and product loops.

## Offline check (no network, no spending)
From repository root:
```sh
python -m unittest discover -s tests -p 'test_runtime_contract.py' -v
python -m unittest discover -s tests -p 'test_recovery_policy.py' -v
python - <<'PY'
import json
from ai_factory.recovery_policy import plan_recovery
with open('configs/model_recovery.api-first.example.json') as f:
    c = json.load(f)
r = plan_recovery(c['observation'], c['task'], c['routes'], failed_provider=c['failed_provider'])
assert r['decision'] == 'pause' and r['execution_authorized'] is False, r
print('disabled API route: fail-closed')
PY
```
This example does not execute a model, change provider admission, or test live billing or isolation. Verification pending actual CI/operator execution. Preserve all existing successful evidence; do not rerun consumed one-time tests.

## Current blockers
No accessible provisioned VPS or secret-backed official provider connection has been verified. No actual API adapter, runtime admission, live inference or autonomous self-development is claimed. Proposed budget remains unapproved for transactions. Never interpret the example or draft PR as authorization to spend or deploy.
