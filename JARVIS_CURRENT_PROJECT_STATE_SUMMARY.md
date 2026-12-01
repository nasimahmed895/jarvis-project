# JARVIS — Current Project State (Summary)

**Generated:** 2026-11-30

**Revision:** `agentick-mode` @ `4d559f9`

**Version:** `0.5.0-dev`

**Full detail:** [`JARVIS_CURRENT_PROJECT_STATE_HANDOFF.md`](JARVIS_CURRENT_PROJECT_STATE_HANDOFF.md). Read that before changing code. Where an older document disagrees with this one, see handoff §16.

## What JARVIS is
JARVIS is a voice-first personal and business AI assistant for **macOS on Apple silicon (M1, 8 GB)**.

**Voice and interface**
- Gemini Live handles real-time voice.
- A PyQt6 holographic HUD is the main interface.

**Tools**
- 79 native tools: 68 `actions/*.py` plus 11 inline in `main.py`.
- They cover browser, desktop, files, mail, calendar, messages, code and research.

**Agent engine**
- Planner → worker → verifier, with acceptance criteria.
- Goal trees, roles and modes.
- A scheduler.

**Approval and stop**
- A central approval gate where **only the HUD can approve**.
- A kill switch.

**Data and outside reach**
- Encrypted memory plus per-domain SQLite stores.
- A local FastAPI dashboard.
- A Flutter Android companion.
- Gmail/Calendar connectors.
- A multi-vendor LLM router.

**Code layout**
- Python: `main.py` (3.5k lines), `ui.py` (8.6k lines), `core/` (~23.5k lines), `actions/` (~24.8k lines), `dashboard/`, `market/`, `scripts/`.
- Flutter: `mobile/jarvis_companion`.

## Status at a glance

| Phase | Code | Automated tests | Security review | Real Mac / real API |
|---|---|---|---|---|
| 0 Prove & Secure | ✅ | ✅ | ✅ (R11 Host allow-list open) | ❌ C1 smoke never done on a real Mac |
| 1 Reliable Autonomy | ✅ (micro-path is dead code) | ✅ incl. e2e with fakes | ✅ | ❌ |
| 2 Tool Quality | ✅ | ✅ contract suite | ✅ | ❌ |
| 3 Platform & Security | ✅ partial (AES removal, Host allow-list, logging not done) | ✅ | ✅ | ❌ CI never run |
| 4 Business & Orchestration | ✅ (P4.1 stores/KPI not built) | ✅ | ✅ | ❌ |
| 5 External Reach & Release | ✅ partial (offline STT unwired, phone approval design-only) | ✅ | ✅ | ❌ no Google account, no device |

**Bottom line:**
- Everything is implemented and unit- or fake-e2e-tested.
- **Nothing is verified on the real Mac or against real accounts.** There are about 54 pending checks in `docs/JARVIS_VALIDATION_REGISTER.md`.
- **Not production-ready.**

## Verified in this audit
- **Full suite:**
  - 2,604 collected, **2,569 passed, 0 failed, 35 skipped**.
  - Skips: live/paid tests, reportlab missing, contract N/A.
  - Environment: Python 3.14.0, M1, offscreen.
  - Finished 2026-11-30 19:06 +0600.
- **`scripts/selftest.py`:** PASS 11/11. 68 actions load; 136 MB RSS for core plus tools.
- **`scripts/validate_config.py`:** OK, with 3 warnings.
- **Working tree:** clean. No application code was changed.

## Top risks (act on these first)
1. **Gemini key:**
   - It was exposed during Phase 3 and **has not been rotated**.
   - It is still **plaintext in `config/api_keys.json` (mode 0644)**.
   - Owner action: rotate it, then run `scripts/migrate_keys_to_keychain.py`, then `chmod 600`.
2. **`file_processor` action `run` executes Python with no approval gate.**
   - It is classed L2/allow (`actions/file_processor.py:469-481`).
   - It bypasses the L3 gates on shell and python_exec.
3. **No real-world validation** of voice, HUD approvals, kill switch, dashboard over TLS, or connectors.
4. **Git:**
   - `agentick-mode` was **pushed** to origin (18:55), although the phase docs say "not pushed".
   - `main` is 81 commits behind.
   - `main`'s tip deletes 104 test files.
   - The merge needs an owner decision.
5. **Dashboard debt:**
   - AES-CBC without a MAC, plus a runtime CryptoJS download.
   - No Host allow-list.
   - Remote `/api/command` LVL2 counts as attended (owner decision).
6. **Other debt:**
   - Vector memory text is unencrypted.
   - The wake word does a runtime `pip install`.
   - Some approval-classifier and mode keys name tools that don't exist.

## Key commands
```bash
python3 scripts/selftest.py --brief                 # headless health check
python3 scripts/validate_config.py                  # config sanity, never prints secrets
QT_QPA_PLATFORM=offscreen python3 -m pytest -p no:cacheprovider    # full offline suite
python3 scripts/tool_inventory.py                   # regenerate docs/JARVIS_TOOL_REGISTRY.md after adding a tool
python3 main.py                                     # the app (real Mac only)
# NEVER set JARVIS_LIVE=1 without owner approval: it spends real API credit.
```

## Where things live

| Concern | File(s) |
|---|---|
| Enforcement gate | `core/policy.py` (`authorize`, line 322) |
| Approval classification | `core/approval.py` |
| HUD approval and approval queue | `core/confirm.py`, `core/approval_queue.py` |
| Agent engine | `core/{planner,worker,tasks,goals,goal_runner,goal_store,goal_tree,verification,llm_seam}.py` |
| Live voice loop | `main.py` (`run` at line 2974; `_execute_tool_inner` at line 1487) |
| Providers | `core/providers/` |
| Connectors | `core/connectors/` |
| Secrets | `core/secrets.py` |
| Dashboard | `dashboard/server.py` |
| Mobile | `mobile/jarvis_companion/lib/` |
| Status docs (current) | this summary, the handoff, `docs/JARVIS_VALIDATION_REGISTER.md`, `docs/JARVIS_PHASE_5_RELEASE_CHECKLIST.md`, `docs/JARVIS_TOOL_REGISTRY.md` |
| Status docs (stale) | `.claude/project/STATE.md`, `TASK_BOARD.md`, root `JARVIS_AI_HANDOFF.md`, `JARVIS_MASTER_DOCUMENTATION.md`, `docs/KNOWN_LIMITATIONS.md`, `docs/JARVIS_PRODUCTION_READINESS_CHECKLIST.md`, `readme.md` |

## Rules for whoever continues
**Before changing anything**
- Inspect the code before you change it.
- Re-run the tests.

**Architecture and security**
- Keep the central gate as the single enforcement point, on both the live path and the worker path.
- Keep the security invariants: deny unknown tools, L3 always gated, args-bound single-use grants, HUD-only approval, HUD-only kill-switch reset, taint on untrusted output, no secrets in logs or tests.

**Reporting**
- Never call a feature done without code and test evidence.
- Never call it working without real-world evidence.

**Git**
- **Never merge, push or rewrite history without owner permission.**

**Owner decisions**
- Ask the owner only for real decisions: key rotation, merge strategy, remote LVL2 policy, phone approval, paid keys, model downloads, business scope.
- Refresh `.claude/project/STATE.md` first; it still says "Phase 1 planning".
