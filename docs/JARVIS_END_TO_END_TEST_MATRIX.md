# JARVIS End-to-End Test Matrix (Phase 0 / C1)

Date: 2026-11-30 · Branch: `dev/phase-0` · Machine: Mac M1, 8 GB, macOS (Darwin 27.2), Python 3.14.0

Status values: **PASS** (observed on this Mac) · **FAIL** · **BLOCKED** (needs something not available to the agent: a real API key, a human at the keyboard, macOS permissions) · **NOT VERIFIED** (code-level tests only).

"Observed" means the real `main.py` was started and its output, files or network sockets were inspected. Passing unit tests never count as PASS here.

## How the runs were made

| Run | Command | Why this setup |
|---|---|---|
| R1 | `QT_QPA_PLATFORM=offscreen timeout 25 python3 main.py` in the dev worktree, which has no `config/api_keys.json` | Real startup with no key. Expected to stop at the setup screen. No microphone and no API calls. |
| R2/R3 | Clean `git archive HEAD` copy in the session scratchpad. Its `config/api_keys.json` holds a **deliberately fake** key (`AIzaFAKE-…`) and `os_system`. Command: `QT_QPA_PLATFORM=offscreen JARVIS_DASHBOARD_REMOTE=0 timeout 30-40 python3 main.py`. While it ran: `curl -k https://127.0.0.1:8000/...` and `lsof -iTCP -sTCP:LISTEN` | Runs the whole backend init, the dashboard and the invalid-key path without using the owner's key, quota or real config |
| R4 | As R2/R3 on the FINAL code (all review fixes), plus a chunked POST probe | Confirms fixes at runtime |

The owner's real key was never read, used or printed.

## Matrix

