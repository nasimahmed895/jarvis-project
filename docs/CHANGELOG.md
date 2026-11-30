# CHANGELOG (dev/cycle-1, relative to backup/pre-cycle-1 = 38fa749)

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
