# CHANGELOG (dev/cycle-1, relative to backup/pre-cycle-1 = 38fa749)

## Cycle 3 (partial) — goal delegation
- `core/goal_runner.py` + `actions/goal.py`: delegate goal → criteria → feasibility → plan → worker → independent verification → evidence report; restart-safe `reconcile()`; worker terminal listeners; 8-line wiring in `main.py`.
- `planner.commit_plan` race fix (worker could run step 1 / finalise the task before later steps were inserted).
- COMPLETED now requires an outcome-anchored verified criterion (tool-output-only criteria cannot complete a goal).
- 15 real end-to-end scenarios in `tests/e2e/`.

## Cycle 2 — core engine
- **Approvals:** durable sqlite approval queue; `confirm` records/supersedes explicitly; worker parks `[CONFIRMATION_PENDING]` results as `awaiting_user` (dependents blocked, resolve/expire/rehydrate, no replan on denial). `finance`/`crm` classified per action; `classify_declared()` for business categories.
- **Goal engine:** measurable acceptance criteria, feasibility check, resumable goal store, independent verification (different provider), evidence-based report; "completed" impossible without verified evidence.
- **Task engine:** priorities, `kind`, `attempts`, per-worker metrics; `ready_steps` checks dependencies in SQL (limit no longer starved by blocked steps); micro-task executor; adaptive concurrency function.
- **LLM seam:** planner goes through `core/llm_seam.py`; router backend behind `use_router_for_agents` (default off).
- Docs: PROJECT_AUDIT, MASTER_ARCHITECTURE, DEVELOPMENT_ROADMAP, IMPLEMENTATION_STATUS, TEST_REPORT, SECURITY_REPORT, PERFORMANCE_REPORT, KNOWN_LIMITATIONS.

## Cycle 1 — foundation
- Restored `tests/` (deleted in 38fa749); fixed predictor calendar-drift bug; untracked runtime data; gitignore `memory/journal/`, `config/.memory_key`.
- `core/providers`: Claude/OpenAI/Gemini adapters, router (manual/auto/rotation/fallback/cross-verify), circuit breaker, budget guard, usage log, neutral conversation store, bench script.
- Safety: send_message / desktop exec gated; shell/python_exec/email/browser-sensitive fail closed without HUD; forget removes vector copy; grounded `www.` fix.

## Cycle 2 — goal engine operational and safe (branch dev/cycle-2-hardening)
- Security: trust mode consent-only and not self-grantable; finance/crm/payment/code_helper/dev_agent gated; file_controller cannot reach secrets/stores/project code.
- Goals: `goal cancel`, CANCELLED status, immediate reconciliation on any cancel path, approvals revoked on cancel; real provider router + executor identity wired; judge token budget fixed (live-found); delegate reply no longer says "could not be started" for fast goals.
- Tests: 1277 → 1405 passed; opt-in live suite (`tests/live`, `JARVIS_LIVE=1`).
