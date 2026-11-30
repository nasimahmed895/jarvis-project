# JARVIS — MASTER PROJECT PROFILE

Audit date: 2026-11-30 · Repository: `jarvis-dev` worktree, branch `dev/audit-docs` (HEAD `226e24d`, 21 commits ahead of `main` @ `38fa749`)
Method: read-only investigation of source, configs, tests, CI and existing docs; three independent read-only code investigators; every load-bearing claim spot-checked by grep; full test suite run.
Nothing in the project was modified by this audit. No secret values were read or reproduced.

> **How to read the statuses**
> - **COMPLETE** — real implementation, reachable from the running app, covered by automated tests (with mocks/fakes unless stated).
> - **PARTIAL** — implemented but limited, untested, partly stubbed, or not wired into the running app.
> - **IN DEVELOPMENT** — actively being built in the current dev cycles (cycle 1–3), library-level done, integration pending.
> - **PLANNED** — exists only as a design document.
> - **NOT IMPLEMENTED** — no code.
> - **UNKNOWN** — cannot be determined from files.
>
> **Global caveat:** the application (voice, HUD, Mac control, browser) has **not been launched** during the recent development cycles on this branch, and this audit did not launch it either (no API key exists in this worktree). Everything below is based on code and tests. Whether the original app works end-to-end on the owner's machine today is **UNKNOWN**.

---

## 1. Project Overview

JARVIS ("MARK LV" in the README) is a **desktop, real-time voice AI assistant written in Python**. It runs as one process with:

- a **PyQt6 HUD** (`ui.py`, 8,428 lines) — animated holographic avatar with lip-sync, waveform, text input, settings, memory panel, approval buttons;
- an **asyncio runtime** (`main.py`, 3,217 lines; mostly one `JarvisLive` class) that holds a **Gemini Live API** session streaming microphone audio up and native speech audio down;
- **72 tools** exposed to the model through function calling (61 auto-discovered modules in `actions/` + 11 inline tools in `main.py`), plus optional MCP servers and drop-in plugins;
- an **agent engine** (planner → worker → verification) and a **goal engine** with acceptance criteria and independent verification;
- local **SQLite / encrypted-JSON stores** for memory, tasks, goals, approvals, CRM, finance, projects, commitments, etc.;
- a **FastAPI remote dashboard** (phone control via QR pairing);
- a **crypto market research package** (`market/`, read-only Binance public data).

Size: ~63k lines of application Python, ~18.5k lines of tests (139 test files). Test suite on this branch: **1405 passed, 13 skipped, 0 failed** (verified by this audit, Python 3.14.0, 61 s).

## 2. Project Vision and Goals

From `readme.md`, `.claude/project/MASTER_PLAN.md`, `.claude/plans/lively-gliding-gray.md` and `.claude/project/BUSINESS_MANAGER_DESIGN.md`:

1. A reliable, autonomous **personal assistant** (voice, memory, web, computer control) running on a **Mac M1 with 8 GB RAM**.
2. **Multi-provider AI** (Claude / OpenAI / Gemini) with manual/auto/rotation/fallback/cross-verify routing and shared context.
3. **One brain, several modes**: Personal, Autonomous Workspace (coding/research), Autonomous Business Manager, Digital Operator (social/web/marketing) — all as *roles* on the same planner/worker, not separate systems.
4. A **"one-man-army" orchestrator**: user states an outcome; JARVIS decomposes it into a goal tree, dispatches work, monitors, reports and evaluates — for any domain (business, study, job hunt, health, research…).
5. An **Android (Flutter) client** to the Mac backend over LAN / Tailscale.
6. **Evidence-based honesty**: nothing reported as completed without verified evidence; owner approval for consequential actions.

## 3. Current Development Stage

**Stage 3 — Tool-Enabled AI Assistant (solid), with substantial Stage 4 — Autonomous AI Agent capabilities implemented but not yet validated in the running app.** Some isolated Stage 5 elements exist.

| Stage | Verdict | Evidence |
|---|---|---|
| 1 Basic Voice Assistant | **Met** (code) | Gemini Live streaming voice, wake word ("Hey Jarvis", off by default), push-to-talk, text input, voice picker (`main.py`, `core/wake_word.py`, `ui.py`) |
| 2 Smart AI Assistant | **Met** (code) | LLM conversation with system prompt + persistent encrypted memory + session resumption + context compression + session summaries |
| 3 Tool-Enabled Assistant | **Met** (code + mocked tests) | 72 tools: browser automation, Mac/Windows control, files, web search, email/calendar (Mac), CRM, finance, reminders, vision, code execution; approval gates |
| 4 Autonomous AI Agent | **Partially met** | Planner (≤24 steps) + worker (deps, 3 inflight, repair×2, replan×2, crash rehydrate) + goal engine (criteria → feasibility → plan → execute → independent verification → evidence report) are wired and tested with fakes; live-tested only against Gemini in tests, **never via the real voice app**. Scheduler is not started; no multi-agent; micro-task path and resource gate unwired. |
| 5 Advanced Personal AI System | **Isolated elements only** | Remote dashboard, proactive check-ins, morning briefing, reflection, multi-provider library. Missing: Gmail/Google/real messaging integrations, offline voice, robust long-horizon autonomy, multi-agent workforce, cross-device client |
| 6 Integrated JARVIS Ecosystem | **Not reached** | No smart-home (tinytuya/paho-mqtt listed but unused), no mobile app, no cross-device sync, no business connectors |

