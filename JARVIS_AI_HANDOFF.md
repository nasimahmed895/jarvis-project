# JARVIS — AI HANDOFF CONTEXT

**Purpose of this document:** give another AI (ChatGPT, Claude, etc.) enough verified context to continue developing JARVIS without re-investigating the repository. Read it fully before proposing changes.
**Snapshot:** 2026-11-30 · branch `dev/audit-docs` (HEAD `226e24d`), 21 commits ahead of `main` (`38fa749`). Companion files: `JARVIS_MASTER_DOCUMENTATION.md`, `JARVIS_DEVELOPMENT_ROADMAP.md`.

## 0. Ground rules for whoever continues

1. **Evidence over claims.** This project has an explicit honesty rule: never report a feature as done without a test or observed behaviour. Use labels COMPLETED / PARTIALLY COMPLETED / ATTEMPTED / BLOCKED / NOT PERFORMED.
2. **The running app has not been launched in recent cycles.** Statuses below are from code + automated tests (mostly with mocks). "Wired" = reachable from `main.py`, not "observed working".
3. **Never put secrets in code or git.** Keys come from the OS keychain (`keyring`) or env vars; `config/api_keys.json` is a gitignored local fallback.
4. **Preserve safety invariants** (§11): consequential actions must fail closed without the HUD; the model must never be able to approve its own actions; trust mode is consent-only.
5. **`main.py` uses CRLF line endings** — preserve them when editing (a test checks this).
6. Target hardware: **Mac M1, 8 GB RAM**, ~95% full disk. No heavy local models; SQLite only; bounded retries.
7. Run tests: `python3 -m pytest -o addopts="--strict-markers"` → expected **1405 passed, 13 skipped, 0 failed** (~60 s). Live tests: `JARVIS_LIVE=1 JARVIS_LIVE_ENV_FILE=~/keys.env python3 -m pytest tests/live -v -rs` (spends real credit, $0.50 cap).

## 1. What JARVIS is

A **Python desktop voice assistant** ("MARK LV") that:
- holds a **real-time Gemini Live API session** (mic audio up, native speech down) with ~72 function-calling tools;
- shows a **PyQt6 HUD** with an animated lip-synced avatar, text input, settings, memory panel and approval buttons;
- can control the **browser** (Playwright + AppleScript), the **computer** (pyautogui, osascript, Windows APIs), **files**, **macOS apps** (Mail, Calendar, Contacts, Reminders), do **web research**, and keep **personal databases** (CRM, finance, projects, todos, habits, commitments, travel);
- has an **agent engine** (planner → worker) and a **goal engine** that only declares success with verified evidence;
- exposes a **remote dashboard** (FastAPI) for phone control;
- includes a **crypto market research** package (read-only Binance data).

## 2. Vision

- Short-term: a reliable, safe, autonomous personal assistant on Mac M1 8 GB.
- Medium-term: multi-provider AI (Claude/OpenAI/Gemini) with routing, fallback and cross-verification; autonomous workspace (coding/research) with verification.
- Long-term: a "one-man-army" orchestrator — user states any outcome (business revenue, thesis, job hunt, wedding, product launch), JARVIS decomposes it into a goal tree, assigns roles, executes, monitors, reports and evaluates; Autonomous Business Manager; Digital Operator (social/web/marketing via official APIs only); Android client. All on **one brain** (roles = prompt + tool allowlist, not separate systems).
Design sources: `.claude/project/MASTER_PLAN.md`, `.claude/project/BUSINESS_MANAGER_DESIGN.md` (v2), `docs/MASTER_ARCHITECTURE.md`, `.claude/plans/lively-gliding-gray.md` (3,520-line orchestrator plan, awaiting owner decisions in its §48).

## 3. Current development stage

