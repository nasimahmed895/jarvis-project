# Dev usage report — cycle 1 (Claude Code development models only)

Tokens as reported by harness; dollar cost not exposed.

| Task | Agent | Model | Tokens | Tool calls | Duration | Status |
|---|---|---|---|---|---|---|
| Audit LLM/provider/agent | project-analyst | default (inherited) | 73,600 | 22 | 86 s | ok |
| Audit voice/memory | project-analyst | default (inherited) | 56,897 | 20 | 85 s | ok |
| Audit control/web/safety | project-analyst | default (inherited) | 116,469 | 43 | 153 s | ok |
| Research architectures | design-researcher | default (inherited) | 52,597 | 39 | 168 s | ok |
| Unit A providers | backend-developer | sonnet | 85,883 | 17 | 409 s | ok (needed no rework) |
| Unit B safety | backend-developer | sonnet | 56,981 | 23 | 260 s | ok (CRLF line-ending rewrite caught + fixed by orchestrator) |

| Business design review (post-cycle-1) | Plan (read-only) | **opus** | 69,519 | 22 | 168 s | ok — found real errors in draft v1 |

| Model availability probe: haiku | general-purpose | haiku | 41,850 | 0 | 6 s | replied HAIKU_OK -> available |
| Model availability probe: fable | general-purpose | fable | 41,812 | 0 | 6 s | replied FABLE_OK -> available (verified by call, not assumed) |
| Cycle 2 U1 approvals + awaiting step | backend-developer | sonnet | 90,704 | 32 | 558 s | ok |
| Cycle 2 U2 goal engine | backend-developer | sonnet | 96,507 | 26 | 405 s | ok |
| Cycle 2 U3 task engine | backend-developer | sonnet | 71,647 | 23 | 421 s | ok |

Cycle 2 subagent tokens: 342,520 (incl. 83.7k for two probe calls that each carried ~42k context). Cumulative subagent tokens ≈ 854k. Dollar cost not exposed by harness.
Model use: haiku/fable probed only; no real work needed them. Opus used once (design review). Sonnet for all implementation. Fable not escalated to: no problem remained unresolved after Opus-level analysis.

Subagent total (cycle 1 rows only) ≈ 442k tokens, 7 agents, 0 failed. Orchestrator: Sonnet 5.5. Opus/Fable/Haiku not used (no escalation needed; no unresolved hard problem). No API credits purchased; no Jarvis-runtime API calls.
Tasks: 7 dispatched, 7 succeeded; 3 commits; 3 orchestrator corrections (CRLF, EOF byte, .gitignore journal rule).