**Why not Stage 4 yet:** autonomy exists only on request (`agent`/`goal` tools); nothing runs on a schedule (scheduler never instantiated); the autonomous path has never been exercised end-to-end through the live voice app; independent (two-provider) verification has not been demonstrated live; several gates and recovery paths are known-incomplete (see §18).

**To reach Stage 4:** launch-and-verify the app; wire the scheduler with a goal→plan hook; make refusals first-class failures; persist approvals across restarts; add a second provider for independent verification; close the HUD click-spoofing and central-gate gaps. See `JARVIS_DEVELOPMENT_ROADMAP.md`.

## 4. Technology Stack

| Layer | Technology |
|---|---|
| Language | Python ≥3.11 (`setup.py`); dev machine runs 3.14.0; CI 3.11/3.12 |
| UI | PyQt6 (QPainter avatar, QtMultimedia video), Qt signals bridge to asyncio |
| Realtime AI | Google Gemini Live API via `google-genai` (`v1alpha`, fallback `v1beta`) |
| Live models | `models/gemini-3.1-flash-live-preview` → fallback `models/gemini-2.5-flash-native-audio-preview-12-2025` (`core/gemini.py:162`) |
| One-shot models | Tiered ladders in `core/gemini.py:130-145` (FAST/SMART/SEARCH) over `gemini-2.5-flash(-lite)`, `gemini-3.x-flash(-lite)`, `gemini-flash-latest`, etc. Several ids are unverified (see §18) |
| Embeddings | `gemini-embedding-001` (`core/vectors.py:38`) |
| Provider layer | `core/providers/`: Gemini (`gemini-2.5-flash`), Anthropic (`claude-sonnet-5-5`), OpenAI (`gpt-4o-mini`, via `requests`) |
| Audio | `sounddevice` (16 kHz in / 24 kHz out), numpy formant FFT for visemes |
| Wake word | `openwakeword` "hey_jarvis" (pip-installed at runtime, not in requirements) |
| Browser | Playwright (persistent context / CDP attach) + AppleScript fast path for Chromium on macOS |
| Desktop control | pyautogui, pyperclip, mss, opencv, osascript (mac), pywinauto/pycaw/wmi/winreg (Windows) |
| Web | Gemini `google_search` grounding, DuckDuckGo (`ddgs`) fallback, requests/bs4, Open-Meteo |
| Storage | SQLite (WAL) stores, Fernet-encrypted JSON (`cryptography`), OS keychain (`keyring`) |
| Dashboard | FastAPI + uvicorn, self-signed TLS, QR pairing (`qrcode`) |
| Documents | reportlab, python-docx, python-pptx, pdfplumber, PyPDF2, PIL, pandas, pydub |
| Media | yt-dlp, youtube-transcript-api |
| Market | Binance public REST, pure-Python indicators |
| Tests/CI | pytest (markers unit/integration/regression/network/e2e/live), GitHub Actions on ubuntu |

## 5. Complete System Architecture

### 5.1 Process / thread layout

```
python main.py
 ├─ Main thread: Qt event loop (JarvisUI / ui.py)  ◄── Qt signals ──┐
 └─ Daemon thread "runner": waits for API key → JarvisLive → asyncio.run(run())
      ├─ __init__: discover actions/plugins, open stores (tasks, journal, vectors),
      │            MCP boot thread, reflection thread (once if >20 h)
      └─ run():
          ├─ Dashboard (FastAPI/uvicorn, 0.0.0.0:8000 + :8001 TLS)   [process lifetime]
          └─ reconnect loop  ──► per Live session TaskGroup:
                ├─ send_audio / listen_audio (mic → Gemini)
                ├─ receive (transcripts, tool calls, audio, resumption handles)
                ├─ play_audio (Gemini PCM → speakers, viseme scheduling)
                ├─ TaskWorker (agent steps, ≤3 inflight)
                ├─ goal_runner configure + reconcile thread
                ├─ system monitor (10 s), background topic monitor (30 min),
                │  proactive check-ins (60 s tick), sleep watch, phone relay
                └─ morning briefing / unfinished-task notice
```

### 5.2 Input → response pipeline

```
Mic (16 kHz PCM) ─► [wake-word gate / PTT gate / echo-tail guard] ─► Gemini Live session
HUD text box ────────────────────────────────────────────────► send_client_content
Phone dashboard (/api/command, /ws, /ws/phone-audio) ─────────► same session
                                                                   │
                               system instruction = time + identity + memory block + core/prompt.txt
                               tools = 11 inline + 61 actions + plugins + MCP (function_declarations)
                                                                   │
                         ┌─────────────── Gemini Live ─────────────┤
                         ▼                                         ▼
               tool_call → _execute_tool_inner             audio + transcripts
               (inline → actions → MCP → plugins)          → speakers + avatar lip-sync
               blocking work in executor;                  → HUD log, journal
               per-action approval/confirm gates
               → FunctionResponse back to session
```