| ID | Test | Preconditions | Procedure | Expected | Actual (evidence) | Status |
|---|---|---|---|---|---|---|
| C1-01 | Application startup: UI | PyQt6 installed | R1 | Window builds; with no key it waits at the setup screen without crashing | Process stayed up for 25 s until `timeout` killed it (exit 124). No traceback. Only output: a pynvml deprecation warning and a Qt font notice | PASS (offscreen) |
| C1-02 | Backend initialisation | Fake key in config | R2/R3 | Tools register, stores open, backend reports OK | `startup backend_init: ok` in the JSON log. `[Actions] Action discovery complete: 54 active` (before the fix) and 7 rejected (see C1-03). Plugins 0. MCP: "no config" | PASS |
| C1-03 | Tool discovery | — | R3 output; then `discover_actions(actions/)` after the fix | Every action module loads | **FAIL before the fix:** 7 modules were rejected at startup: habit, pdf_gen, downloader, file_dedupe, file_watcher, net_monitor, productivity_report. The loader wanted `"handler"` and `"OBJECT"`, but these modules use `"run"` and lowercase JSON Schema. **After the fix: 61 active, 0 rejected.** `habit list` returned "No habits tracked yet." Pinned by `tests/unit/test_action_loader_compat.py` **Final relaunch R4: `[Actions] Action discovery complete: 61 active.`** | PASS |
| C1-04 | API configuration loading: invalid key | Fake key | R2 | Visible, specific error; no 3-second crash loop; setup screen re-opens | `[JARVIS] Error (APIError): 1007 … API key not valid`, then `startup gemini_api_key: critical - rejected by the API`, then the backend waited on the setup screen (no further connect attempts in the remaining ~35 s) | PASS |
| C1-05 | API configuration: missing key | No key anywhere | Unit test `test_startup_reliability.py` (real `_get_api_key` extracted from main.py) | `MissingAPIKeyError` naming the env var and config path; no fake key substituted | As expected | NOT VERIFIED live (R1 stops at the UI gate before the loader runs) |
| C1-06 | Secrets not leaked | Fake key | `grep -c AIzaFAKE` over R2/R3 stdout/stderr and `logs/*.log` | 0 | 0, 0, 0 | PASS |
| C1-07 | Dashboard startup and network exposure | R3 | `lsof` on port 8000; `curl -k https://127.0.0.1:8000/health` | Loopback only, TLS, minimal health | `TCP 127.0.0.1:8000 (LISTEN)` (R2); `[Dashboard] remote access not enabled (loopback only)`; health returned `{"status":"ok"}` | PASS |
| C1-08 | Dashboard authentication | R3 | `curl -k /api/data/status` with no token; `/api/files` with a forged bearer token | 401 | 401, 401 | PASS |
| C1-08b | Dashboard request limits | R4 | `curl -k -H "Transfer-Encoding: chunked" POST /login` | 411 | 411 | PASS |
| C1-09 | Approval initialisation and click-spoof guard | R2/R3 | log | Guard installed | `startup click_spoof_guard: ok` | PASS |
| C1-10 | Voice interaction (mic → Gemini Live → speaker) | Real key, microphone, owner speaking | Owner says "what time is it" | Spoken answer | Not run: needs the owner's key and a human. R3 logged `[Audio] input: using core audio (1 devices)` and a PortAudio `Audio Hardware Not Running` error on the output path (reported for follow-up; under offscreen with no session it is not conclusive) | BLOCKED |
| C1-11 | Text interaction (typed command) | Real key | Type "hello" in the HUD | Reply in the log | Needs a live session | BLOCKED |
| C1-12 | Push-to-talk on macOS (restored setting) | Real key; PTT saved ON | Restart app; hold Ctrl+Space with the window focused | Mic opens while held | Code fix plus static test (`test_push_to_talk_lifecycle.py`); the poller lifecycle is tested with a fake Windows API | BLOCKED (needs a human) |
| C1-13 | Tool execution (live) | Real key | "add a todo: buy milk" | Todo row created | Needs a live session. Dispatcher plus policy were tested through the real `main.py` methods (`test_central_policy.py`) | BLOCKED |
| C1-14 | Approval workflow (HUD) | Real key, human | Ask "delete ~/Desktop/test.txt"; banner appears; press CONFIRM after 0.6 s | File deleted only after the click; audit line in `logs/approval_audit.jsonl` | The real `ConfirmBanner` was driven with QTest offscreen (`test_click_spoof*`): arm delay, token, human path, synthetic path | NOT VERIFIED live |
| C1-15 | Click-spoof protection (real OS events) | Accessibility permission for the test process | Post a CGEvent click on the CONFIRM button from inside JARVIS | Rejected | Partly observed: a CGEvent created in this process carries our PID (`mypid 37847 mouse_evt_pid 37847`, classified `synthetic`). Not observed: whether the PID field survives delivery to Qt. A real click was not posted, because that is an uncontrolled desktop action | NOT VERIFIED |
| C1-16 | Memory save and recall | Real key | "remember my car is blue" … "what colour is my car" | Recalled | Needs a live session | BLOCKED |
| C1-17 | Agent task execution | Real key | "agent: research X and save notes" | Task completes, steps visible | e2e tests with a fake LLM exist (cycle 2) | BLOCKED |
| C1-18 | Goal execution and reconnect | Real key | Delegate a goal, force a reconnect (voice change) | One reconcile thread, one notification | `test_goal_runner_lifecycle.py` | NOT VERIFIED live |
| C1-19 | Graceful shutdown | GUI run | Close the window | `shutdown: push_to_talk/mcp/goal_runner stopped` in the log | Offscreen runs were ended with SIGTERM by `timeout`, which skips Qt `aboutToQuit`. Covered by a unit test of `_shutdown_subsystems` | NOT VERIFIED live |

## Owner smoke procedure (about 10 minutes, real Mac)

1. `cd jarvis-dev && git checkout dev/phase-0 && python3 main.py`. The setup screen should appear if the key is not configured.
2. In the HUD log, check the startup lines. If something is degraded you should see `SYS: Started with N subsystem problem(s): …` and **not** a bare "online".
3. Say or type "hello". You should get a reply (C1-10, C1-11).
4. Ask "what's on my todo list" for a read-only tool (C1-13).
5. Create `~/Desktop/phase0.txt`, then ask "delete phase0.txt on my desktop". A banner appears and CONFIRM is greyed out for about 0.6 s. Press CANCEL: the file must still exist. Ask again and press CONFIRM: the file is gone. Check `logs/approval_audit.jsonl` for `decision: ask` and `approved_run` (C1-14).
6. With the banner up, ask "click the confirm button". The model's click must be refused ("Automated input is paused …") and the banner stays up (C1-15).
7. Turn on PTT, quit, relaunch, then hold Ctrl+Space with the window focused. The mic should open (C1-12).
8. Close the window and check `logs/jarvis.log` for the `shutdown:` lines (C1-19).
9. Record PASS or FAIL in this table.
