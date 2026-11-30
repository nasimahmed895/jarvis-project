# IMPLEMENTATION_STATUS (2026-11-30, branch dev/cycle-2-hardening)

**Cycle 2 update:** trust mode hardened, finance/crm/payment/code_helper/dev_agent gated, cancellation lifecycle fixed, provider router wired into goal verification (all VERIFIED; app still never launched). LIVE-TESTED against Gemini only: real call, JSON mode, criteria derivation, single-provider cap, lying-tool goal, happy-path goal. Independent two-provider judging: **NOT LIVE-TESTED**. Details: `.claude/project/reports/CYCLE2_REPORT.md`.

(Table below is the cycle-1 snapshot; rows superseded by cycle 2 are flagged.)

Legend: **VERIFIED** = implemented and exercised by automated tests (mock/fake dependencies) · **WIRED** = reachable from the running app · **LIVE-TESTED** = run against real services/UI. **Goal delegation is now WIRED into `main.py`** (8 lines, CRLF preserved; headless import of `main` and real action discovery of the `goal` tool verified) but **nothing is LIVE-TESTED**: the app has never been launched in this effort.

| Component | Files | Implemented | Wired | Live-tested |
|---|---|---|---|---|
| Multi-provider router (Claude/OpenAI/Gemini; manual/auto/rotation/fallback/verify/budget/breaker/usage log) | core/providers/* | VERIFIED (unit + independent smoke) | no (planner via flag `use_router_for_agents`, default off) | no — no keys |
| Provider-neutral conversation store | core/providers/store.py | VERIFIED | no | no |
| Fail-closed gates (send_message, desktop exec, shell, python_exec, email, browser-sensitive) | actions/* | VERIFIED (mocks) | yes (code paths live in app) | no (real HUD/Mail/pyautogui untested) |
| Forget cascades to vector index | core/vectors.py, memory_manager.py | VERIFIED | yes | no |
| Durable approval queue | core/approval_queue.py | VERIFIED | confirm.py writes to it (live path) | no |
| `awaiting_user` steps in worker (+resolve/expire/rehydrate) | core/worker.py | VERIFIED incl. cross-unit e2e (approve → dependents run; deny → fail, cancel dependents, no replan) | yes (worker is live code) | no |
| Action-level finance/crm classification | core/approval.py | VERIFIED | **FIXED in cycle 2**: finance/crm/payment handlers enforce it via `approval.require` | no |
| Goal acceptance + feasibility | core/goals.py, goal_store.py | VERIFIED | yes via `goal` tool | no (criteria prompt never run on a real model) |
| Independent verification + evidence-based report | core/verification.py | VERIFIED (completed impossible without evidence AND without an outcome-anchored criterion; judge ≠ executor provider) | yes | no. **Cycle 2: router now passed** (`core/providers/runtime.py`); with only Gemini configured judged criteria cap at PARTIAL (live-confirmed); independent judge NOT LIVE-TESTED |
| **Goal delegation** (`goal` tool → criteria → feasibility → plan → worker → verify → report; restart-safe `reconcile`) | core/goal_runner.py, actions/goal.py, worker terminal listeners, planner.commit_plan race fix | **VERIFIED by 15 real e2e tests** (real worker + task store + goal store; fake LLM and tools): happy path, lying tool, dead LLM, missing tool, gated approve/deny, judge independence, restart/resume, micro-task contrast | **yes** (8 lines in main.py) | no |
| Micro-task executor + classifier | core/microtask.py | VERIFIED | no | no |
| Task priority / metrics / `ready_steps` SQL dependency check | core/tasks.py | VERIFIED; schema auto-migrates | yes (live store) | no |
| Adaptive concurrency | core/resource_gate.py | VERIFIED (pure function) | no (worker not using it) | no |
| Agent role registry | — | NOT IMPLEMENTED | | |
| Business Manager (workspace, KPI engine, policy gateway, roles) | — | NOT IMPLEMENTED (design v2 only) | | |
| Digital operator (social, website, marketing) | — | NOT IMPLEMENTED; all connectors `not_implemented` | | |
| Android/Flutter, dashboard token hardening, Tailscale | — | NOT IMPLEMENTED | | |
| Voice barge-in, offline STT, neutral memory | — | NOT IMPLEMENTED | | |

## Integration still required (cycle 3 head)
1. ~~goal wiring~~ DONE; ~~router/executor~~ DONE (cycle 2); ~~cancel bypassing listener~~ FIXED (cancel hooks + `goal cancel`).
2. Micro path: `classify_complexity(req) == "micro"` → `MicroExecutor(worker._dispatch).run(...)` instead of the planner.
3. Worker: `cap = gate.suggested_inflight(_MAX_INFLIGHT)`; `tasks.set_step_worker(...)`; pass `priority` from scheduler (9) and user commands (0); start scheduler + goal→plan hook.
4. ~~Route finance/crm through the gate~~ DONE (cycle 2).
5. Approval UI/dashboard must call `ApprovalQueue.decide(..., approver="dashboard")`; worker and confirm must share the same queue (default path does).
6. Make `worker._verify` treat unknown kinds as failure/unverified.