### 5.3 Agent / goal workflow

```
"agent plan <goal>"  or  "goal delegate <goal>"
        │
        ├─ goal engine only: derive acceptance criteria (LLM or owner-supplied)
        │                    → feasibility check → GoalStore (goal_runs.sqlite)
        ▼
planner.plan_goal  (SMART model via core/llm_seam → Gemini; JSON plan ≤24 steps,
                    one tool per step, deps, optional verify)  → _validate
        ▼
tasks.sqlite (task + steps; priority, deps; commit_plan holds task until all steps inserted)
        ▼
TaskWorker loop: ready_steps (SQL dep check) → ≤3 inflight → _agent_dispatch(tool,args)
   ├─ step verify kinds: result_contains, result_not_empty, exit_zero, stdout_contains,
   │                     url_contains, url_changed, page_contains, file_exists
   ├─ failure → LLM repair (≤2) → replan remaining (≤2)
   ├─ gated tool → "[CONFIRMATION_PENDING]" → step awaiting_user → ApprovalQueue → HUD
   └─ crash → rehydrate running→planned (awaiting steps untouched)
        ▼
on_task_terminal → verification.verify_goal
   ├─ deterministic criteria checked by code against real step records
   ├─ judged criteria → different provider than executor (router); same provider ⇒ capped PARTIAL
   └─ COMPLETED only if ≥1 verified outcome-anchored criterion (file/URL/page/exit/independent judge)
        ▼
evidence report; statuses: completed / partial / blocked / failed / cancelled
```

Agent-to-agent communication: **not implemented** (single planner + worker + LLM repair; the "research sub-agent" is just a scoped Gemini call).

### 5.4 Error handling and recovery

- **Live session:** reconnect loop handles GoAway, voluntary reconnect, rejected/expired resumption handle, quota (step down the Live model ladder), server-rejected preview config fields (drop and retry), 1008 expiry, 1007 invalid key (re-open setup overlay), network errors (exponential backoff ≤60 s), failed tool-response send. Session resumption handle persisted 12 h.
- **One-shot calls:** model ladder with cooldown on quota/timeout/unavailable (`core/gemini.py`); `web_search` has a 15-min quota circuit breaker.
- **Provider router:** circuit breaker (quota 300 s / unavailable 30 s / auth 600 s), fallback, budget guard ($2/day default).
- **Agents:** repair/replan, crash rehydrate, goal `reconcile()` on restart, cancellation lifecycle (in-flight results discarded, approvals revoked).
- **Process:** no `sys.excepthook`; if `JarvisLive.__init__` raises, the runner thread dies and the HUD stays up doing nothing. `main.py`/`ui.py` log with `print`; structured JSON logging (`logs/jarvis.log`, rotation 10 MB×5) only for core modules.

## 6. Fully Implemented Features (COMPLETE)

"COMPLETE" here = implemented, wired, automated tests (mocks). Live behaviour unverified unless noted.

**Conversation & UI**
- Real-time voice conversation via Gemini Live, any language; native-audio replies.
- HUD text input; 5 selectable voices switchable live; live HUD re-theming.
- Holographic avatar with formant+transcript lip-sync (`core/avatar*.py`, `core/viseme.py`).
- Session resumption (12 h), sliding-window context compression, session-summary carry-over.
- Wake word "Hey Jarvis" with auto-sleep after 120 s (off by default).
- Manual interrupt (Esc / button) — local audio drain only.
- Morning briefing (on by default), proactive check-ins, background topic monitor, hardware monitor.
- Video playback in the HUD (YouTube/URL/local) — implemented, untested.

**Memory**
- Fernet-encrypted long-term memory (`memory/long_term.json`), key in keychain or `config/.memory_key` (0600); memory panel with delete; lexical `recall_memory`; vector `semantic_recall` (Gemini embeddings); forget cascades to vectors; daily journal (JSONL); undo stack (depth 10, in-memory).

**Tools (selected, COMPLETE)** — browser_control (Playwright/CDP/AppleScript), browser_flow (CAPTCHA pause), form_fill (profile-driven, gated submit), ai_site (drives ChatGPT/Claude/Gemini web UIs), shell & python_exec (HUD-confirmed, refused headless), email_manager (Mail.app; send confirmed), calendar_manager & contacts_manager (macOS), crm, finance (local bookkeeping), project, todo, habit, commitments, travel, birthdays, meeting_prep, morning_briefing, productivity_report, report_gen, pdf_generate, research (cited multi-source), grounded (Open-Meteo weather, time, location, news), decide, forecast (predictor/risk/scenarios/prediction ledger), timezone, net_monitor, file_dedupe, file_watcher, download, vision_analyze (OCR + Gemini vision), context_recall, emotion_adapt, market_research (crypto TA, Bengali voice summary), goal.

