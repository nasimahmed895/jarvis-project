# Jarvis Autonomous Business Manager — Design & Plan (v2, 2026-11-30)

Status: **design only. No business-manager code exists.** Awaiting owner approval (charter §17).
v2 = v1 corrected after an independent Opus review (`reports/business_design_review.md`); every correction below was re-checked against code by the orchestrator.

## 1. Principles
1. **One brain.** Business "agents" are *roles*: system prompt + tool allowlist + typed output, run through the existing planner/worker and `core/providers`. No second planner/LLM stack/memory.
2. **Three modes, one process.** `operating_mode ∈ {personal, workspace, business}`. Mode changes tool allowlist, memory scope, policy and prompt context; it never copies data. (Gemini Live declares tools at session start → a mode switch requires a session reconnect; B0 must implement it.)
3. **LLM never produces business numbers.** Code computes KPIs. The LLM writes text containing only `{{kpi:<id>}}` slots; code fills them. Any digit, number word, "doubled/grew" style claim outside a slot, or growth word without a verified-delta slot is rejected. In live voice, business figures reach the model only as pre-rendered tool output.
4. **No claim without evidence.** Metric status: `verified | partial | unverified | no_data`. Growth only if both periods verified.
5. **No integration assumed.** Connector status is truthful and shown to agents; unimplemented connectors are *listed as statuses only* — no callable stubs (they invite the planner to call them).
6. **Advisory by default; one execution gate.** Writes to the outside world go through a gateway with a durable approval queue. Agents cannot approve.
7. **Industry-agnostic via profiles.**
8. **8 GB M1:** sqlite only, no new heavy deps. Worker already allows 3 inflight steps (`worker.py:40`); business roles cap at 2 via config.
9. **Honest isolation.** Workspace isolation is *logical* (scoped handles, role allowlists), **not a security boundary**: shell/file tools can read any file. Therefore business roles get no shell/python/file/browser/MCP tools.

## 2. What exists — corrected
| Need | Reality (verified) | Gap |
|---|---|---|
| CRM / Finance / Projects | `core/crm.py`, `core/finance.py`, `core/projects.py` — personal-oriented, sqlite, **module-global connection** (`connect()` closes and reopens on a new path: `crm.py:44`, `finance.py:30`) | must become instance-based (`CrmStore(path)`) before any workspace adapter, else personal calls would hit the workspace DB |
| Approval | `core/approval.py` classifies by tool or `tool.action`; **`finance` is in the LVL1 auto-run set by bare tool name → every finance action (incl. delete/pay) auto-runs**; CRM key `crm.write` never matches real actions; headless LVL2 runs unprompted; classifier works on tool names, not meaning | business needs declared categories per proposal; fix finance classification |
| Confirm | `core/confirm.py`: **one global pending slot, silently replaced**, 90 s expiry, not persisted, not bound to args, no approver recorded | needs durable approval queue |
| Worker | **no handling of `[CONFIRMATION_PENDING]`** (grep: absent in worker.py and main.py) → a gated step is treated as done and dependents proceed. *This also affects the cycle-1 gates (send_message/desktop exec return pending).* | add `awaiting_approval` step status |
| Scheduler | `core/scheduler.py` exists but **is not started by main.py** (only `risk.py` imports it); `_fire` creates a task with a goal and no steps, and nothing plans goals | must be wired + goal→plan hook before scheduled reports can work |
| Planner | emits one-tool-per-step JSON; calls `core.gemini` directly (`planner.py:16,158`), so `ConversationStore.context_provider` never reaches it | needs (a) a "run role" tool that calls the router and returns typed output, (b) planner/repair moved onto the router |
| Audit | `core/journal.py` append-only jsonl, not tamper-evident, no actor/provenance | new audit store |
| Name collisions | `actions/market_research.py` is the **crypto** `market_research` tool; `core/risk.py` already exists (project risk) | namespace business tools `biz_*`; don't reuse `risk` |
| Multi-AI | `core/providers` (cycle 1, unwired) | wire in |
Prior draft errors corrected: scheduler was claimed reusable (it isn't running); context hook was claimed to reach agents (it doesn't); approval was described as better than it is.