**Stage 3 (Tool-Enabled AI Assistant) — met in code. Stage 4 (Autonomous AI Agent) — partially: engine built, wired, tested with fakes and a few live Gemini calls, never exercised through the live voice app.** Isolated Stage 5 elements (remote dashboard, proactive behaviour, multi-provider library). Stage 6 not started.

## 4. How the system works

### 4.1 Startup (`main.py:3203` `main()`)
1. Main thread: `JarvisUI("face.png")` (PyQt6) → `ui.root.mainloop()`.
2. Daemon thread `runner`: `ui.wait_for_api_key()` (polls until setup overlay has `gemini_api_key` + `os_system` in `config/api_keys.json`) → `JarvisLive(ui)` → `asyncio.run(jarvis.run())`.
3. `JarvisLive.__init__` (747-829): discover actions/plugins, open `memory/tasks.sqlite`, journal, reflection state, vectors DB; MCP boot thread (`config/mcp_servers.json` if present); reflection thread; re-apply PTT setting.
4. `run()` (2841-3201): start dashboard (process lifetime, 0.0.0.0:8000/8001); then reconnect loop. Each Live session runs a TaskGroup: audio send/listen/receive/play, TaskWorker, goal-runner configure + reconcile thread, system monitor (10 s), background topic monitor (30 min), proactive mode (60 s tick), sleep watch, phone relay; plus unfinished-task notice and morning briefing.
5. Qt↔asyncio bridge: Qt → `asyncio.run_coroutine_threadsafe`/`call_soon_threadsafe`; asyncio → Qt signals.

### 4.2 Conversation turn
- Session config `_build_config` (`main.py:1222-1334`): response modality AUDIO, input+output transcription, system instruction = time + identity + memory block + `core/prompt.txt` (placeholders `{assistant_name}`, `{platform}`, `{capabilities}`, `{limits}` generated at runtime), session resumption, sliding-window compression, voice, proactive audio, VAD (550 ms silence).
- Tools: `function_declarations` = 10–11 inline declarations (`main.py:361-607`) + action `TOOL` dicts + plugins + MCP.
- Mic: sounddevice 16 kHz int16 → `send_realtime_input`; keepalive silence every 5 s; gated by wake word / PTT / "assistant is speaking" / EchoGuard tail.
- Text: HUD `QLineEdit` → `on_text_command` → `send_client_content`. Dashboard `/api/command`, `/ws`, `/ws/phone-audio` feed the same session.
- Tool call → `_execute_tool_inner` (`main.py:1396-1778`): inline → action registry → MCP → plugins; blocking work in executor; result (or error text) returned as FunctionResponse; journal entry per call.
- Output: 24 kHz PCM → RawOutputStream (≤200 ms batches) → speakers; formant FFT + transcript → visemes → avatar.

### 4.3 Models (`core/gemini.py`)
- Live: `models/gemini-3.1-flash-live-preview` → `models/gemini-2.5-flash-native-audio-preview-12-2025`; API `v1alpha` → `v1beta`; 15 s connect timeout; step down on quota/"gone".
- One-shot `call(contents, tier=FAST|SMART|SEARCH)`: ladders at `core/gemini.py:130-145` over `gemini-2.5-flash-lite`, `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`, `gemini-flash-lite-latest`, `gemini-2.5-flash`, `gemini-3.5-flash`, `gemini-3.6-flash`, `gemini-3-flash-preview`, `gemini-flash-latest`; cooldown on failure. **Only `gemini-2.5-flash` is confirmed live**; others unverified.
- Embeddings: `gemini-embedding-001`.
- API key lookup: `core/gemini.api_key()` = keychain → JSON; **but** Live session uses `main._get_api_key()` = JSON only (`main.py:315`) — inconsistency (bug).
- Provider router (`core/providers/`): Gemini `gemini-2.5-flash`, Anthropic `claude-sonnet-5-5`, OpenAI `gpt-4o-mini` (via requests; SDK not installed). Keys from env `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` / `OPENAI_API_KEY`; `runtime.py` bridges the app's Gemini key in-process. Modes manual/auto/rotation/fallback(default), cross-verify, circuit breaker, budget $2/day, usage log without prompts. **In the app it is used only as the goal-verification judge.** Planner uses Gemini via `core/llm_seam.py` unless `config/providers.json` sets `use_router_for_agents: true` (file absent).
- Dead: `core/llm_client.py` (Ollama/OpenAI/Anthropic) — the HUD setup still asks for "LLM provider/model/key" but nothing reads them.

