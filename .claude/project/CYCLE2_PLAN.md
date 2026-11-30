# Cycle 2 — Make the Goal Acceptance Engine operational and safe

Branch: `dev/cycle-2-hardening` (from `dev/cycle-1` @ 0a5a842). Protected original
`jarvis-project` (agentick-mode @ 38fa749) is not touched.
Status labels: NOT IMPLEMENTED / IMPLEMENTED / VERIFIED (tested, mocks) / LIVE-TESTED (real provider call observed).

## Inspection findings (verified by reading the code, not claimed from earlier reports)

| # | Finding | Evidence |
|---|---------|----------|
| F1 | The **model can enable trust mode itself**: `browser_control(action="trust_me", mode="on")` persists `jarvis_trust_me` with no gate; `trust_site` likewise. | actions/browser_control.py:2632, 2703 |
| F2 | Trust mode skips `_gate_sensitive` (fill_form, download) and vision-stream consent. Remote/worker/goal-run calls reach it. | browser_control.py:2256, 2290; main.py:1540 |
| F3 | `finance` and `crm` handlers never call `approval.gate()`. `delete_expense`, `pay_bill`, `delete_contact` run immediately for the voice model, the worker and goal runs. | actions/finance.py, crm.py; only form_fill calls gate |
| F4 | `payment confirm` trusts a model-written `confirmed_by` string; classification has no per-verb levels for `payment`. | actions/payment.py:127 |
| F5 | `tasks.cancel_task` flips rows only. It does not (a) cancel the in-flight asyncio step, (b) revoke pending approvals, (c) fire terminal listeners. A goal whose task was cancelled stays `executing` until restart. | core/tasks.py:448, core/worker.py |
| F6 | `_maybe_finalise_task`: a task with cancelled + done steps is finalised **"done"** (cancel overwritten). A running step finishing after cancel overwrites `cancelled` with `done`. | core/worker.py:687-697 |
| F7 | A cancelled task's parked approval can still be approved on the HUD and the action then runs. | core/confirm.resolve has no step/task liveness check |
| F8 | Dashboard "stop" only sets task status; same defects as F5. There is no `goal cancel` action. | dashboard/server.py:1084 |
| F9 | `router_provider=None` in main.py: judged criteria can never be verified in the app; `criteria derivation` uses core.gemini unless `use_router_for_agents`. | main.py:2973 |
| F10 | No live provider call has ever been made. Model ids/prices are unverified. | KNOWN_LIMITATIONS.md |

## Prioritised work, with measurable acceptance criteria

P0 — safety (blocks everything else)
- **S1 Trust mode** (F1, F2). AC: (a) a model/worker/goal-driven call can never turn trust on or add a trusted site (it parks behind a HUD confirmation or is refused when no HUD); (b) trust never skips `_gate_sensitive` for download/fill_form and never applies inside a worker step or goal run; (c) trust never affects `confirm.request`; (d) existing consent-only behaviour (browser access, camera/screen consent) is preserved for interactive use; (e) >= 10 regression tests, each failing on the old code.
- **S2 Finance/CRM/payment gating** (F3, F4). AC: `delete_expense`, `pay_bill`, `delete_contact`, `payment confirm` perform NO write unless a HUD confirmation is accepted; headless = refused, nothing changed; worker step parks as awaiting_user; denial/expiry leaves data intact; approval bound to the exact args (a different id cannot ride an approval). Table-driven test over every LVL3 verb; DB row counts asserted before/after. `confirmed_by` is no longer proof of anything.
- **S3 Cancellation lifecycle** (F5-F8). AC: cancelling a task (agent tool, dashboard stop, goal cancel) (1) cancels the in-flight step, (2) expires its pending approvals so a late HUD click runs nothing, (3) never finalises as done, (4) closes the owning goal run immediately (<1 s, no restart) with an honest status, (5) is idempotent, (6) a `goal cancel` action exists. E2E: running + awaiting-approval + restart cases.

P1 — operational
- **G1 Router in verification** (F9). AC: `main.py` passes a real `ProviderRouter` via `router_provider`; `llm_seam` uses the router for criteria derivation when keys exist; single-provider case capped at PARTIAL (unchanged); unit test with fake providers proves independent judge selection and the cap.
- **G2 Goal engine robustness**. AC: restart recovery re-verified for executing/awaiting/verifying runs; failed tool, lying tool ("ok" with no outcome), denied approval all end non-COMPLETED; tested end to end with real worker + stores, only LLM/tool faked.

P2 — live evidence (only claimed if observed)
- **L1 Live provider tests**. AC: with a key actually present, a recorded real call per available provider (model id, latency, cost, usage log line); live criteria derivation + live independent judge on a true and a false statement (judge must pass the true, fail the false); marked `@pytest.mark.live`, skipped without keys. If no key is available this stays NOT LIVE-TESTED and the report says so.
- **L2 Live goal run**: real worker + real tools + live judge on a harmless local goal (write a file). Same rule.

P3 — hygiene
- Keep the full suite green (baseline 1202 passed / 4 skipped); update docs (STATE, IMPLEMENTATION_STATUS, SECURITY_REPORT, KNOWN_LIMITATIONS, CYCLE2_REPORT).

## Out of scope this cycle (explicit, per owner)
Business Manager, Social Media Operator, Website Manager. No weakening of any existing gate.

## Order of execution
S1 -> S2 -> S3 -> G1 -> G2 -> L1/L2 -> docs/report. Each stage: tests added first-fail/then-pass, full suite, commit on the branch.
