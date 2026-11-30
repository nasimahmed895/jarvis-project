# JARVIS Phase 4: Business and Orchestration (Master Plan)

Branch `dev/phase-4` (from `dev/phase-3`). Not merged, not pushed. The design basis is `.claude/project/BUSINESS_MANAGER_DESIGN.md` (v2). Its owner questions are still unanswered, so **safe defaults** apply:
- one workspace;
- no business, industry, currency, KPI target or threshold is assumed;
- reports are deterministic, built from local stores only, with no LLM involved in any figure;
- local test data only; no external accounts.

| ID | Task | Implementation | Key guarantees |
|---|---|---|---|
| P4-01 | Role registry | `core/roles.py`, `actions/role.py` | 7 built-in roles with responsibilities, allowlists, level cap, input/output schemas, limits. Owner roles only with HUD approval. Autonomy tools are never grantable |
| P4-02 | Approval enforcement | `core/tasks.py` (role column), `core/worker.py`, `core/policy.py`, `core/goal_runner.py` | Role set atomically at task creation and immutable. Policy denies outside the role or above its level. Planner sees only the role's tools. Unknown role fails closed |
| P4-03 | Mode selector | `core/modes.py`, `actions/mode.py`, `core/mode_events.py`, `main.py` | Owner-only switch (LVL3). Policy DENY plus a filtered Live tool list. The session reconnects on change |
| P4-04 | Business Manager | `core/business.py`, `actions/business.py` | Objectives and owner-reported progress; unified overdue view; hourly deadline monitor (one capped digest per day); unreadable stores reported as missing; progress records who reported it (owner or `agent:<role>#<task>`) |
| P4-05 | Goal trees and sub-agents | `core/goal_tree.py`, `actions/team.py`, GoalRunner close listeners | Validated DAG; ≤ 8 nodes, ≤ 2 concurrent, ≤ 3 open trees; skip on failure; cascading cancel; runtime limit per role; COMPLETED only if every node is verified. Team tool is owner-only (no recursive delegation) |
| P4-06 | Business reporting | `core/business.report_markdown` | Each fact cites store and record ids. Missing data is listed (revenue UNKNOWN, not zero). Estimates section is explicit (none) |

## Intelligence roadmap: where each capability lives

| Capability | Where | Status |
|---|---|---|
| Unified memory and contextual retrieval | P3.7 semantic backfill + `semantic_recall`; context buffer | Implemented. Mid-session refresh deferred to the live stage |
| Event-driven coordination | GoalRunner close listeners → goal trees; scheduler maintenance hooks; durable notifications | Implemented |
| Unified task management | `business overdue` (todos, milestones, invoices, bills, commitments, follow-ups) | Implemented |
| Proactive briefings and reminders | Existing `morning_briefing` + P4-04 deadline monitor (durable notifications to HUD and phone) | Implemented (monitor); briefing pre-existing |
| Deadline and goal monitoring | Deadline monitor; goal-tree runtime sweep; scheduler | Implemented |
| Multi-agent research and reasoning | Goal-tree template `research_report` (research → analysis → report, each a role) | Implemented. Quality is only verifiable live |

## Deferred (owner decisions needed)
- Industry-specific KPIs (CAC, margin, retention). These need connected income, bank and attribution sources (Phase 5 connectors) and owner-defined rules.
- Per-workspace provider allow-list, multiple workspaces, the append-only audit chain from the design doc.
- Approval thresholds for spend and price changes. Without owner values, every money action stays LVL3.
