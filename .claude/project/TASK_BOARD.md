# Task Board

> Owned by: project-manager

| id | phase | task | owner | status | depends | acceptance |
|----|-------|------|-------|--------|---------|------------|
| C1-1 | 0 | Project audit | project-analyst | done | - | 3 reports + spot verification |
| C1-2 | 1 | Backup + worktree + restore tests + baseline | orchestrator | done | C1-1 | bundle verified; 792p/1f baseline |
| C1-3 | 2 | core/providers multi-AI layer | backend-developer | done (unwired) | C1-2 | 92 tests + independent smoke |
| C1-4 | 5 | Safety gates fail-closed, vector forget cascade | backend-developer | done | C1-2 | 24 tests |
| B0-1 | 1 | Central approval enforcement; fix finance/crm classification | backend-developer | **done (cycle 2: approval.require; finance/crm/payment/code_helper/dev_agent)** | C1-4 | no tool path skips gate (tests) |
| B0-2 | 1 | Durable approval queue + `awaiting_approval` worker status (also fixes cycle-1 gates) | backend-developer | todo | B0-1 | dependent step blocks until approved/denied/expired |
| B0-3 | 2 | Planner/repair onto ProviderRouter behind flag; live bench w/ temp keys | backend-developer | todo (needs keys) | C1-3 | flag off = no change; bench report |
| B0-4 | 1 | Wire scheduler + goal->plan hook | backend-developer | todo | - | scheduled goal gets planned and run |
| B0-5 | 1 | Mode selector + Live session reconnect | backend-developer | todo | - | mode switch swaps tool set without data copy |
| B0-6 | 1 | Instance-based crm/finance stores; ws_id/role columns on tasks | backend-developer | todo | - | personal calls never touch workspace DB |
| B0-7 | 6 | Persistent expiring per-device tokens + remote approval (Android prereq) | backend-developer | todo | B0-2 | restart keeps pairing; revoke kills live tokens |
| B1 | biz | Workspace + profile table + provenance + sqlite audit (triggers, Keychain head hash) | backend-developer | todo (needs approval) | B0 | isolation + tamper tests |
| B2 | biz | KPI engine + CSV connector + slot-based number verifier + generic template | backend-developer | todo | B1, owner CSV sample | golden-dataset tests; no_data rules; verifier rejects worded/derived numbers |
| B3 | biz | Business policy gateway + thresholds | backend-developer | todo | B0-1,B1 | fail-closed; agent cannot lower thresholds |
| B4 | biz | 3 roles (Finance/KPI, Sales, Risk) + biz_run_role | backend-developer | todo | B1-B3,B0-3 | scripted scenarios, source citation, no leakage |
| B5 | biz | Scheduled business reports | backend-developer | todo | B2,B4,B0-4 | end-to-end on synthetic data |
| B6 | biz | First real connector(s), sandbox first | integration-engineer | blocked: owner input | B3 | sandbox tests before status promotion |
| C2-S1..S3 | hardening | trust mode, finance/crm gating, cancellation lifecycle | backend-developer | done (verified) | C1-4 | see CYCLE2_REPORT |
| C2-G1/G2 | goals | router in verification; e2e through real actions | backend-developer | done (verified; Gemini live) | C2-S | see CYCLE2_REPORT |
| C2-L1 | live | independent judge with 2 providers | qa-engineer | **blocked: second provider key** | C2-G1 | tests/live skipped until key |
| C3-1 | next | HUD click-spoofing mitigation; REFUSED sentinel; 429 retry-after/model fallback; persistent approvals | backend-developer | todo | C2 | see report §8 |
