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

Subagent total (cycle 1 rows only) ≈ 442k tokens, 7 agents, 0 failed. Orchestrator: Sonnet 5.5. Opus/Fable/Haiku not used (no escalation needed; no unresolved hard problem). No API credits purchased; no Jarvis-runtime API calls.
Tasks: 7 dispatched, 7 succeeded; 3 commits; 3 orchestrator corrections (CRLF, EOF byte, .gitignore journal rule).