### 4.4 Agent engine
- `agent` inline tool (`main.py:1592-1680`): plan / list / status / cancel / result.
- `core/planner.py`: `plan_goal` → SMART model JSON `{"plan":[{id,verb,tool,args,deps,verify}]}`, `_MAX_STEPS=24`, `_validate` (unknown tools, dup ids, forward deps), `commit_plan` (task held `awaiting_user` during insert), `replan_from`/`commit_replan`.
- `core/tasks.py`: SQLite (WAL, single connection, global RLock); priority then FIFO; `ready_steps` checks deps in SQL; `cancel_task` idempotent with hooks.
- `core/worker.py`: `_MAX_INFLIGHT=3`, per-step timeouts, verification kinds `result_contains, result_not_empty, exit_zero, stdout_contains, url_contains, url_changed, page_contains, file_exists` (818-855), repair ≤2 then replan ≤2, `[CONFIRMATION_PENDING]` → step `awaiting_user` linked to durable approval, `_rehydrate` after crash, killswitch check (245), cancellation discards late results.
- Worker dispatch `main._agent_dispatch` (forbidden tools list `main.py:923`) uses contextvars-preserving thread dispatch so "unattended step" rules reach tool threads.
- Unwired but tested: `core/microtask.py` (direct tool run for simple requests), `core/resource_gate.py` (adaptive inflight by CPU/RAM; worker uses `OPEN_GATE`).
- Not started: `core/scheduler.py` (cron/interval/once) — and `_fire` creates tasks without planning steps. `core/notify.py` durable notification queue — unused.
- No multi-agent communication exists.

### 4.5 Goal engine (`goal` action)
Flow (`core/goal_runner.py`): `delegate` → criteria (`goals.derive_criteria` or owner `manual_spec`; none usable ⇒ `blocked`, never invented) → plan (goal tool excluded) → `assess_feasibility` → `GoalStore.create` → `commit_plan` → executing → `on_task_terminal` gathers real step records → `verification.verify_goal` (deterministic checks by code; judged checks by a different provider; same-provider ⇒ capped PARTIAL) → report. `GoalStore.set_status("completed")` refused unless `can_complete` (≥1 verified outcome-anchored criterion). Statuses: accepted, planning, executing, verifying, completed, partial, blocked, failed, cancelled. `reconcile()` at startup. Approval: status/report/list LVL1, delegate/cancel LVL2. Wired at `main.py:2972-2982` **inside the per-session block (re-runs on every reconnect — bug)**.

## 5. Voice architecture

| Piece | Reality |
|---|---|
| STT/TTS | Gemini Live (cloud). Local `core/stt.py`/`core/tts.py` are dead code from an older project |
| Wake word | openwakeword "hey_jarvis" (thr 0.5), **off by default**; auto-sleep 120 s; installed at runtime via pip (not in requirements) |
| Push-to-talk | Ctrl+Space; global on Windows (`core/hotkey.py` GetAsyncKeyState); window-scoped QShortcut on mac/Linux; **bug:** saved-on PTT leaves mic closed after restart on mac/Linux |
| Barge-in | voice barge-in disabled (mic callback returns while speaking); Esc/button drains local queue only |
| Echo | `core/echo.py` EchoGuard drops tail matching own speech; no AEC |
| Devices | `core/audio_devices.py` named/measured picker |
| Avatar | `core/avatar.py`, `avatar_mesh.py`, `face_model.obj` (MediaPipe mesh), `viseme.py` |
| Instant ack | short reply in user's language before long tasks |