**Agent & safety engine**
- Planner + TaskWorker with deps, priorities, repair/replan, crash recovery, step verification.
- Goal engine with acceptance criteria, feasibility, independent-verification rules, evidence reports, cancellation, restart reconcile. Live-tested against Gemini in `tests/live` (one provider only).
- Approval levels LVL1/2/3 (`core/approval.py`), HUD confirmation tokens (`core/confirm.py`), durable approval queue bound to args hash (`core/approval_queue.py`), trust mode reduced to consent-only (cycle 2).
- Secrets: keychain first, encrypted fallbacks; site credentials never returned to the model.
- Remote dashboard with pairing, many data views, file upload, phone mic relay.
- Plugin loader and MCP client (stdio JSON-RPC) — both wired, nothing configured by default.

## 7. Partially Implemented Features (PARTIAL / IN DEVELOPMENT)

| Feature | Status | What is missing |
|---|---|---|
| Multi-provider router (Claude/OpenAI/Gemini) | IN DEVELOPMENT | Library complete + tested; in the app used **only as goal-verification judge**. Voice loop and planner use Gemini directly (`use_router_for_agents` off; no `config/providers.json`). Only Gemini live-tested. |
| Independent verification | IN DEVELOPMENT | Needs a 2nd provider key; with Gemini only, judged criteria are capped at PARTIAL |
| Micro-task fast path (`core/microtask.py`) | IN DEVELOPMENT | Tested, not referenced in `main.py` |
| Adaptive resource gate (`core/resource_gate.py`) | IN DEVELOPMENT | Worker runs with `OPEN_GATE` |
| Scheduler (`core/scheduler.py`) | PARTIAL | Never started; fired tasks would have no steps (no goal→plan hook) |
| Durable notifications (`core/notify.py`) | PARTIAL | Only tests use it; worker built without `notify_queue` |
| Killswitch | PARTIAL | Only a flag file `~/.jarvis_killswitch`; no hotkey/button/endpoint (despite setup guide) |
| Conversation store (provider-neutral) | PARTIAL | Unwired |
| Push-to-talk | PARTIAL | Global on Windows only; on macOS/Linux mic stays closed after restart when PTT was saved on (shortcut installed only on toggle) |
| Voice barge-in | PARTIAL | Disabled while speaking; no server-side interrupt; no AEC (echo-tail guard only) |
| Reflection | PARTIAL | Runs once at start if >20 h since last; no periodic run |
| Emotion adaptation | PARTIAL | Detected, used only to suppress proactive prompts; tone not given to model |
| Vector memory | PARTIAL | Only new `save_memory` calls indexed; no backfill; Gemini-only embeddings |
| computer_control (click/type/screen_find) | PARTIAL | Ungated, untested, possible 2× Retina coordinate error |
| computer_settings, open_app, file_processor, reminder, youtube_video, video_player, wait_for, flight_finder, credential, web_search | PARTIAL | Implemented but no dedicated tests |
| file_controller | PARTIAL | Protected paths + undo, but delete is not approval-gated |
| send_message (WhatsApp/Telegram/…) | PARTIAL | Blind keystroke automation; verified driver `plugins/_whatsapp_core.py` missing; reports "sent" without checking |
| payment | PARTIAL | Local sandbox only; no Stripe/PayPal calls |
| jobs / real_estate / education / customer_support / social_media | PARTIAL | Drafting + search real; "act" verbs (apply, inquire, enroll, open_ticket, publish) only return instruction text |
| dev_agent / code_helper | PARTIAL | LVL3-gated; `_open_vscode` Windows-only paths |
| game_updater | PARTIAL | Windows-centric (Steam/Epic, Turkish UI labels) |
| market paper trading / backtest | PARTIAL | Tested library, not used by any action |
| Setup "LLM provider" choice in HUD | PARTIAL (misleading) | Saved but read only by dead `core/llm_client.py` |

## 8. Planned Features (PLANNED — design only)

- Autonomous Business Manager (workspaces, KPI engine where code computes numbers, policy gateway, roles Finance/KPI, Sales, Risk) — `.claude/project/BUSINESS_MANAGER_DESIGN.md` v2.
- "One-Man-Army" orchestrator: weighted goal trees, dynamic roles, sub-agents, agent bus, evaluation engine, templates, reports — `.claude/plans/lively-gliding-gray.md` (3,520 lines; awaiting owner decisions §48).
- Agent role registry (agents as DB records with tool allowlists).
- Mode selector (personal / workspace / business / digital-ops) with Live session reconnect.
- Digital Operator connectors (Facebook, Instagram, YouTube, TikTok, LinkedIn, X, CMS, ads) — all `not_implemented`.
- Android Flutter client; dashboard per-device expiring tokens, Tailscale.
- Offline STT (whisper.cpp), barge-in, provider-neutral memory.

## 9. AI Models and Intelligence System

