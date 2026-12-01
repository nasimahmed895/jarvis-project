# State

## Current: Facebook integration (branch dev/facebook-p0, from agentick-mode @ 48ac171)
phase: FB-P0 audit DONE (registry rows blocked: 260-feature list not supplied); FB-P1 Meta connector + draft-bound publish slice CODE+TESTS DONE; live validation PENDING (V-FB-01..07)
last_completed_task: facebook tool + Meta connector + store; code review (15) + security audit (14) fixed except 2 owner decisions
suite: 2702 passed, 35 skipped, 0 failed (baseline 2614/36/0); selftest PASS; CI ruff clean
next_task: FB-P3 photo posts / scheduled publish / content calendar / dashboard read routes (docs/FACEBOOK_IMPLEMENTATION_ROADMAP.md)
blocking: (1) owner must paste 260-feature list; (2) owner decision: default standing_excluded_hosts for facebook.com/messenger.com; (3) owner decision: shell/python_exec access to Keychain + memory/; (4) owner Meta dev app + test Page for live checks
merge_push: NONE without owner permission
last_checkpoint: 2026-12-01

## Previous state

strategy: BUILD ALL PHASES (P0-P5) → AUTOMATED TESTING → INTEGRATION REVIEW → FINAL REAL-WORLD TESTING → FIX → VERIFY → RELEASE (owner, 2026-11-30)
phase: Phase 0 frozen on dev/phase-0 @ 8d9d8ce (code-level VERIFIED; real-Mac checks PENDING → final stage). Phase 1 planning on dev/phase-1
last_completed_task: C6, C2, C5, C3, C4 implemented + independent security/code review fixes (0a03b94); C1 real-app smoke (offscreen, fake key) R1-R4
suite: 1562 passed, 13 skipped, 0 failed (baseline 1355/13/0)
next_task: Phase 1 P1.1 (typed refusal) per docs/JARVIS_MASTER_ROADMAP_P1_P5.md; real-Mac checks tracked in docs/JARVIS_VALIDATION_REGISTER.md (deferred to final stage)
merge_push: NONE without owner permission
blocking: none for development; owner decisions listed in roadmap (defaults in use)
last_checkpoint: 2026-11-30

## Resume
Read docs/JARVIS_PHASE_0_COMPLETION_REPORT.md, then JARVIS_CRITICAL_BUG_TRACKER.md and JARVIS_SECURITY_AUDIT.md.

## Previous state (cycle 2)

phase: cycle-2 (goal-engine hardening) COMPLETE on branch dev/cycle-2-hardening — AWAITING OWNER REVIEW before merge/integration
last_completed_task: S1 trust mode, S2 finance/crm/payment gating, S3 cancellation lifecycle, G1 router wiring, G2 e2e, review fixes, partial live tests (Gemini only)
suite: 1405 passed, 13 skipped (4 old + 9 live opt-in), 0 failed; 3 consecutive full runs identical
next_task: (1) run tests/live with a SECOND provider key (independent judge is the key unproven claim); (2) owner launches the real app once and exercises `goal delegate/cancel` + HUD; (3) click-spoofing hole; (4) REFUSED sentinel for tools
blocking: second provider key; owner time for a real app run; owner review of behaviour changes (trust no longer skips any gate; owner-cancelled goal = CANCELLED)
last_checkpoint: 2026-11-30

## Workspace
- Protected original: /Users/pcm1-v4/Desktop/root/project/jarvis-project (agentick-mode @ 38fa749, untouched)
- Dev worktree: /Users/pcm1-v4/Desktop/root/project/jarvis-dev — branches dev/cycle-1 (base) and dev/cycle-2-hardening (this cycle)
- Backup: /Users/pcm1-v4/Desktop/root/project/jarvis-backups/ ; tag backup/pre-cycle-1

## Resume
Read .claude/project/reports/CYCLE2_REPORT.md, then docs/IMPLEMENTATION_STATUS.md, docs/KNOWN_LIMITATIONS.md.
