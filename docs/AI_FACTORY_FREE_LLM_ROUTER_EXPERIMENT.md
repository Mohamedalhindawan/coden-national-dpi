# Optional FreeLLMAPI experiment for CODEN AI Factory

**Status:** opt-in developer experiment only. This is not deployed, not enabled by GitHub Actions, and not a bypass for Codex Cloud usage limits.

## Decision

Use **FreeLLMAPI** as the single optional, self-hosted model router for local **Codex CLI** experiments. Do **not** stack OmniRoute in front of it: both perform model routing, and a second hop adds complexity without a demonstrated benefit. Keep existing CODEN model gateway decisions unchanged until a measured comparison is reviewed.

Official upstream: https://github.com/tashfeenahmed/freellmapi (MIT; upstream states it is for personal experimentation, not production).

## Developer setup (separate from GitHub)

1. Review the upstream source, security and provider terms before installing. Run FreeLLMAPI on a **trusted local development machine** following its official installation instructions. Do not execute an unaudited remote install script.
2. Add only developer-owned API credentials in the local FreeLLMAPI dashboard. Never put keys in Git, PRs, issues, CI logs or the CODEN repository.
3. Confirm the local service is reachable at `http://127.0.0.1:3001/v1/models` using its documented authorization method.
4. Follow the **upstream Codex CLI client guide** to configure its Responses API endpoint (`/v1/responses`) and a compatible model. Prefer its documented `launch-codex` flow, which avoids storing credentials in configuration files. Check CLI and router version compatibility.
5. In an isolated synthetic-data test project, verify one read-only prompt, one tool-call round trip, and one intentional rate-limit/fallback. Inspect logs for secret exposure. Disable the integration if tool-call or response formats fail.
6. Record observed latency, errors, model identity and provider terms. Obtain explicit approval before using this integration for a shared CODEN environment.

## Boundaries

- **Codex Cloud** (ChatGPT browser) cannot be reconfigured by this repository file; its usage quota remains independent.
- FreeLLMAPI's free providers have variable quotas, availability, tool support and terms. Do not assume any published aggregate token estimate is a guaranteed entitlement.
- Keep the router bound to loopback for experiments. No public port, no production PII, no government or financial data.
- No CI job should call free external LLM providers by default. Tests must be deterministic and run offline.
- This guide adds **no live integration**, credentials, paid service, deployment, or permissions.

## Acceptance checklist before any future runtime integration

- [ ] Owner confirms which developer machine/environment runs Codex CLI
- [ ] Router and CLI versions pinned and reviewed
- [ ] Responses API streaming/tool-calling contract test passes
- [ ] Rate-limit fallback and timeout behavior tested
- [ ] Provider terms and data-handling reviewed
- [ ] Local secrets and log redaction verified
- [ ] Explicit human approval for any shared or production use

## 12 December 2026 — alternate router qualification (proposed, disabled)

Owner requested evaluation of FreeLLMAPI or OmniRoute. Prefer **OmniRoute as the next isolated candidate**, retaining FreeLLMAPI as a personal experiment only. Do not stack gateways or change the active model policy. This proposal supersedes the earlier preferred candidate only if approved; it does not admit a runtime.

Source pins inspected:
- [OmniRoute README](https://github.com/cheaper-inference/OmniRoute/blob/68b36bec98bfa031d391f89472a7f9b1d0182e0d/README.md), MIT metadata, default branch release/v3.8.56.
- [OmniRoute app-server guide](https://github.com/cheaper-inference/OmniRoute/blob/68b36bec98bfa031d391f89472a7f9b1d0182e0d/docs/guides/CODEX-APP-SERVER-PROVIDER.md). Reject OAuth session replay and credential transfer; evaluate only official, authorized authentication in a separate host. No shared auth.json mount or proxy of signed-in account tokens for this pilot.
- [FreeLLMAPI README](https://github.com/tashfeenahmed/freellmapi/blob/dc8228cd45f498ffe37f20920af480207cc3745e/README.md), MIT metadata, personal experimentation only.

Existing offline preflight reused on main 8bf8bdb4d8465c89e456c928c886d63fad6133f3: router_preflight.py blob ad59b39700ab96a119ce0719dd6bc82334b64c02; router_smoke.py blob b139a37ee9b5c9d33565b355f2e50d21ef9ed30b. Both copied and independently git-hash checked before execution. Five cases observed with Python:
- OmniRoute loopback port 20128, responses, synthetic-placeholder: exit 0.
- FreeLLMAPI loopback port 3001, responses, synthetic-placeholder: exit 0.
- Remote HTTPS endpoint: exit 1.
- Empty model: exit 1.
- Chat-only API style: exit 1.

These are configuration-only results, not network, model, tool-call or provider availability tests. A placeholder is NOT a real model ID.

Admission remains BLOCKED until a suitable authorized host, pinned reviewed runtime/dependency/license inventory, permitted provider account and actual zero-cost quota, privacy/terms review, isolated synthetic Responses streaming/tool-call test, bounded fallback, and independent evidence are available. Default deny all paid routes, token replay, public endpoints, credential harvesting, and quota evasion; never send repository or user data to an unapproved model. Prefer one authorized official integration. Do not modify #162 or dispatch SELF-001. No install, secrets, external model calls, paid API, CI behavior changes, deployment or runtime authorization in this review.
