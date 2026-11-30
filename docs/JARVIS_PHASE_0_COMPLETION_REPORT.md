# JARVIS Phase 0 Completion Report: PROVE & SECURE

Date: 2026-11-30 · Branch `dev/phase-0` (6 commits on top of `9060f2b`, not merged, not pushed) · 42 files changed, +3905 / −411.

## Verdict
**Phase 0 is NOT complete.** All six tasks are implemented and verified at code level, and the parts that could be run on the real app were run and observed. The live criteria that need the owner are still unverified: voice and text with the real key, HUD approval by a human, the click-spoof check with real OS events, PTT restore on macOS, a reconnect during a goal, and GUI shutdown. Following the instruction "do not mark Phase 0 complete if any critical acceptance criterion remains unverified", the phase stays open until the owner runs the 10-minute procedure in `JARVIS_END_TO_END_TEST_MATRIX.md`.

| Task | Status | What is verified | What is not |
|---|---|---|---|
| C1 Real Mac smoke | **IN PROGRESS** | 9 matrix rows PASS from observed runs of the real `main.py`: startup, backend init, 61 tools loading, invalid-key path, no key leak, loopback-only TLS dashboard, 401s, the 411 body cap, guard installed. It also found bug B18 | 6 BLOCKED (owner key or a human), 5 NOT VERIFIED live |
| C5 Startup reliability | **VERIFIED** (code) · live partial | Key loading, visible failures, subsystem status, PTT duplicate poller (a regression test that fails on the old code), shutdown hook, invalid key observed live | PTT macOS restore and GUI shutdown not observed live |
| C6 Goal runner reconnect | **VERIFIED** (code) | 14 lifecycle tests: startup, single, repeated and concurrent reconnect, disconnect and shutdown mid-run, restart, errors | A real reconnect during a goal |
| C2 Dashboard security | **VERIFIED** | 30 tests, plus observed live: `127.0.0.1:8000` bind, `/health` minimal, 401 unauthenticated and forged, 411 chunked | Remote/TLS mode from a phone |
| C3 Central approval gate | **VERIFIED** (code) | 43 tests on the real `main.py` dispatcher methods with the real confirm and queue: approved, rejected, expired, revoked, modified args, duplicate, unclassified, concurrent, plugin/MCP, worker | Human approval in the live HUD |
| C4 Click-spoofing | **VERIFIED** (code) · provenance **NOT VERIFIED** live | 20 tests, including the real `ConfirmBanner` under QTest: an AI click or keystroke is refused, a human click works, stale tokens are ignored, arm delay | A posted CGEvent reaching the HUD (deliberately not done: uncontrolled desktop input) |

## Repository baseline
- Python 3.14.0 on a Mac M1. Baseline `python3 -m pytest -q -p no:cacheprovider`: **1355 passed, 13 skipped, 0 failed** (1418 collected). The 1405 in STATE.md was stale.
- No `config/api_keys.json` in the dev worktree. The owner's key was never read.

## Critical and high bugs found and fixed (full list: `JARVIS_CRITICAL_BUG_TRACKER.md`, B01-B25)
- **No central approval:** MCP, plugin, file deletion and game installs (which can shut the Mac down) were all ungated, and the approval queue failed open (B13, B14).
- **The model could approve its own HUD confirmation** with click tools (B17).
- **AppleScript injection** gave arbitrary shell with no gate (B22, found by the independent review).
- **Classification bypass** via the `mode` parameter (B23). **No-prompt writes to auto-executed files**, which amounts to code execution (B24).
- **Dashboard:** LAN-exposed by default, firewall edits, tokens never expired, revoke left sessions alive (B10-B12).
- **Goal runner duplicated** on every reconnect, so runs could be double-verified (B01).
- **PTT:** duplicate poller race (B03); mic dead after restart on macOS (B02).
- **Silent startup failures:** missing key looped forever, init crash left a dead HUD, "online" shown after a partial start (B05-B08).
- **7 tools never loaded in the real app**, including Habits (B18).
- **Stability:** an arm-delay timer could SIGABRT the app (B19). A policy-refused worker step was marked done (B20).

