# JARVIS Phase 0: PROVE & SECURE (Master Plan)

Branch: `dev/phase-0`, cut from `dev/audit-docs` @ `9060f2b`. Target: Mac M1, 8 GB RAM, limited disk. **No new dependencies were added.** The work uses PyQt6, FastAPI, pyobjc and pyautogui, which were already installed.

## Objective
Make the existing JARVIS dependable before adding capabilities, without rewriting the architecture. The architecture stays the same: the Live loop in `main.py` → tools (inline / `actions/` / MCP / plugins) → HUD confirmation (`core/confirm.py` + `core/approval_queue.py`) → worker/goal engine.

## Order executed

| Stage | Task | Outcome |
|---|---|---|
| A | Reconnaissance | Read docs and state. Three read-only investigations: dashboard audit, approval-path inventory, startup/PTT trace |
| B | Baseline | `python3 -m pytest`: **1355 passed, 13 skipped, 0 failed** (1418 collected; the older STATE.md figure of 1405 does not match) |
| E | C6 goal runner | Done first: the root cause was obvious and the fix was isolated. Commit `f5431ae` |
| F | C2 dashboard | `54b809f` |
| D | C5 startup | `a8d4875` |
| G | C3 central gate | `6565554` |
| H | C4 click-spoofing | `c7991d7` |
| C | C1 real-app smoke | Real `main.py` launches (offscreen, fake key). Found that 7 tools never loaded |
| I | Independent security and code review, then fixes | `0a03b94` (1 critical injection, 1 critical stability bug, 3 high, 4 medium, lows) |
| I | Regression | **1562 passed, 13 skipped, 0 failed**, plus a final real-app relaunch |
| J | Report | `JARVIS_PHASE_0_COMPLETION_REPORT.md` |

**Deviation from the requested order:** C1's live part needs the owner (real key, voice, HUD clicks). So the smoke harness was run where it could be, at the start (R1) and after the fixes (R2-R4). The human-only steps are left as an owner procedure in `JARVIS_END_TO_END_TEST_MATRIX.md`.

## Acceptance criteria by task

| Task | Criterion | Evidence |
|---|---|---|
| C1 | Startup and its subsystems are proven on the real Mac; untestable items are marked honestly | Matrix (20 rows): 9 PASS (observed), 6 BLOCKED (owner key / human), 5 NOT VERIFIED live |
| C5 | Config failures are visible; repeated PTT cycles create no duplicate listeners; audio and threads are released; critical init failures are reported; existing startup is intact | `test_startup_reliability.py`, `test_push_to_talk_lifecycle.py` (a test that fails on the old code); live R2-R4 |
| C6 | Repeated reconnects never create duplicate workers | `test_goal_runner_lifecycle.py` (14 tests) |
| C2 | Unauthenticated requests are rejected; revoked and expired credentials are rejected; sensitive operations are authorized | `test_dashboard_security.py` (30); live curl 401/411, loopback bind |
| C3 | Every sensitive execution path goes through the central policy | `test_central_policy.py` (43, using the real `main.py` dispatchers) |
| C4 | A simulated AI click cannot authorize; a human approval still works | `test_click_spoofing.py` (20, including the real banner via QTest) |

## Constraints respected
- The architecture was not rewritten and no features were removed. Seven tools that had been silently dropped were restored.
- `main.py`, `dashboard/server.py` and `actions/browser_control.py` keep CRLF line endings, which a test checks.
- No secrets were read or printed. Live runs used a deliberately fake key in a scratch copy, and the leak checks counted 0.
- No real desktop input was posted, and nothing destructive was run.
