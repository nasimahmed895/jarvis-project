# JARVIS Phase 4 Completion Report: Business and Orchestration

Branch `dev/phase-4` (from `dev/phase-3`). Commits `a539481` (implementation) and `8569470` (review fixes). Not merged, not pushed.

| ID | Task | Status | Evidence |
|---|---|---|---|
| P4-01 | Role registry | IMPLEMENTED · UNIT TESTED · SECURITY REVIEWED | `core/roles.py`, `test_roles_modes.py` |
| P4-02 | Role enforcement through `core/policy` | IMPLEMENTED · INTEGRATION TESTED (real GoalRunner, worker and policy; fake model) · SECURITY REVIEWED | `e2e/test_role_scoped_goals.py` |
| P4-03 | Mode selector | IMPLEMENTED · UNIT TESTED · SECURITY REVIEWED · HARDWARE VALIDATION PENDING (Live reconnect, voice switch) | `core/modes.py`, `test_roles_modes.py` |
| P4-04 | Business Manager (objectives, overdue view, deadline digest) | IMPLEMENTED · UNIT TESTED · SECURITY REVIEWED | `core/business.py`, `test_business_manager.py` |
| P4-05 | Goal trees and sub-agents | IMPLEMENTED · UNIT TESTED (FakeRunner) · SECURITY REVIEWED · REAL-WORLD (multi-hour goal) PENDING | `core/goal_tree.py`, `test_goal_tree.py` |
| P4-06 | Deterministic business reports | IMPLEMENTED · UNIT TESTED | `business.report_markdown` |

Roadmap item P4.1 (instance-based CRM and finance stores) was **not done**. Business Manager reads the existing stores read-only, so no migration was needed. It stays open until the owner decides the Phase 4 scope (roadmap question 4).

## Security review
Independent boundary review: **0 critical, 2 high, 7 medium, 8 low.** All fixed in `8569470` except L6 (accepted: `modes.current()` falls back to `personal`, which is the unchanged pre-Phase-4 behaviour).

| Finding | Fix |
|---|---|
| H1 cancel could start new nodes; H2 one node could start twice | per-tree locks, compare-and-set claims, `cancelling` state |
| M1 delegated work escaped the owner's mode | mode stamped on the task at creation and enforced from the task record |
| M2 role lookup failure failed open | `DENY_ALL` on any lookup error |
| M3 trees dropped taint | creation taint stored on the tree and inherited by every node |
| M4 a missed close event left a node running | reconciled against the runner on each advance and sweep |
| M5 role levels too low for their own tools | levels raised to 2 + test |
| M6 unreadable store shown as 0; progress always "owner-reported" | MISSING section; source `agent:<role>#<task>` inside a task |
| M7 one push per overdue item | one capped digest per day; dedup rows pruned after 30 days |
| L1 role replace · L2 replans saw every tool · L3 dependency output as instructions · L4 no delegation cap · L5 path in SQLite URI · L7 killswitch ignored in advance · L8 id parsing | refuse replace · role-filtered replans · clipped "data, not instructions" context · 10 per hour · `as_uri()` · killswitch check · safe int parsing |

## Testing
Owner policy: targeted tests only, with no full suite or app launch unless asked. Phase 4 files: 46 passed. Broad targeted run (Phase 4 plus policy, worker, killswitch, line endings, registry sync): **182 passed, 0 failed**. Lint (`E9,F63,F7,F82,F401,F811,F841`) is clean on the changed Phase 4 files. Details: `JARVIS_PHASE_4_TEST_MATRIX.md`.

## Not done / deferred
- Owner decisions: industry KPIs, spend thresholds, multiple workspaces, audit chain (master plan, "Deferred").
- P4.1 store migration (see above).
- Every live check (V4-01..V4-06 in the validation register).
