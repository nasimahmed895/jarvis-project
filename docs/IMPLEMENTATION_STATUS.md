# IMPLEMENTATION_STATUS (2026-11-30, branch dev/cycle-1 @ c1a2b36 + docs)

Legend: **VERIFIED** = implemented and exercised by automated tests (mock/fake dependencies) · **WIRED** = reachable from the running app · **LIVE-TESTED** = run against real services/UI. Today **nothing is WIRED and nothing is LIVE-TESTED** except as noted; `main.py` is unchanged.

| Component | Files | Implemented | Wired | Live-tested |
|---|---|---|---|---|
| Multi-provider router (Claude/OpenAI/Gemini; manual/auto/rotation/fallback/verify/budget/breaker/usage log) | core/providers/* | VERIFIED (unit + independent smoke) | no (planner via flag `use_router_for_agents`, default off) | no — no keys |
| Provider-neutral conversation store | core/providers/store.py | VERIFIED | no | no |
| Fail-closed gates (send_message, desktop exec, shell, python_exec, email, browser-sensitive) | actions/* | VERIFIED (mocks) | yes (code paths live in app) | no (real HUD/Mail/pyautogui untested) |
| Forget cascades to vector index | core/vectors.py, memory_manager.py | VERIFIED | yes | no |
| Durable approval queue | core/approval_queue.py | VERIFIED | confirm.py writes to it (live path) | no |
| `awaiting_user` steps in worker (+resolve/expire/rehydrate) | core/worker.py | VERIFIED incl. cross-unit e2e (approve → dependents run; deny → fail, cancel dependents, no replan) | yes (worker is live code) | no |
| Action-level finance/crm classification | core/approval.py | VERIFIED | **partial:** `actions/finance.py` / `crm.py` never call `gate()`, so classification has no effect until they are routed through it | no |
| Goal acceptance + feasibility | core/goals.py, goal_store.py | VERIFIED | no (no entry point calls it) | no (criteria prompt never run on a real model) |
| Independent verification + evidence-based report | core/verification.py | VERIFIED (completed impossible without evidence; judge ≠ executor provider) | no | no |
| Micro-task executor + classifier | core/microtask.py | VERIFIED | no | no |
| Task priority / metrics / `ready_steps` SQL dependency check | core/tasks.py | VERIFIED; schema auto-migrates | yes (live store) | no |
| Adaptive concurrency | core/resource_gate.py | VERIFIED (pure function) | no (worker not using it) | no |
| Agent role registry | — | NOT IMPLEMENTED | | |
| Business Manager (workspace, KPI engine, policy gateway, roles) | — | NOT IMPLEMENTED (design v2 only) | | |
| Digital operator (social, website, marketing) | — | NOT IMPLEMENTED; all connectors `not_implemented` | | |
| Android/Flutter, dashboard token hardening, Tailscale | — | NOT IMPLEMENTED | | |
| Voice barge-in, offline STT, neutral memory | — | NOT IMPLEMENTED | | |

## Integration still required (cycle 3 head)
1. `main.py` (CRLF, 3.2k lines): call `derive_criteria`/`assess_feasibility`/`GoalStore` around `plan_goal`; call `verify_goal` on task completion with the real executor provider; speak `render_report`; resume `GoalStore.list_open()`.
2. Micro path: `classify_complexity(req) == "micro"` → `MicroExecutor(worker._dispatch).run(...)` instead of the planner.
3. Worker: `cap = gate.suggested_inflight(_MAX_INFLIGHT)`; `tasks.set_step_worker(...)`; pass `priority` from scheduler (9) and user commands (0); start scheduler + goal→plan hook.
4. Route `finance`/`crm` mutating actions through `approval.gate()`.
5. Approval UI/dashboard must call `ApprovalQueue.decide(..., approver="dashboard")`; worker and confirm must share the same queue (default path does).
6. Make `worker._verify` treat unknown kinds as failure/unverified.