- **Conversational brain:** Gemini Live (`core/gemini.py:162`), system prompt from `core/prompt.txt` with runtime-generated self-knowledge (`{assistant_name}`, `{platform}`, `{capabilities}`, `{limits}`), proactive audio, tuned VAD (550 ms silence).
- **One-shot reasoning:** `core/gemini.call(contents, tier=FAST|SMART|SEARCH)` with model ladders and cooldowns. Used by planner (SMART), repair, research, report_gen, code_helper, vision, decide, etc.
- **Planner seam:** `core/llm_seam.py` — Gemini backend by default, router backend behind `use_router_for_agents`.
- **Provider router** (`core/providers/router.py`): modes manual/auto (scored capability .35, preference .20, latency .20, cost .25)/rotation/fallback; cross-verify; budget guard; usage log `logs/provider_usage.jsonl` (no prompt text); key redaction.
- **Verification judge:** router-picked provider ≠ executor (`core/verification.py:125`); `JUDGE_MAX_TOKENS=2048` (fixed after live test found thinking-token truncation).
- **Dead code:** `core/llm_client.py` (Ollama/OpenAI/Anthropic, from an older "MARK XL" project) — no callers.

## 10. Voice and Conversation System

| Component | Implementation | Status |
|---|---|---|
| STT | Gemini Live server-side input transcription | COMPLETE (cloud only) |
| TTS | Gemini Live native audio, 5 voices | COMPLETE (cloud only) |
| Local STT/TTS | `core/stt.py` (Whisper/Vosk), `core/tts.py` (Edge/Kokoro/ElevenLabs) | NOT WIRED (dead code) |
| Wake word | openwakeword "hey_jarvis", threshold 0.5, own thread; off by default | COMPLETE |
| Push-to-talk | Ctrl+Space; global on Windows, window-scoped on mac/Linux | PARTIAL (restart bug) |
| Echo handling | `core/echo.py` EchoGuard drops tail of own speech | PARTIAL (no AEC) |
| Barge-in | voice: disabled; manual Esc/button: local only | PARTIAL |
| Audio devices | named picker, measured devices (`core/audio_devices.py`) | COMPLETE |
| Lip-sync avatar | formant FFT + transcript visemes, MediaPipe mesh | COMPLETE |
| Instant acknowledgment | short reply before long tasks | COMPLETE (code) |
| Offline voice | — | NOT IMPLEMENTED |

## 11. Memory Architecture

```
save_memory ──► memory_manager (long_term.json, Fernet) ──► background index ──► vectors.sqlite (gemini-embedding-001)
                 values ≤380 chars, total ≤200 KB, score-trimmed
connect ──► memory block injected into system prompt (identity, recent, key index, "learned")
recall_memory  = lexical scoring        semantic_recall = cosine over vectors (+ substring fallback)
journal/YYYY-MM-DD.jsonl  = every tool call/result (append-only, gitignored)
reflection (≥20 h) ──► "learned" lessons      session summary ──► next briefing
session_store: resumption handle (12 h)       context_buffer: in-memory multimodal events
domain stores (SQLite): tasks, goal_runs, approvals, crm, finance, projects, commitments, todos,
                        predictions, travel, habits, payments, schedules, notifications
```
Limitations: memory not refreshed mid-session; vectors not backfilled; embeddings Gemini-only; user_profile (form data) separate from prompt memory; plaintext backup `long_term.plaintext.bak` written on first encryption.

## 12. Automation and Tool Capabilities

72 native tools (61 action modules + 11 inline: `system_status, screen_process, vision_stream, close_camera, manage_monitor, shutdown_jarvis, save_memory, semantic_recall, recall_memory, agent, undo`). Full per-module table: `JARVIS_AI_HANDOFF.md` §8.

- **Discovery:** `core/action_loader.py` scans `actions/*.py` (skips `_*`), requires `TOOL = {name, description, parameters (Gemini schema), handler}`; handlers receive only the context kwargs they declare.
- **Plugins:** `plugins/*.py` with `PLUGIN` + `run()`; only `_template.py` ships.
- **MCP:** stdio JSON-RPC client; `config/mcp_servers.json` (absent; example has filesystem/github/notion disabled); tools named `mcp__<server>__<tool>`; **no approval gate on MCP calls**.
- **Browser:** consent → AppleScript fast path (mac Chromium) → Playwright CDP attach or persistent profile; tab anchoring; CAPTCHA pause (never bypass).
- **Computer:** pyautogui/osascript/Windows APIs; screen perception via mss → Gemini Live inline image or Gemini vision.
- **Safety gating** is per-action (not central): see §15.

## 13. API Integrations