## 6. Memory architecture

- `memory/memory_manager.py`: dict in `memory/long_term.json`, Fernet-encrypted (key: keychain → `config/.memory_key` 0600); writes plaintext backup on first encryption; values ≤380 chars, total ≤200 KB, score-based trimming; categories incl. identity and `learned`.
- Prompt injection: once per connect (identity, recent, key index, learned). Not refreshed mid-session.
- `recall_memory` lexical; `semantic_recall` via `core/vectors.py` (SQLite + Gemini embeddings + in-process cosine; substring fallback). Only new `save_memory` calls are indexed (no backfill). Forget cascades to vectors.
- Journal `memory/journal/YYYY-MM-DD.jsonl` (every tool call/result). Reflection once at start if ≥20 h. Session summary → next briefing. Session resumption handle 12 h (`core/session_store.py`). `memory/user_profile.py` only for form filling. `core/context_buffer.py` in-memory multimodal events.
- Settings: `memory/config_manager.py` → `config/api_keys.json` (names, OS, voice, wake/PTT/briefing flags, devices, HUD style, plugin config).

## 7. Automation capabilities — dispatch, discovery, protocols

- **Action contract:** `actions/<file>.py` with `TOOL = {"name", "description", "parameters" (Gemini schema, uppercase types e.g. "OBJECT"), "handler", optional "behavior"/"scheduling"}`. Name regex `^[a-zA-Z_][a-zA-Z0-9_]{0,63}$`; must not collide with inline names. Handler gets only declared kwargs from `{player, speak, response, session_memory}`. Files starting with `_` are skipped.
- **Plugin contract:** `plugins/<file>.py` with `PLUGIN` dict + `run(parameters, player, session_memory)`; optional `PLUGIN_SETTINGS`. Template: `plugins/_template.py`.
- **MCP:** `core/mcp_client.py`, stdio JSON-RPC 2.0, line-delimited; config `config/mcp_servers.json` (see `.example`); tools `mcp__<server>__<tool>`; schema types upper-cased; **no approval gate**.
- **Gating is per action** — each handler calls `core/approval.require/gate` or `core/confirm.request`. The dispatcher does not classify calls.

## 8. Tool catalogue (61 action tools + 11 inline)

Inline (`main.py`): system_status, screen_process, vision_stream, close_camera, manage_monitor, shutdown_jarvis, save_memory, semantic_recall, recall_memory, agent, undo.

Gate: confirm = `core/confirm.request`; LVLn = `core/approval`. Status: C = COMPLETE (implemented + tests), P = PARTIAL, S = stub-like.

