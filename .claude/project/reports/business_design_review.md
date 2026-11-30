# Independent review of BUSINESS_MANAGER_DESIGN v1 (Opus, read-only)

Reviewer: Plan agent, model opus, 69,519 tokens, 22 tool calls, 168 s. Findings re-verified by the orchestrator where noted.

Verified by orchestrator (grep/read): scheduler not started by main.py and `_fire` creates goal-only tasks; `finance` in LVL1 set matched by bare tool name; `confirm.py` single global `_pending`; worker has no handling of `[CONFIRMATION_PENDING]`; crm/finance use module-global connections.
Taken on the reviewer's word (not independently re-read): planner calls `core.gemini` directly; planner sees full tool list incl. shell/files (`main.py:929-939`); `crm.write` key mismatch; headless LVL2 auto-run; 90 s confirm expiry details; `market_research` crypto collision.

Reviewer's main points → v2 changes:
1. Section-2 factual errors (scheduler, context hook, planner shape, approval, collisions) → table corrected.
2. Missing: workspace-mode definition & session reconnect; declared categories for legal/employee decisions; live-voice number leakage; protection of thresholds/deletes; KPI formula attribution/currency; audit of research and crm/finance writes → added.
3. Flaws: (A) isolation not enforceable in-process / gateway bypass → role allowlist + pinned ws_id + instance stores + honest "logical only"; (B) approval cannot carry business approvals → durable queue + awaiting_approval; (C) regex number verifier and file hash chain weak → slot-based narrative; sqlite triggers + Keychain head hash.
4. Phase ordering → verifier to B2; scheduler/mode selector/approval queue/pending status to B0; planner on router before roles.
5. Cuts → one workspace, three roles, no connector stubs, one template, no cross-verify of recommendations, device tokens not in B0 unless needed for remote approval.
