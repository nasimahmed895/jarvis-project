# JARVIS Phase 1 Completion Report: Reliable Autonomy

Branch `dev/phase-1`, built on `dev/phase-0` @ `8d9d8ce`. Nothing has been merged or pushed.

Status values follow the owner's scale: PLANNED · IMPLEMENTED · UNIT TESTED · INTEGRATION TESTED · SECURITY REVIEWED · HARDWARE VALIDATION PENDING · REAL-WORLD VERIFIED · BLOCKED. **Nothing in Phase 1 is REAL-WORLD VERIFIED.** Live checks wait for the final stage.

## Task status

| ID | Task | Status | Evidence (tests) | Pending real-world |
|---|---|---|---|---|
| P1.1 | Every refusal fails its step | IMPLEMENTED · UNIT · INTEGRATION · SECURITY REVIEWED (independent review; 5 high and 6 medium findings fixed) | `test_refusal_propagation.py` (32), `tests/e2e/test_goal_refusal.py` (4) | live model safety refusal (Gemini/Anthropic/OpenAI) |
| P1.2 | Scheduler runs goals | IMPLEMENTED · UNIT · INTEGRATION | `test_scheduler_goals.py` (12), `tests/e2e/test_scheduled_goal.py` (5) | a scheduled goal in the running app |
| P1.3 | Approvals across restart | IMPLEMENTED · UNIT | `test_approvals_after_restart.py` (4) | approve after a real restart |
| P1.4 | Provider resilience | IMPLEMENTED · UNIT | `test_provider_resilience.py` | real 429/503 behaviour; the fallback model id `gemini-2.5-flash-lite` has **not** been checked against the live models API |
| P1.5 | Second provider | IMPLEMENTED · UNIT (keychain keys) | `test_provider_resilience.py`; existing `tests/e2e/test_goal_via_router.py` (two-provider judge, fakes) | **BLOCKED (paid key)**: live independent judge |
| P1.6 | Killswitch | IMPLEMENTED · UNIT | `test_killswitch_policy.py`, `tests/test_killswitch.py` | HUD button, hotkey and phone trigger on the Mac |
| P1.7 | Prompt-injection baseline | IMPLEMENTED · UNIT (real dispatcher harness) | `test_prompt_injection.py` (injection corpus) | a real web page with a planted instruction |
| P1.8 | ResourceGate, micro path | Gate IMPLEMENTED · UNIT. Micro path **DEFERRED** (no structured single-call request exists to route; documented) | `test_resources_and_notifications.py` | RSS and latency under real load |
| P1.9 | Durable notifications | IMPLEMENTED · UNIT | `test_resources_and_notifications.py` | delivery to the HUD and phone |
| P1.10 | Unknown verifier is not success | IMPLEMENTED · UNIT | `test_refusal_propagation.py`, `test_goals_criteria.py` | — |

## Root causes found and fixed
- A refusal returned as text was recorded as a **done** step whenever the step had no verifier. A refusal raised as `PermissionError` went to the LLM argument-repair loop and the replanner, so the system tried to reach the refused action another way.
- A model **safety refusal** came back as empty text, which the adapter turned into `UnavailableError` (retryable). The router then **fell back to another vendor** and penalised the first provider's breaker.
- The scheduler only inserted empty task rows, so nothing it fired ever executed. It was never instantiated, and `core.risk` called a function that did not exist.
- Approvals left pending by a previous process could never be approved, because their `run()` closure died with that process.
- The killswitch stopped the worker for the rest of the Live session, while live voice tool calls kept running.
- `ResourceGate` was never instantiated, so it was always open.
- Goal and task notices were HUD-only calls that disappeared if the HUD was not up.
- The worker treated an unknown verify kind as a pass.
- Text-mode edits had converted 3 CRLF files to LF: two in Phase 1 and one in Phase 0. Endings are restored and a guard test was added.

## Behaviour changes the owner will notice
1. A goal with a refused or denied step closes as **BLOCKED** (missing authorization), not FAILED or COMPLETED.
2. Model content refusals never fall back to another AI vendor.
3. `schedule` tool: goals can run on a cron, an interval or once. Each run has a minimum gap of 5 minutes, and at most 50 schedules can exist. Unattended steps wait for HUD approval.
4. After a restart, JARVIS says "needs your approval again" for actions that were waiting, and raises a fresh banner.
5. **STOP ALL** button / Ctrl+Shift+K. While it is on, only read-only actions run. Resuming needs a dialog at the Mac; the phone can stop but cannot resume.
6. After JARVIS reads web, email, file or MCP content, sending, writing or deleting asks on the HUD for 15 minutes.
7. Anthropic/OpenAI keys can be stored in the keychain with `python3 scripts/set_provider_key.py anthropic`.

## Tests
- Phase 0 end: 1562 passed / 13 skipped.
- **Phase 1 final full suite: 1709 passed, 13 skipped, 0 failed** (13 skipped = 9 live opt-in + 4 pre-existing). No failures were hidden; +147 tests.
- Command: `python3 -m pytest -q -o addopts="--strict-markers" -p no:cacheprovider`

## Security reviews
- P1.1: independent code review. 5 high, 6 medium and 4 low findings, all fixed in `61eed9a`.
- Phase 1 boundary: independent security review of `6f66350..HEAD`. 4 HIGH, 6 MEDIUM, 5 LOW findings: **all fixed** in `d45b4ae`, each pinned by `tests/unit/test_phase1_security_review.py` (19 tests).
  - H1: delegated or scheduled work started from a tainted conversation ran untainted and could make itself recurring. Taint is now inherited and persisted, and unattended work cannot manage schedules or delegate.
  - H2: taint was lost on restart. It is now stored per task.
  - H3: text starting with `[REFUSED]` was trusted as a refusal and skipped the envelope. Refusals are now typed out-of-band.
  - H4: the emergency stop did not survive a restart. It is now persisted to the flag file.
  - M1–M6 and L1–L5 are listed in the commit message.

## Remaining risks
- Taint is a baseline: it contains, it does not detect. After any web, email, file or MCP read, **every** state-changing action asks the owner until a fresh conversation starts. That is the safe default, but it means more prompts; the owner can relax named tools in `config/approval_policy.json` (`taint_relaxed`). New untrusted *sources* must still be listed in `core/taint.py` (plugins and MCP are covered automatically).
- Same-vendor fallback model ids are not live-verified.
- Several gated steps re-asked after a restart compete for the single HUD slot (newest wins; the older ones fail as superseded, which is a refusal).