## 3. Architecture
```
 Voice/UI/Android ► JarvisLive ► mode selector (reconnect on switch)
                         │
               planner/worker (+ws_id, role columns) ► biz_run_role tool ► ProviderRouter
                         │                                   │
          role allowlist enforced in tool list AND dispatch (no shell/py/files/browser/MCP)
                         │
                 WorkspaceContext (pinned ws_id; repair/replan cannot rewrite it)
                         │
 memory/business/<ws_id>/  profile.json · business.sqlite · reports/
   audit = append-only sqlite table, triggers block UPDATE/DELETE, single writer,
           head hash stored in macOS Keychain (not in the file)
                         │
 KPI engine (deterministic) · connectors (status-tagged) · BusinessToolGateway
                         │
 gateway: policy → durable approval queue (id, category, args-hash, expiry, approver) → audit → execute
```
### 3.1 Workspace
First cycle: **one workspace**, but `ws_id` is in every table from day one. Shared business context = derived snapshot (profile summary, goals, KPIs+status, open decisions) injected into role prompts by the `biz_run_role` tool (not via the unwired store hook). `delete_workspace`, record deletes and threshold edits are LVL3 and **protected paths**: profile/thresholds are stored in the sqlite approval-controlled table, not an editable JSON file.
### 3.2 BusinessProfile
industry, model, currency (single currency per workspace; no mixing), fiscal calendar, active KPI set with inputs, sales stages, channels, jurisdictions, thresholds, report cadence. **One generic template** first; industry templates after real data exists.
### 3.3 Provenance & audit
Every record: `source={type: manual|csv_import|connector:<name>|derived, ref, captured_at, verified, verified_by}`. Audit rows: `{ts, actor, action, subject, inputs_hash, approval_id, result}` + chained hash; research sources and crm/finance writes are audited too (today they skip audit).
### 3.4 Approval policy
Always-ask (fail closed, UI-issued token, durable queue): financial transaction, binding legal commitment, sensitive employee decision, irreversible operation, workspace/record deletion, threshold edits. Threshold-ask from profile: ad spend, price-change %, payment amount. "Legal commitment" and "employee decision" cannot be detected from text — **each proposal must declare a category**, and the Risk role may escalate but not downgrade. Remote approval from the Android app is required for the approval queue to be useful when away.
### 3.5 KPI engine
Revenue, gross/net margin, CAC, conversion, retention, opex, cash flow, marketing ROI, efficiency. Each KPI = formula + required inputs + data-quality rule, e.g. CAC/ROI need an explicit attribution rule per workspace; retention needs customer IDs; cash flow needs a bank/balance source (else `no_data`); efficiency is owner-defined. Output `Metric(value, unit, period, input record ids, status)`.
### 3.6 Connectors
`Connector` ABC: `name, scopes, status, health(), fetch(), propose_write()` (writes are proposals executed only via the gateway). **Implemented first:** CSV/manual import + adapters over (instance-based) local stores. Everything else: status listing only.
### 3.7 Roles (first cycle = 3, expand later)
| Role | Cycle |
|---|---|
| Finance/KPI reporter | first |
| Sales (pipeline, follow-ups from real data) | first |
| Risk & Compliance (reviews every money/price/legal/people proposal; not legal advice) | first |
| Business Director | later — the planner already decomposes goals; add when multi-role coordination is real |
| Strategy, Market Research, Marketing, Customer Mgmt, Operations | later |
Every role output cites record ids/sources and is typed. Model tier per role; provider budget guard applies; per-workspace provider allow-list (privacy).
### 3.8 Reports
Scheduler (once wired) → KPI engine → slot-based narrative → verifier → `report_gen`/PDF; lists data sources, gaps, connector statuses.

## 4. Phases (reordered per review)
| Phase | Deliverable | Acceptance |
|---|---|---|
| **B0** prerequisites | (a) central enforcement in dispatcher + fix finance/crm classification; (b) durable approval queue + `awaiting_approval` worker status (also fixes cycle-1 gates); (c) planner/repair onto router behind flag; (d) wire scheduler + goal→plan hook; (e) mode selector + session reconnect; (f) instance-based crm/finance stores; (g) `ws_id`/`role` on tasks | tests: no tool path skips gate; dependent step blocks until approved/denied/expired; flag off = zero behaviour change; scheduled goal produces a plan and runs |
| **B1** | workspace, profile table, provenance, sqlite audit with triggers + Keychain head hash | isolation/path tests; tamper test fails verification |
| **B2** | KPI engine + CSV connector + **number verifier (slot-based)** + generic template | golden-dataset tests (needs owner's CSV schema); no_data rules; growth refused unless both periods verified; verifier rejects rounded/worded/derived numbers |
| **B3** | business policy gateway + thresholds | fail-closed; agent cannot lower thresholds (stored outside agent-editable files) |
| **B4** | 3 roles + `biz_run_role` + Risk review | scripted scenarios w/ fake provider: delegation, no cross-workspace leak, source citations |
| **B5** | scheduled reports | end-to-end on synthetic data |
| **B6** | first real connector(s), sandbox first | status promoted only after tests |
Realism: B0 alone is a full cycle (it is also hardening the base). B1–B3 a second; B4–B5 a third. Nothing can be called "validated on a real business" until real data is supplied; until then status = "tested on synthetic data".

## 5. Risks
Hallucinated figures → slot verifier + deterministic KPIs. Financial/legal harm → advisory default, durable gate, sandbox-only payments. Data leakage to providers → per-workspace allow-list; cross-verify opt-in. Prompt injection via web/CRM/email text → untrusted-content tagging, no tool calls triggered by fetched content, no shell/file tools for roles (currently undefended project-wide). Audit forgery by same-user process → triggers + Keychain head hash (still not proof against a determined local attacker; stated honestly). Compliance → owner's responsibility; deletion per workspace.

## 6. Questions for the owner
1. Which real business/industry first, and which tools does it use (store, payments, CRM, ads, accounting)?
2. What can you export now (orders, expenses, ad spend as CSV)? B2 golden tests need real samples.
3. Default approval thresholds (ad spend, price-change %, payment amount)?
4. May business data go to all three providers, or restrict per workspace?
5. Single business first (recommended) or several from day one?
6. Jurisdiction(s) for compliance research?
7. Approve B0 (hardening + wiring) as cycle 2? It benefits Personal mode too.