| Service | Use | Status |
|---|---|---|
| Google Gemini (Live, generate, embeddings, search grounding) | primary brain | COMPLETE |
| Anthropic / OpenAI | provider router (judge) | IN DEVELOPMENT (no keys, not live-tested) |
| DuckDuckGo (`ddgs`) | search fallback, news | COMPLETE |
| Open-Meteo | weather/geocoding in `grounded` | COMPLETE |
| Binance public REST | crypto market data | COMPLETE (read-only) |
| macOS apps via AppleScript (Mail, Calendar, Contacts, Reminders, Chrome) | personal apps | COMPLETE (mac only, mocked tests) |
| YouTube (scraping, yt-dlp, transcript API) | play/summarize | PARTIAL (transcript API version risk) |
| ChatGPT/Claude/Gemini web UIs | via browser automation | COMPLETE (selector-fragile) |
| WhatsApp/Telegram/Signal/Discord/… | keystroke automation | PARTIAL |
| Gmail / Google Calendar API, Home Assistant, Tuya, MQTT | deps listed in requirements | NOT IMPLEMENTED |
| Stripe / PayPal | payments | NOT IMPLEMENTED (sandbox only) |
| Social networks, CMS, ads | digital operator | NOT IMPLEMENTED |

## 14. Database and Storage

All local, single-user, under the project directory (mostly `memory/`, `logs/`, `config/`):
- SQLite (WAL, one shared connection + global lock per store): tasks, goal runs, approvals (`JARVIS_APPROVALS_DB`), schedules, notifications, conversations, CRM, finance, projects, commitments, todos, predictions, travel, habits, payments, market cache/paper.
- Fernet-encrypted JSON: long-term memory, `config/site_creds.enc` fallback.
- Plain JSON: `config/api_keys.json` (settings + Gemini key fallback; gitignored), `config/approval.json`, `config/providers.json` (optional), session resumption.
- JSONL: journal, provider usage log.
- Keychain (`keyring`): API keys, memory key, site credentials, payment credentials.
No server database, no migrations framework (stores auto-migrate columns), no backup system.

## 15. Security Architecture

| Control | Implementation |
|---|---|
| Approval levels | LVL1 auto (read-only); LVL2 asks on HUD unless category auto-allowed — **runs unprompted when no HUD bound**; LVL3 always HUD, refused headless (shutdown, delete, shell, python_exec, dev_agent, send_message, email send, payment confirm, finance delete/pay, crm delete) |
| Confirmation | Token issued by UI, 90 s expiry, durable single-use queue bound to sha256(args); "model"/"agent" approvers rejected |
| Trust mode | Consent-only (browser/camera/screen first-touch), needs HUD to enable, ignored in worker steps |
| Protected paths | `file_controller` cannot touch project code, stores, sqlite, credential dirs, or delete/move project ancestors |
| Secrets | Keychain first; encrypted fallbacks; dashboard `_get_gemini_key` reads `api_keys.json` directly |
| Killswitch | Flag file only |
| Undo | In-memory, depth 10 |
| Dashboard | Pairing code (10 min), in-memory bearer tokens (never expire), self-signed TLS w/ HTTP fallback, **binds 0.0.0.0**, auto-attempts firewall opening, AES-CBC without MAC, unauthenticated `/health` |

Known open risks: see §18.

## 16. Complete Project Folder Structure

```
jarvis-dev/
├── main.py                 3,217  runtime: JarvisLive (Gemini Live session, tool dispatch, reconnect, monitors)
├── ui.py                   8,428  PyQt6 HUD, setup overlay, settings, memory panel, approvals, avatar host
├── setup.py, requirements.txt, requirements-ci.txt, pytest.ini
├── readme.md, JARVIS_SETUP_GUIDE.md, CLAUDE.md (assistant operating rules), LICENSE
├── actions/   67 files   tools (61 with TOOL dict) + helpers (_mac_apps, _mac_chrome, background_monitor,
│                          proactive, screen_processor, system_monitor)
├── core/      ~70 files  engine: gemini, planner, worker, tasks, goals, goal_store, goal_runner, verification,
│   │                     microtask, resource_gate, scheduler, approval, approval_queue, confirm, killswitch,
│   │                     secrets, undo, vectors, journal, reflection, notify, perception, emotion, echo,
│   │                     wake_word, hotkey, audio_devices, avatar*, viseme, context_buffer, session_store,
│   │                     mcp_client, action_loader, plugin_loader, webhooks, crm, finance, payments, projects,
│   │                     commitments, travel, predictor, predictions, risk, scenarios, decide, grounded,
│   │                     gatekeeper, synonyms, ai_adapters, llm_seam, logging_setup, prompt.txt,
│   │                     stt/tts/llm_client/installer (dead)
│   └── providers/        router, base, types, config, guards, store, runtime, redact, 3 adapters
├── memory/               memory_manager (encrypted long-term), config_manager (settings), user_profile; runtime dbs
├── market/               crypto research: providers/binance_public, data, indicators, analysis, strategies,
│                         forecast, backtest, paper, risk, reports, pipeline, advisory
├── dashboard/            server.py (FastAPI), static/app.html (+ leftovers app.html.bak, jarvis-dashboard.html)
├── plugins/              _template.py only
├── config/               __init__, jarvis.ico, mcp_servers.example.json, providers.example.json
├── scripts/              bench_providers.py
├── tests/                unit/, e2e/, integration/, regression/, live/ (opt-in), fixtures/, ~70 top-level test files
├── docs/                 cycle reports: PROJECT_AUDIT, MASTER_ARCHITECTURE, IMPLEMENTATION_STATUS, SECURITY_REPORT,
│                         TEST_REPORT, PERFORMANCE_REPORT, KNOWN_LIMITATIONS, DEVELOPMENT_ROADMAP, CHANGELOG
├── .claude/project/      orchestration state: STATE, MASTER_PLAN, TASK_BOARD, DECISIONS, CYCLE reports, designs
├── .claude/plans/        lively-gliding-gray.md (orchestrator master plan)
├── .github/workflows/    test.yml (ubuntu, py3.11/3.12)
└── logs/                 (gitignored) jarvis.log, market.log — currently test-generated only
```

