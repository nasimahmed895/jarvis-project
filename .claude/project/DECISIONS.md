# Decisions (ADRs)

Format per decision:
## <id> — <title>
Context:
Decision:
Consequences:

## D-001 — DIY thin provider layer, not LiteLLM
Context: Only Gemini is wired live; core/llm_client.py is dead (no callers, verified by grep). Need Claude/OpenAI/Gemini with manual/auto/rotation/fallback/cross-verify on an 8GB M1.
Decision: new core/providers/ package, one adapter per vendor, anthropic + google-genai SDKs (already installed, lazy import), OpenAI via requests (SDK not installed). Keys from env only.
Consequences: no new dependency; ~1k LOC to own and test. Revisit if provider count grows.

## D-002 — Do not use the production Gemini key for tests
Context: config/api_keys.json holds the app's own key; charter requires test credentials separate.
Decision: adapters read GEMINI_API_KEY (env) only; live tests/bench skip if unset.
Consequences: live Gemini benchmarks blocked until owner supplies the temporary key. Owner must revoke it at the end (deleting the env var does not revoke it).

## D-003 — Tests restored from git history
Context: commit 38fa749 deleted all 104 test files while its message mentioned only market tests.
Decision: restore tests/ + pytest.ini on dev branch (793 pass baseline) so regressions are measurable.
Consequences: owner should confirm the deletion was unintended before merge.

## D-005 — Business Manager = roles on the existing brain, advisory-first, B0 hardening first
Context: new core requirement (3 modes, 9 agents, workspaces, connectors, approvals, KPIs). Opus review of v1 design found the base cannot yet carry it (scheduler unwired, one-slot confirm, worker ignores pending, finance auto-run, no mode switch).
Decision: see BUSINESS_MANAGER_DESIGN.md v2. Roles not agents; KPIs computed by code, narrative via slots; one workspace + 3 roles first; no callable connector stubs; isolation is logical only; B0 (hardening/wiring) precedes any business feature.
Consequences: first business-visible output is ~2 cycles away; B0 also improves Personal mode.

## D-004 — Cycle-1 scope
Decision: Phase 0, 1(partial), 2, plus high-severity safety fixes. Phases 3-8 are planned, not implemented. Trust-mode policy and Android/connectivity left for owner approval.

## D-006 — Trust mode becomes consent-only (cycle 2)
Context: trust bypassed shell/python/email/form gates and the model could enable it. Owner directed "fix the Trust Mode security risks".
Decision: trust skips only first-touch browser/camera/screen consent; enabling it needs HUD confirmation; ignored in unattended steps; no lasting grant. Old tests that encoded the bypass were rewritten (not loosened).
Consequence: more prompts with trust on (intended). Owner may later add a separate, explicit, per-tool allowlist if wanted.

## D-007 — Owner-cancelled goals close as CANCELLED (cycle 2)
Decision: even if every criterion holds, a cancelled run is CANCELLED with evidence listed; an already-finished task keeps its real outcome.

## D-008 — Live tests are opt-in and key-safe (cycle 2)
Decision: `tests/live` runs only with `JARVIS_LIVE=1` + keys (env or `JARVIS_LIVE_ENV_FILE`), $0.50 cap, evidence log without prompts/keys.

## D-FB-01 — Facebook Pages via official Graph API only, as one grouped `facebook` tool (2026-12-01)
Decision: reuse the Gmail connector pattern (connectors.json provider none|sandbox|meta, Keychain tokens, approval.require, taint). Publishing only from stored drafts, fingerprint-bound HUD approval, atomic claim, never retried, unknown outcome locks the draft. Dry-run default ON for the real provider. No personal profile / Groups / Marketplace / personal Messenger automation (no official API).

## D-FB-02 — Remembered browser approvals on facebook.com left unchanged by default (2026-12-01)
Decision: added opt-in `standing_excluded_hosts` (config/approval_policy.json) instead of changing the owner's recent, test-pinned behaviour. Security audit rates the default HIGH; recommendation to owner: enable for facebook.com, messenger.com. Pending owner.
