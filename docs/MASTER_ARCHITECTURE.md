# MASTER_ARCHITECTURE — JARVIS NEXT (target design; see IMPLEMENTATION_STATUS for what exists)

## 0. Rules
1. **One brain.** Mac backend only. Every system below is a set of tools, stores and *roles* running on the same planner/worker/router. Android is a client.
2. **Evidence before completion.** Nothing is "done" without a verified criterion with evidence.
3. **Owner approval for consequential actions**, enforced by one gate, not by prompts.
4. **8 GB M1:** sqlite, async, ≤3 inflight steps (adaptive), no heavyweight local models by default, micro-tasks never spawn agents.

## 1. Layers
```
Clients: Voice HUD · Android (Flutter) · Dashboard API
   │  (LAN TLS / tailscale serve; per-device expiring tokens; remote approvals)
Mode selector: personal | workspace | business | digital-ops  (switch ⇒ Live session reconnect)
   │
Universal Task Engine ──────────────────────────────────────────────┐
  intake → classify (micro|plan) → [micro: direct tool run]          │
                                  [plan: GoalSpec → feasibility → planner → worker]
  persistent queue (sqlite, priority, deps, checkpoints, retries, rehydrate)
  durable ApprovalQueue (awaiting_user steps) · ResourceGate (adaptive inflight)
  verification: deterministic checks + independent judge (different provider) → evidence → report
   │
AI layer: ProviderRouter (Claude | OpenAI | Gemini; manual/auto/rotation/fallback/verify; budget; health)
   │
Tools: actions/ (Mac control, browser, files, web, finance, CRM…) · MCP · plugins · connectors (status-tagged)
Stores: memory (long_term, vectors, neutral conversation store) · tasks · goals · approvals · audit · workspaces
```

## 2. Four systems → how each rides the shared core
| System | Composition | Key additions (not yet built unless marked) |
|---|---|---|
| A Personal | existing voice/memory/Mac control | provider-neutral memory/context; barge-in; offline STT fallback (whisper.cpp) later |
| B Workspace | planner/worker + coding/research roles + verification | sandboxed project dirs, test-run tool, code-review role; `biz`-style role allowlists |
| C Business Manager | see `.claude/project/BUSINESS_MANAGER_DESIGN.md` v2 | workspace store, KPI engine (code computes numbers), slot-based narratives, policy gateway |
| D Digital Operator | roles over connectors + authorized browser automation | below |

### System D rules
- Order of preference: official API → authorized browser session → manual hand-off to the owner. **Never** bypass authentication, CAPTCHA, MFA, rate limits or platform ToS; on a challenge the task becomes `awaiting_user`.
- Publishing, DMs/customer messages, ad spend, price/product changes, website deploys, DNS/backup restores are **LVL3** (owner approval via the durable queue, UI-issued). Drafting, research, calendars, analytics read are LVL1/2.
- Every connector (Facebook, Instagram, YouTube, TikTok, LinkedIn, X, Pinterest, CMS/e-commerce, email, ads) carries status `not_implemented | implemented_untested | tested_sandbox | verified_live` and agents must quote it. **Today: all not_implemented.**
- Website work happens in a git-backed workspace directory with backups before changes; deploy is an approval-gated action.
- Analytics claims follow the same "verified data only" rule as Business KPIs.

## 3. AI workforce
Agents are **records, not processes**: `agent(id, role, tool_allowlist, permission_level, reports_to, status, created_by)` in sqlite; a role run = one router call + allowed tools inside a task. Initial roles: Director (the planner), Research, Coding, Verification (independent provider), Finance/KPI, Sales, Risk/Security; others added on demand. Dynamic creation: a role may be proposed by the Director but activated only after owner approval; allowlists can never include shell/files/browser unless the role is a coding/browser role with explicit approval. Metrics (success rate, retries, duration, cost) come from `task_metrics` per role/tool. Micro-tasks bypass agents entirely.

## 4. Verification model
Per task: deterministic checks (file exists, exit code, URL, text, test pass) → judged checks by a different provider when available → status verified/failed/unverified with evidence. Completion language: COMPLETED / PARTIALLY COMPLETED / ATTEMPTED / BLOCKED / NOT PERFORMED. Unknown ⇒ unverified. UI actions (click/send) must be followed by an observation step.

## 5. Connectivity
FastAPI bound to 127.0.0.1 behind `tailscale serve` for remote; LAN mode with pinned self-signed cert (SAN must include LAN IP/hostname); per-device persistent expiring tokens; revocation; WebSocket auth rejects before accept; approvals can be decided from Android. No public exposure.

## 6. Security invariants
Keys from env/Keychain only; no secret in git; gates fail closed; agents cannot approve; roles without shell/files; audit of significant actions (append-only); provider data-sharing allow-list per workspace; web/CRM/email text is untrusted (no tool calls triggered by fetched content).