## 17. Important Files and Their Responsibilities

| File | Responsibility |
|---|---|
| `main.py` | `JarvisLive`: init stores, inline tool declarations (361-607), `_build_config` (1222), `_execute_tool_inner` dispatch (1396-1778), audio I/O (1780-2497), dashboard start (2866), reconnect loop (3035-3201), worker + goal runner wiring (2966-2994), `main()` (3203) |
| `ui.py` | HUD window, setup overlay (key/OS/LLM fields), voice/theme/device pickers, memory panel, approval buttons (`confirm.resolve` at ~7807), PTT shortcut (7548-7597), autostart |
| `core/gemini.py` | Model ladders, Live model list, `call()` with tiers and cooldowns, API key lookup (keychain→JSON) |
| `core/prompt.txt` | System prompt template |
| `core/action_loader.py` / `plugin_loader.py` / `mcp_client.py` | Tool discovery and external tool protocols |
| `core/planner.py` | Goal → JSON plan (≤24 steps), validation, commit, replan |
| `core/worker.py` | Async step executor, verification kinds, repair/replan, awaiting approvals, cancellation |
| `core/tasks.py` | Task/step SQLite store, priorities, `ready_steps` |
| `core/goals.py`, `goal_store.py`, `goal_runner.py`, `verification.py` | Goal acceptance engine |
| `core/approval.py`, `approval_queue.py`, `confirm.py` | Approval levels, durable queue, HUD tokens |
| `core/providers/*` | Multi-provider router library |
| `memory/memory_manager.py` | Encrypted long-term memory, prompt block, lexical recall |
| `memory/config_manager.py` | All settings in `config/api_keys.json` |
| `core/vectors.py` | Embedding store + cosine search |
| `core/secrets.py` | Keychain / encrypted secret access |
| `actions/browser_control.py` | Browser automation core (3,150 lines) |
| `dashboard/server.py` | Remote dashboard API/WS, pairing, TLS, uploads |
| `market/pipeline.py` | Crypto research pipeline used by `market_research` |

## 18. Current Bugs and Limitations (verified by code reading/grep)

**Security**
1. Dashboard binds `0.0.0.0` (`dashboard/server.py:1647,1674`), tries to open OS firewall automatically, falls back to plain HTTP if certs missing; tokens never expire; AES-CBC without MAC keyed from a 6-char code; `/health` unauthenticated. Remote text goes straight into the LLM session.
2. No central approval gate: gating is per-action. Ungated: `computer_control` (raw clicks/keys), `file_controller` delete (despite LVL3 classification), calendar writes, **all MCP tools**, plugins.
3. HUD click-spoofing: the model's own click tools could press the HUD approve button — unmitigated.
4. LVL2 actions run unprompted when no HUD is bound (headless/dashboard-only).
5. No prompt-injection defence for web/CRM/email text.
6. `installer.py` / runtime `pip install` (openwakeword) unpinned; action/plugin loaders execute any `.py` in their folders.
7. Local git history contains personal journal entries (review before any push).

**Functional bugs**
8. API key: Live session reads only `config/api_keys.json` (`main.py:315`) while `core/gemini.py` uses keychain first; keychain-only setup cannot start voice.
9. Push-to-talk on macOS/Linux: mic gated but shortcut not installed after restart.
10. `core/risk.py:118` calls nonexistent `list_schedules` → schedule-conflict rule always empty.
11. Scheduler never started; `_fire` creates tasks without steps.
12. Goal runner configure + reconcile thread repeated on every Live reconnect (`main.py:2978-2980`).
13. `weather_report` only opens a Google search in the browser — returns no data.
14. `youtube_video` uses `YouTubeTranscriptApi.list_transcripts` (old API, unpinned dep).
15. `send_message` depends on missing `plugins/_whatsapp_core.py`; falls back to blind keystrokes and reports success.
16. `dev_agent._open_vscode` Windows paths with `shell=True` list → silent no-op on POSIX.
17. Several modules default `os_system` to "windows" when config absent.
18. Possible 2× coordinate error in `computer_control.screen_click` on Retina displays.
19. A refused tool returns plain text → its step counts as `done` (only goal verification catches it).
20. Pending approvals are lost on restart (step expires/fails).
21. Minor: invalid-key branch sets local `_conn_backoff` (`main.py:3170`); `JarvisUI.glance` references missing `_avatar`; `face.png` passed but absent; `_asst_name` typo (overwritten); stale comment on resumption.

