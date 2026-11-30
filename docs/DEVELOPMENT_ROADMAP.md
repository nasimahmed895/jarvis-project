# DEVELOPMENT_ROADMAP

Status key: DONE (verified) · PARTIAL · NOT STARTED. Dates 2026-11-30.

| Directive phase | Scope | Status | Notes |
|---|---|---|---|
| 1 Discovery & audit | repo, deps, features, weaknesses | **DONE** | `PROJECT_AUDIT.md`; app not launched |
| 2 Research | frameworks, routing, speech, remote | **DONE** | `.claude/project/reports/research_architectures.md`; local RTF numbers still unmeasured |
| 3 Master architecture | four systems on one core | **DONE (v1)** | `MASTER_ARCHITECTURE.md`, `BUSINESS_MANAGER_DESIGN.md` v2 |
| 4 Core engine | task engine, router, orchestration, persistence, verification | **PARTIAL** | cycle 1: router library. Cycle 2 (library-level DONE, unwired): durable approvals + awaiting step, goal acceptance + independent verification, priority/micro-task/metrics/resource gate, planner seam. Remaining: integration into main.py, role registry, worker repair on router |
| 5 Personal assistant | voice, control, memory, automation | NOT STARTED | safety fixes only (cycle 1) |
| 6 Autonomous workspace | research, coding, multi-agent, build, verify | NOT STARTED | depends on 4 |
| 7 Business management | profiles, KPIs, roles, CRM, finance | NOT STARTED | design only |
| 8 Digital operations | social, website, marketing | NOT STARTED | design rules only; every connector not_implemented |
| 9 Android | Flutter client | NOT STARTED | needs dashboard token/cert hardening first |
| 10 Benchmarking | full test + performance | NOT STARTED | live benchmarks need test API keys |

## Next goals (priority order)
1. Integrate cycle-2 core engine into the running app behind flags (main.py is CRLF, 3.2k lines): approvals→worker resume, micro-task path, goal engine entry point, resource gate, scheduler start; end-to-end test with fake dispatcher.
2. Live provider benchmark with temporary keys (owner supplies; revoke after).
3. Dashboard hardening (tokens, SAN, revoke) → Android prerequisite.
4. Role registry + `biz_run_role`; instance-based crm/finance stores; workspace/KPI foundations (B1–B3).
5. Voice: barge-in, offline STT; memory provider-neutrality.