## Modified and new files
New:
- `core/policy.py`, `core/input_guard.py`, `core/startup_status.py`
- tests: `test_goal_runner_lifecycle`, `test_dashboard_security`, `test_push_to_talk_lifecycle`, `test_startup_reliability`, `test_central_policy` (+ `_main_dispatch_harness`), `test_click_spoofing`, `test_action_loader_compat`, `test_phase0_review_fixes`
- the 6 `docs/JARVIS_*` documents

Modified:
- `main.py`, `ui.py`, `dashboard/server.py`, `dashboard/static/app.html`
- `core/goal_runner.py`, `core/confirm.py`, `core/approval.py`, `core/approval_queue.py`, `core/hotkey.py`, `core/mcp_client.py`, `core/action_loader.py`
- `actions/browser_control.py`, `actions/downloader.py`, `actions/computer_control.py`, `actions/desktop.py`, `actions/file_controller.py`, `actions/code_helper.py`
- existing tests that call `confirm.resolve`, updated to answer with the request token the way the HUD does

## Test execution summary
| Run | Command | Result |
|---|---|---|
| Baseline | `python3 -m pytest -q -p no:cacheprovider` | 1355 passed, 13 skipped, 0 failed |
| Final | `python3 -m pytest -q -o addopts="--strict-markers" -p no:cacheprovider` | **1562 passed, 13 skipped, 0 failed** (69.8 s) |
| New tests | 8 files | 207 more passing tests. The 13 skipped are the same 9 live opt-in and 4 legacy tests as before |
| Real app R1 | `QT_QPA_PLATFORM=offscreen timeout 25 python3 main.py` | Waited at the setup gate, no crash |
| Real app R2-R4 | scratch copy, fake key, offscreen + curl/lsof | See the matrix. Final R4: 61 actions, loopback TLS dashboard, 401, 411, invalid key → CRITICAL status + setup screen, 0 key leaks |

No failing tests are hidden. One test contract changed intentionally: `/health` no longer returns client and token counts.

## Security findings
See `JARVIS_SECURITY_AUDIT.md`. Every critical, high and medium finding from the independent review is fixed. Open items:
- provenance not verified live
- trusted in-process code boundary
- no prompt-injection defence
- tokens in WebSocket and upload query strings
- legacy AES-CBC layer
- plaintext `api_keys.json`
- no Host allow-list

## Behaviour changes the owner will notice
1. The dashboard is local-only until `JARVIS_DASHBOARD_REMOTE=1` is set (TLS required). The Remote Control QR code explains this.
2. MCP and plugin tools ask on the HUD unless allow-listed in `config/approval_policy.json` (`{"allow_external": [...], "deny": [...]}`). Unknown tools are refused.
3. Deleting files, installing or updating games, and other LVL3 actions without their own gate now show a HUD banner.
4. HUD CONFIRM is greyed out for 0.6 s. An approval right after JARVIS moved the mouse is rejected; just click again.
5. Dashboard tokens expire after 12 h, phone pairings after 30 days. "Revoke devices" logs everyone out.
6. Seven previously missing tools are now available: habit, pdf_generate, download, file_dedupe, file_watcher, net_monitor, productivity_report.

## Remaining blockers
- The **owner's 10-minute live procedure** (matrix steps 1-9). This is the only thing between this branch and a VERIFIED Phase 0.
- PortAudio "Audio Hardware Not Running" appeared in the offscreen runs; it needs to be checked in a real session.

## Recommended next tasks
1. Owner runs the live procedure and records results in the matrix. Then merge `dev/phase-0`.
2. Move the Gemini key into the macOS keychain, and make the setup screen write there.
3. WebSocket first-message auth and download tickets (remove tokens from URLs); drop AES-CBC or move it to GCM; add a Host allow-list.
4. A prompt-injection boundary: tag tool output from web, email and CRM as untrusted, and have the policy escalate LVL2 actions that follow untrusted content.
5. Persist pending approvals across a restart (with an explicit re-confirm).
6. Add Python 3.14 and the PyQt offscreen tests to CI.