| Tool (file) | Function | Deps / OS | Gate | Tests | Status |
|---|---|---|---|---|---|
| ai_site | drive ChatGPT/Claude/Gemini web UIs | browser_control | upload LVL2 | yes | C (selector-fragile) |
| birthdays | upcoming birthdays from CRM | sqlite | – | yes | C |
| browser_control | full browser automation | Playwright, CDP, AppleScript | consent; fill_form & start_debug confirm | 8+ files | C (`download` verb has no handler) |
| browser_flow | multi-step sequences, CAPTCHA pause | bc | inherits | yes | C |
| calendar_manager | list/add events | Calendar.app (mac) | – | mocked | C (mac) |
| code_helper | write/edit/run/fix code | Gemini, subprocess | run/build/screen_debug LVL3 | thin | P |
| commitments | track promises | sqlite | – | yes | C |
| computer_control | click/type/hotkey/scroll/drag/clipboard/screen_find | pyautogui, Gemini vision | **none** | **none** | P (Retina scaling risk) |
| computer_settings | volume, brightness, windows, wifi, power | osascript / Windows APIs | confirm for power/wifi | none | P |
| contacts_manager | search contacts | Contacts.app (mac) | – | mocked | C |
| context_recall | query context buffer | – | – | yes | C |
| credential | keyring site logins, login via bc | keyring/Fernet | login LVL2 | none | P |
| crm | contacts, tiers, interactions | sqlite | delete LVL3 | yes | C |
| customer_support | KB search, ticket draft | Gemini, search | open_ticket LVL2 (returns text only) | stubbed | P |
| decide | ranked recommendation | Gemini | – | yes | C |
| desktop_control (desktop.py) | wallpaper, organise desktop, generated code | Gemini, osascript/ctypes | confirm before code | yes | P |
| dev_agent | build/run/fix a project | Gemini, pip, subprocess | LVL3 | yes | P (VS Code open Windows-only) |
| download (downloader.py) | URL → uploads | urllib | – | yes | C |
| education | course/scholarship search, study plan | search, Gemini | enroll LVL3 (text only) | stubbed | P |
| email_manager | list/read/compose/send | Mail.app (mac) | send confirm | yes | C (mac) |
| emotion_adapt | cue detection, tone advice | regex lexicon | – | yes | C |
| file_controller | list/create/delete/move/copy/rename/read/write/find | send2trash, undo | protected paths; **delete ungated** | yes | P |
| file_dedupe | duplicate report | stdlib | – | yes | C |
| file_processor | image/pdf/docx/csv/xlsx/audio/video/zip/pptx ops | Gemini, PIL, pandas… | – | none | P |
| file_watcher | change monitor → journal | stdlib | – | yes | C |
| finance | expenses, invoices, budgets, bills (local) | sqlite | delete/pay LVL3 | yes | C |
| flight_finder | scrape Google Flights + Gemini parse | bc | – | none | P |
| forecast | predictor, risk, scenarios, ledger | core | – | yes | C (risk schedule rule broken) |
| form_fill | fill forms from user profile | bc | submit LVL2 | yes | C |
| game_updater | Steam/Epic install/update | winreg, pywinauto | – | none | P (Windows) |
| gatekeeper | triage email/meetings/calls | core, CRM | – | yes | C |
| goal | delegate/verify goals | goal_runner | delegate/cancel LVL2 | unit + e2e + live | C |
| grounded | time, location, weather (Open-Meteo), news | requests | – | yes | C |
| habit | habits/streaks | sqlite | – | yes | C |
| jobs | listings, cover letter, resume match | search, Gemini | apply LVL3 (text only) | stubbed | P |
| market_research | crypto TA report (Bengali voice summary) | market/, Binance public | – | many | C |
| meeting_prep | meeting brief | Calendar, CRM | – | yes | C |
| morning_briefing | daily digest | stores, search, weather | – | yes | C |
| net_monitor | TCP latency | socket | – | yes | C |
| open_app | launch apps | open -a / Start / gtk-launch | – | none | P |
| payment | prepare/confirm/verify intents | sqlite sandbox | confirm LVL3 | yes | P (no Stripe/PayPal) |
| pdf_generate (pdf_gen.py) | markdown → PDF | reportlab | – | yes | C |
| productivity_report | analytics rollup | stores | – | yes | C |
| project | projects/milestones | sqlite | – | yes | C |
| python_exec | run snippet | subprocess | confirm; refused headless | yes | C |
| real_estate | property search/compare | search, Gemini | inquire LVL2 (text only) | stubbed | P |
| reminder | OS-scheduled notification | launchd/schtasks/systemd | – | none | P |
| report_gen | markdown/docx reports | Gemini, python-docx | – | yes | C |
| research | multi-query cited research | search, requests, Gemini | – | yes | C |
| send_message | WhatsApp/Telegram/Signal/Discord/IG/Messenger | pyautogui keystrokes | confirm | yes | P (`plugins/_whatsapp_core.py` missing; unverified "sent") |
| shell | bounded command | subprocess | confirm; refused headless | yes | C |
| social_media | drafts, hashtags | Gemini | publish LVL2 (text only) | stubbed | P |
| timezone (timezone_util.py) | convert/overlap | zoneinfo | – | yes | C |
| todo | todos/lists | sqlite | – | yes | C |
| travel | trips/legs | sqlite | – | yes | C |
| video_player | play in HUD | QtMultimedia, yt-dlp | – | none | P |
| vision_analyze | OCR + Gemini vision | pytesseract, Gemini | – | yes | C |
| wait_for | poll url/text/file/http | urllib, _mac_chrome | – | none | P |
| weather_report | **opens a Google search tab only** | webbrowser | – | none | S |
| web_search | search/news/research/price/compare | Gemini grounding → DDG | – | indirect | P |
| youtube_video | play/summarize/info/trending | scraping, transcript API | – | none | P (old transcript API) |