**Limitations**
- Cloud-only voice and brain (Gemini); free-tier quota (~5 calls/min) hit during live tests.
- Several Gemini model ids in the ladders (e.g. `gemini-3.5-flash`, `gemini-3.6-flash`) unverified; only `gemini-2.5-flash` confirmed live.
- Single process, single user, SQLite; worker concurrency fixed at 3; plan cap 24 steps.
- Email/calendar/contacts are macOS-only; global PTT Windows-only; game_updater Windows-only.
- Dead code: `core/stt.py`, `tts.py`, `llm_client.py`, `installer.py`; unused deps (google-api-python-client, google-auth-oauthlib, tinytuya, paho-mqtt, openpyxl).
- CI runs on Ubuntu with 5 packages; dashboard (fastapi), PyQt and audio not exercised in CI; Python 3.14 not in CI; CI on the dev branch not run.
- Disk ~95% full on dev machine (limits local models).

## 19. Development Progress

| Period | Milestone |
|---|---|
| 2026-09-29 | Initial commit "Mark LV JARVIS assistant" |
| 2026-11-02 → 11-09 | Rapid feature growth: CDP/AppleScript browser, P0–P6 agent roadmap (CRM, finance, commitments, meeting prep, travel, payments sandbox, emotion, grounding), notifications, latency work, jobs/real-estate/social modules, prediction ledger, form filling, credentials |
| 38fa749 | Head of `main`/original: deleted all 104 test files (reason unknown) |
| Cycle 1 (dev) | Tests restored (baseline 792 pass/1 fail), predictor fix, provider router library, fail-closed safety gates |
| Cycle 2 (dev) | Durable approvals, awaiting_user steps, goal acceptance engine, task priorities, micro-task executor, resource gate |
| Cycle 3 partial + cycle-2 hardening (dev) | Goal delegation wired into `main.py`; trust-mode fix; finance/CRM/payment gating; cancellation lifecycle; router wired into verification; live Gemini tests; 1405 tests passing |

## 20. Missing Capabilities (relative to the vision)

Multi-agent workforce / role registry; running scheduler & long-horizon autonomous workflows; mode selector; Business Manager; any real external business/social connector; Gmail/Google Workspace; reliable messaging with delivery verification; offline voice; true barge-in/AEC; persistent approvals; remote approvals from phone; Android client; smart-home control; backups; observability beyond logs; prompt-injection defences; cross-provider memory.

## 21. Future Development Roadmap (summary)

See `JARVIS_DEVELOPMENT_ROADMAP.md`. Order: (1) prove the real app runs and close critical security gaps → (2) make autonomy reliable (scheduler, refusals, approvals, second provider, resilience) → (3) fix/verify broken tools and add tests → (4) wire micro-task/resource gate, clean dead code, refactor monoliths → (5) only then Business Manager, Android, connectors.

## 22. Immediate Next Development Tasks

1. Owner-present launch of the real app; scripted smoke test (voice, text, tool call, HUD approve/deny, `goal delegate`); record observations.
2. Dashboard: bind `127.0.0.1` by default; remove automatic firewall changes and HTTP fallback; expire tokens; auth `/health`.
3. Central approval gate in dispatch (actions + MCP + plugins + worker).
4. Fix API-key path inconsistency and PTT restart bug.
5. Mitigate HUD click-spoofing.
6. Move goal-runner wiring out of the per-session block.

## 23. Overall Technical Assessment

**Strengths:** unusually broad tool surface; serious engineering on honesty and safety in the agent layer (fail-closed gates, durable approvals, outcome-anchored completion, independent judge design, cancellation semantics); strong test discipline on the dev branch (1405 tests, regression proofs); robust Live-session reconnect logic; polished HUD/avatar; good secret hygiene (keychain, no keys in git).

**Weaknesses:** the running application has not been validated end-to-end recently; monolithic `main.py`/`ui.py`; safety enforcement is opt-in per action; dashboard network exposure; many tools untested or macOS/Windows-specific; single-vendor (Gemini) dependency in practice; several engine pieces built but not wired; docs/README overstate some features (killswitch hotkey, WhatsApp, weather, LLM provider choice).

**Bottom line:** JARVIS is a feature-rich **Stage 3** voice assistant with a well-designed but not yet field-proven **Stage 4** autonomy engine. The fastest path forward is consolidation and live verification, not new features.

## Appendix A — Unknown / Unverified

- Whether the app currently launches and works on the owner's Mac (or Windows) machine.
- Whether `gemini-3.1-flash-live-preview` and several ladder model ids are available to the owner's key/tier.
- Anthropic/OpenAI model ids and all prices in the provider layer.
- Live behaviour of HUD approvals, Mail.app, pyautogui, AppleScript paths, wake word, avatar performance, RAM/latency.
- Why commit `38fa749` deleted all tests.
- Which platform is primary going forward (README says cross-platform; plans say Mac M1 8 GB; much code is Windows-tuned).
- Whether `main` should receive the dev branches (owner review pending).
