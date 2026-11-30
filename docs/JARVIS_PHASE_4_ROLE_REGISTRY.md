# JARVIS Phase 4: Role Registry

Source of truth: `core/roles.py` (built-in roles) and `memory/roles.sqlite` (owner-defined roles). This document mirrors the built-ins; the code wins if they ever differ.

## How roles are enforced (P4-02)
1. **Assignment.** A role is attached to a task by orchestration code: `GoalRunner.delegate(role=...)` or a goal-tree node. It is written atomically when the task row is created, before any step exists. It can never be changed afterwards (`tasks.set_role` only fills an empty value). The model never assigns a role through a tool argument that reaches a task.
2. **Enforcement.** For every step of a role task, `core/policy.evaluate` reads the role from the task record and DENIES:
   - any tool or action outside the allowlist;
   - any action whose approval level is above the role's `max_level`.

   An unknown role id fails closed (`DENY_ALL`).
3. **Planner view.** The planner only sees tools in the role's allowlist (`filter_declarations`), for the first plan and for every replan. Plans longer than `max_steps` are BLOCKED.
4. **No escalation.** A role can only narrow the central policy. An allowed LVL3 action still needs the owner on the HUD, and unattended rules, taint and the killswitch all still apply.
5. **Never grantable.** `goal`, `schedule`, `agent`, `team`, `role`, `mode`, `shell`, `python_exec`, `dev_agent`, `credential`, `payment` and every MCP tool. So a role cannot delegate, schedule, change roles or modes, run code, or move money.

## Built-in roles

| Role | Responsibilities | Allowed tools / actions | Max level | Steps / runtime |
|---|---|---|---|---|
| `business_manager` | Track objectives, project health, overdue work; compile status reports; propose next actions | business, project, todo, commitments, crm.list_contacts/search/due_follow_ups/stats, finance.monthly_summary/list_invoices/budget_status/upcoming_bills, report_gen, pdf_generate | 2 | 15 / 1800 s |
| `research_analyst` | Research from public sources with citations; never acts | web_search, research, grounded, market_research, youtube_video.summarize, file_processor, report_gen | 2 | 12 / 1800 s |
| `project_manager` | Plan and track projects, milestones, tasks | project, todo, commitments, calendar_manager.list, report_gen | 2 | 12 / 1800 s |
| `finance_analyst` | Summarise recorded finances; label estimates; never pays, deletes or edits thresholds | finance.list_expenses/monthly_summary/list_invoices/list_subscriptions/subscription_cost/list_budgets/budget_status/upcoming_bills, report_gen | 2 | 12 / 1800 s |
| `operations_assistant` | Routine operations: todos, reminders, follow-ups | todo, reminder, commitments, crm.add_follow_up/due_follow_ups/log, calendar_manager.list | 2 | 12 / 1800 s |
| `marketing_analyst` | Market/audience analysis from public sources; drafts only, never publishes | web_search, research, market_research, grounded, report_gen | 2 | 12 / 1800 s |
| `report_generator` | Turn produced data into a report or PDF | report_gen, pdf_generate, file_processor | 2 | 12 / 1800 s |

Max level 2 means the role may request LVL2 actions (the central policy still decides; while tainted, every LVL2 asks the owner). Level 2 is the lowest level that fits the read-only tools these roles hold (`test_every_role_tool_fits_the_role_level`).

Input schema (all built-ins): `{goal: string}`. Output schema: `{summary: string, sources: array}`.

## Owner-defined roles
Use `role create` with a spec `{id, name, responsibilities, allowed_tools, max_level, max_steps, max_runtime_s}`.
- Validation rejects a bad id, any never-grantable tool, and any MCP tool.
- Creating or deleting a role is LVL3: the owner approves it on the HUD.
- A tampered database row does not load as a role, and tasks that point to it fail closed.

## Modes (P4-03)
| Mode | Live tools |
|---|---|
| personal (default) | all (unchanged behaviour) |
| business | business, project, todo, commitments, crm, finance, report/PDF, calendar, email, messages, contacts, meeting prep, research, files (read), reminders, schedule, … |
| research | web/research/grounded/market research, YouTube, file reading, reports, vision |
| development | code, files, shell, python, browser, research, downloads, reports |

These tools work in every mode: memory, system status, undo, agent, mode, role, goal, team, shutdown, close camera. Switching mode is LVL3 (owner on the HUD) and reconnects the session, so the model's tool list matches the mode.