Helpers (no TOOL): `_mac_apps` (AppleScript for Mail/Calendar/Contacts/Reminders), `_mac_chrome` (AppleScript Chromium control), `background_monitor`, `proactive`, `screen_processor` (mss/cv2 capture + scene diff), `system_monitor` (psutil/pynvml/wmi).

## 9. Browser automation details
Order in `browser_control`: per-browser first-use HUD consent → macOS Chromium **AppleScript fast path** (real running browser; nav/get_text/tabs/click/type/fill_form/screenshot; JS requires Chrome "Allow JavaScript from Apple Events") → **Playwright** via CDP attach (`--remote-debugging-port=9222`; `start_debug` relaunch behind confirm) or `launch_persistent_context` on the real profile, fallback `~/.jarvis_profiles/<browser>` (headful). Tab anchoring prevents adopting unrelated tabs. `fill_form` always gated (only per-host `trust_site` skips). Autofill prefs under `browser_prefs` in `config/api_keys.json`. Credentials: keyring service `jarvis-assistant`, key `site_cred:<host>`; Fernet fallback `config/site_creds.enc`; passwords never returned to the model.

## 10. Dashboard (`dashboard/server.py`)
FastAPI+uvicorn started by `main.py:2866`; **binds 0.0.0.0** on 8000 (and 8001 TLS alias); self-signed cert generated on first run, **plain HTTP if missing**; `_ensure_network_access` tries to open the firewall (osascript admin / pkexec / UAC); CryptoJS fetched from CDN at import. Auth: 6-char pairing code (10 min, QR in HUD; `/login` rate-limited), in-memory bearer tokens **never expire**, device tokens in browser localStorage, `/api/revoke-devices`; app-layer AES-CBC without MAC. Unauthenticated: `/health` (shows token count), `/login`, `/`, `/dashboard`, `/static/crypto.js`; `/webhook/{name}` HMAC. Endpoints: `/api/command`, `/ws`, `/api/wake`, `/api/data/*` (status, history, overview, tasks, browser, todos, projects, commitments, memory CRUD, journal, predictions, risks, scenarios, contacts, finance, trips, vectors, modules), `/api/v1/metrics`, task progress/history, `/ws/phone-audio`, `/api/upload` (500 MB), `/api/files`, `/uploads/{f}`. UI `static/app.html`. **No approve endpoint** — approvals only via desktop HUD.

## 11. Security model (invariants to keep)
- `core/approval.py`: LVL1 auto; LVL2 HUD unless category auto-allowed in `config/approval.json`, **auto-runs if no HUD bound**; LVL3 always HUD, refused headless. Per-verb rules for finance/crm/goal/code_helper/payment; unknown payment verb ⇒ LVL3.
- `core/confirm.py`: UI-issued token, 90 s, `[CONFIRMATION_PENDING]` marker; resolution only from `ui.py` (~7807).
- `core/approval_queue.py`: durable single-use records bound to sha256(args); approvers "model"/"agent" rejected; revoked on cancel.
- Trust mode (`actions/browser_control.py:50-67`): consent-only; enabling requires HUD; ignored in worker steps.
- `file_controller` protected paths (project code, stores, sqlite, credential dirs, project ancestors).
- Secrets: `core/secrets.py` keychain-first.
- Killswitch: `~/.jarvis_killswitch` flag file only (`JARVIS_KILLSWITCH_FILE`), checked by worker/microtask.
- Undo: in-memory, depth 10.

