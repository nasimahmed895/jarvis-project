# JARVIS Phase 2 — Tool Quality (Master Plan)

Branch `dev/phase-2` (from `dev/phase-1`). Source of truth: `docs/JARVIS_MASTER_ROADMAP_P1_P5.md` §Phase 2 + owner directive P2-01…P2-07.

## Baseline (P2-01 reconnaissance, read-only)
- 62 file-backed action tools (`actions/*.py` via `core/action_loader`) + 11 native tools in `main.py` `TOOL_DECLARATIONS` = **73 tools** (the "72" in older docs predates `schedule`).
- 0 actions rejected at load (Phase 0 loader fix).
- Name-match coverage scan: every tool name appears in some test except `credential`, `vision_analyze` — coverage by name is NOT evidence; P2-02 replaces it with a contract suite.

## Tasks
| ID | Task | Deliverable | Exit evidence |
|---|---|---|---|
| P2-01 | Authoritative tool registry | `scripts/tool_inventory.py` → `docs/JARVIS_PHASE_2_TOOL_AUDIT.md` (name, module, actions, schema, policy class per action, untrusted-source / outbound flags, callers, deps, test files) | generator test: registry == loaded tools |
| P2-02 | Contract suite over every tool | `tests/contract/test_tool_contracts.py` parametrised over the live registry: schema valid (Gemini types), unknown action → error not success, missing required args → error, every action classified, LVL3 → gated, untrusted sources enveloped, no handler raises raw exceptions through the registry, results are str | 100% of registered tools have an explicit contract status; per-tool table in TEST_MATRIX |
| P2-03 | Broken tools | weather_report, youtube_video, send_message (mac), computer_control Retina scaling — root cause first | per-tool regression tests; live checks PENDING |
| P2-04 | Execution reliability | standard result envelope helpers (ok/err/refused), per-tool timeout in dispatch, cancellation, duplicate side-effect guard (idempotency key for outbound tools), output validation | tests |
| P2-05 | Script execution safety | audit every eval/exec/subprocess/osascript/shell=True site; ban f-string splicing into scripts (lint test); constrained interfaces | audit table + lint test |
| P2-06 | Dependency cleanup | `pip check`, unused-import scan of requirements, remove runtime `pip install` | import smoke; requirements diff |
| P2-07 | Tool documentation | generated reference (P2-01 doc) | doc test |

## Out of scope / deferred
- Real-world verification of any tool (final stage).