## 12. Folder structure

```
main.py (runtime)  ui.py (HUD)  setup.py  requirements*.txt  pytest.ini  readme.md  JARVIS_SETUP_GUIDE.md  CLAUDE.md
actions/   67 files (tools + helpers)
core/      engine, voice, safety, stores; core/providers/ (router library)
memory/    memory_manager.py, config_manager.py, user_profile.py (+ runtime dbs, journal/)
market/    providers, data, indicators, analysis, strategies, forecast, backtest, paper, risk, reports, pipeline, advisory
dashboard/ server.py, static/app.html (+ leftover app.html.bak, jarvis-dashboard.html, login.html)
plugins/   _template.py
config/    example configs, icon (real api_keys.json/approval.json/mcp_servers.json/providers.json are local, gitignored or absent)
scripts/   bench_providers.py
tests/     unit/ e2e/ integration/ regression/ live/ fixtures/ + top-level tests (139 files)
docs/      cycle reports (audit, architecture, status, security, tests, performance, limitations, roadmap, changelog)
.claude/project/  STATE.md, MASTER_PLAN.md, TASK_BOARD.md, DECISIONS.md, CYCLE1/2 reports, BUSINESS_MANAGER_DESIGN.md
.claude/plans/    lively-gliding-gray.md (orchestrator plan)
.github/workflows/test.yml
```
Sizes: ~63k lines app Python, ~18.5k lines tests. `main.py` 3,217 lines (mostly class `JarvisLive`), `ui.py` 8,428, `actions/browser_control.py` 3,150.

## 13. Key files → responsibilities (quick map)
- `main.py`: inline tool declarations 361-607; `_agent_dispatch` / forbidden list ~923-989; `_build_config` 1222; `_execute_tool_inner` 1396-1778; audio 1780-2497; dashboard 2866; worker+goal wiring 2966-2994; reconnect loop 3035-3201; `main()` 3203.
- `core/gemini.py`: model ladders 130-145, Live models 162, `call()` 478, `api_key()` ~299.
- `core/planner.py`, `core/worker.py`, `core/tasks.py`, `core/goal_runner.py`, `core/goals.py`, `core/goal_store.py`, `core/verification.py`, `core/llm_seam.py`.
- `core/approval.py`, `core/approval_queue.py`, `core/confirm.py`, `core/secrets.py`, `core/killswitch.py`, `core/undo.py`.
- `core/action_loader.py`, `core/plugin_loader.py`, `core/mcp_client.py`.
- `memory/memory_manager.py`, `memory/config_manager.py`, `core/vectors.py`, `core/session_store.py`, `core/journal.py`, `core/reflection.py`.
- `dashboard/server.py`; `market/pipeline.py`; `actions/browser_control.py`.

## 14. Tests & CI
- 139 test files; markers unit/integration/regression/network/e2e/live. e2e: `tests/e2e/test_goal_{delegation,cancellation,real_actions,via_router}.py` (real worker + stores, fake LLM/tools). Live: `tests/live/test_live_goal_engine.py` (opt-in).
- Verified 2026-11-30: 1405 passed, 13 skipped (4 pre-existing + 9 live opt-in), 0 failed.
- CI: `.github/workflows/test.yml`, ubuntu, Python 3.11/3.12, `requirements-ci.txt` (pytest, cryptography, keyring, requests, google-genai); smoke-import job. No fastapi/PyQt/audio in CI; macOS not in CI; CI not yet run on dev branch.
- History note: commit `38fa749` (head of `main`) deleted all 104 test files; restored on dev branches.

## 15. Current development goals (from `.claude/project/STATE.md`)
Cycle 2 (goal-engine hardening) complete, awaiting owner review before merge. Next: (1) run live tests with a second provider key (independent judge is the key unproven claim); (2) owner launches the real app and exercises `goal delegate/cancel` + HUD; (3) HUD click-spoofing; (4) REFUSED sentinel for tools.

## 16. Known problems and limitations
Security: dashboard 0.0.0.0 + auto firewall + HTTP fallback + non-expiring tokens; no central approval gate (ungated: computer_control, file_controller delete, calendar writes, MCP, plugins); HUD click-spoofing; LVL2 auto-runs headless; no prompt-injection defence; loaders exec any `.py`; unpinned runtime pip; personal journal entries in local git history.
Bugs: Live key path ignores keychain (`main.py:315`); PTT restart bug (mac/Linux); `core/risk.py:118` calls missing `list_schedules`; scheduler unstarted and step-less; goal runner re-configured per reconnect; weather_report returns no data; youtube transcript old API; send_message missing WhatsApp driver; dev_agent VS Code Windows-only; "windows" default OS when config absent; Retina click scaling; refused tool ⇒ step `done`; approvals lost on restart; no crash handler (`JarvisLive.__init__` failure = silent dead HUD); minor: `main.py:3170` local `_conn_backoff`, `JarvisUI.glance` missing `_avatar`, `face.png` absent.
Limits: Gemini-only in practice; free-tier quota; unverified model ids; single process/user; SQLite; inflight 3; plan ≤24 steps; mac-only personal apps; dead code (stt/tts/llm_client/installer) and unused deps (google-api-python-client, google-auth-oauthlib, tinytuya, paho-mqtt, openpyxl); openwakeword missing from requirements.

## 17. Immediate next development tasks (ordered)
1. Owner-present launch + scripted smoke test of the real app; record results.
2. Dashboard hardening (127.0.0.1 default, no auto firewall, no HTTP fallback, token expiry, auth `/health`).
3. Central approval gate in `_execute_tool_inner` and `_agent_dispatch` covering actions, MCP, plugins.
4. Fix Live API key lookup (use `core/gemini.api_key()`), PTT restart bug.
5. HUD click-spoofing mitigation (block computer_control targeting the HUD; require physical input provenance).
6. Move goal-runner configure/reconcile out of the per-session block.
7. REFUSED sentinel → refused steps fail.
8. Second provider key → full `tests/live`.
Full priorities: `JARVIS_DEVELOPMENT_ROADMAP.md`.

## 18. Future plans
Scheduler + goal→plan hook; persistent approvals; provider resilience (429 retry-after, per-model fallback); router for planner; micro-task path + resource gate; role registry; mode selector; Business Manager (B1–B6 in `.claude/project/TASK_BOARD.md`); Digital Operator connectors (official APIs only, never bypass auth/CAPTCHA); Android Flutter client over Tailscale; offline STT; barge-in/AEC; provider-neutral memory.

## 19. Unknown / unverified
- Whether the app runs today on the owner's machine; actual latency/RAM.
- Availability of Live preview and ladder model ids for the owner's key; Anthropic/OpenAI ids and prices.
- Real behaviour of HUD approvals, Mail.app, pyautogui, AppleScript, wake word.
- Why tests were deleted in `38fa749`.
- Primary target OS going forward (plans: Mac M1; much code Windows-tuned).
- Owner's priority between personal-assistant polish vs. business/orchestrator features.

## 20. How to propose changes safely
- Work on a dev branch; keep `main` untouched until owner review.
- Add a regression test for every fix; run the full suite; keep CRLF in `main.py`.
- For new tools: one file in `actions/` with a `TOOL` dict; call `core/approval.require(...)` for any side effect; return explicit failure text (and, once added, the REFUSED sentinel) instead of pretending success.
- Never call payment/social/messaging services without sandbox tests and owner approval.
