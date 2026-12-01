# JARVIS — Current Project State & Master Handoff

| | |
|---|---|
| **Generated** | 2026-11-30 (audit window ≈ 18:58–19:20 +0600) |
| **Repository** | `jarvis-dev` worktree, branch `agentick-mode` |
| **Revision** | `4d559f9089afbf79a744f428451be75b15495994` (113 commits) — working tree clean at audit time |
| **App version** | `0.5.0-dev`, `DATA_VERSION = 1` (`core/version.py`) |
| **Audit machine** | Apple M1, 8 GB RAM, macOS (Darwin 27.2), Python 3.14.0 |
| **Method** | Read-only inspection of source, tests and git; full offline test run; headless self-test; config validator. No application code was modified. |
| **Companion** | `JARVIS_CURRENT_PROJECT_STATE_SUMMARY.md` (short onboarding version) |

> **Read this first.** This document supersedes the older status documents listed in §16, which are stale. When this document and the code disagree, the code wins — re-verify before acting. Nothing here proves the product works on a real Mac. **No feature has been validated end to end on real hardware with real accounts.**

### Evidence key used throughout

| Label | Meaning |
|---|---|
| **IMPL** | Code exists and is wired (file:line cited) |
| **UNIT** | Covered by automated unit tests |
| **E2E-fake** | Exercised through real modules and real SQLite, with fake LLM / fake dispatcher |
| **SEC** | An independent per-phase boundary security review was done and its fixes are pinned by `tests/unit/test_phaseN_security_review.py` |
| **REAL** | Observed on the real Mac or against real external APIs — **almost nothing has this** |
| **DOC-ONLY** | Claimed in documentation, not confirmed in code |

---

## Table of contents

1. Project overview
2. Current development status (Phases 0–5)
3. Architecture
4. Feature inventory
5. Native tool inventory (79 tools)
6. File and directory structure
7. AI and agent workflows
8. Security and safety
9. Testing and validation
10. Performance and hardware
11. External integrations
12. Git and development history
13. Known bugs and technical debt
14. Remaining roadmap to production
15. How a new AI assistant should continue
16. Contradictions with existing documentation
17. What could not be verified

---

## 1. Project overview

### Purpose and vision
JARVIS is a single-user, voice-first desktop AI assistant for macOS. It is built around a real-time Gemini Live voice session with an animated holographic HUD. The aim is an "executive assistant" that can talk, see the screen, operate the browser and desktop, manage personal and business data, and run delegated multi-step goals with verified outcomes. A central approval gate puts a human in the loop for consequential actions.

### Main capabilities (as implemented in code)
- Real-time voice conversation through Gemini Live: 16 kHz in, 24 kHz out, session resumption, model ladder.
- HUD (PyQt6) with QPainter holographic avatar, visemes, confirm banner, setup/memory/device overlays, and a kill switch.
- 79 native tools: 68 auto-discovered `actions/*.py` plus 11 inline tools in `main.py`. They cover browser, desktop, files, mail, calendar, messaging, code execution, research, CRM/finance/projects, scheduling, goals and more.
- Agent engine: planner → worker → verifier, with acceptance criteria, repair/replan, approvals that survive restarts, goal trees, roles and modes.
- Scheduler for recurring and once-off goals, plus maintenance jobs (reflection, vector backfill, tree sweep, business deadlines).
- Memory: encrypted long-term JSON, vector store, journal, per-domain SQLite stores.
- Local FastAPI dashboard: loopback by default, opt-in TLS remote. There is also a Flutter Android companion app.
- Multi-vendor LLM router (Gemini / Anthropic / OpenAI). Only Gemini has ever been used live.
- Gmail and Google Calendar REST connectors (OAuth PKCE). Never connected to a real account.
- Release tooling: version, migrations, backup/restore, upgrade check, packaging, config validator, headless self-test.

### Target platform
- **macOS on Apple silicon (M1, 8 GB)** is the product target. This is an owner decision in `docs/JARVIS_MASTER_ROADMAP_P1_P5.md`.
- Windows-specific dependencies remain in `requirements.txt`, but Windows is not tested. `readme.md:6` still claims Windows/macOS/Linux support; that claim is stale.

### Languages, frameworks, dependencies

| Area | Technology |
|---|---|
| Main app | Python (supported 3.11–3.13 per `setup.py:23-24`; **3.14.0 is what actually runs here** and the suite is green on it) |
| UI | PyQt6 |
| Audio | sounddevice (PortAudio), numpy |
| LLM SDK | `google-genai` ≥2.8 (Gemini Live + one-shot). Anthropic SDK is lazy/optional. OpenAI uses plain `requests`. |
| Desktop automation | pyautogui, pyperclip, mss, opencv-python, pillow, AppleScript (`osascript`) |
| Browser | Playwright, plus Chrome remote debugging helpers (`actions/_mac_chrome.py`) |
| Dashboard | FastAPI + uvicorn, cryptography (self-signed TLS), qrcode |
| Secrets | keyring (macOS Keychain) |
| Files | pdfplumber, PyPDF2, python-docx, python-pptx, send2trash |
| Web | ddgs (search), yt-dlp, youtube-transcript-api, requests |
| Mobile | Flutter/Dart (Android only), `mobile/jarvis_companion` |
| Tests | pytest (markers: unit, integration, regression, network, e2e, live) |

Full list: `requirements.txt` (desktop runtime) and `requirements-ci.txt` (CI subset).

### AI models and providers (from code)

| Use | Model id(s) | Where |
|---|---|---|
| Live voice | `models/gemini-3.1-flash-live-preview`, fallback `models/gemini-2.5-flash-native-audio-preview-12-2025` | `core/gemini.py:162-165` |
| One-shot (FAST/SMART/SEARCH tiers) | Gemini via `core/gemini.py` | `core/gemini.py:82-84` |
| Router default, Gemini | `gemini-2.5-flash` (+ same-vendor fallback list incl. `gemini-2.5-flash-lite`, unverified) | `core/providers/gemini_adapter.py` |
| Router, Anthropic | `claude-sonnet-5-5` (never called live) | `core/providers/anthropic_adapter.py:21` |
| Router, OpenAI | `gpt-4o-mini` (never called live) | `core/providers/openai_adapter.py:24` |
| Embeddings | `gemini-embedding-001` | `core/vectors.py:39` |
| Offline TTS | macOS `say` | `core/offline_voice.py` |
| Offline STT | optional whisper — **not installed, not wired** | `core/offline_voice.py` |

### Storage
- `memory/long_term.json` holds long-term memory, Fernet-encrypted. The key lives in the Keychain, or in `config/.memory_key` (0600) as a fallback.
- One SQLite file per domain under `memory/`: tasks, approvals, schedules, goals, goal_tree, roles, notify, business, crm, finance, payments, projects, commitments, predictions, todos, habits, travel, vectors. All are gitignored.
- `memory/journal/YYYY-MM-DD.jsonl` is an append-only event log.
- `config/api_keys.json` holds the key plus preferences. It is gitignored. **Currently it holds a plaintext Gemini key at mode 0644** (see §8).
- `logs/approval_audit.jsonl` is the approval audit trail (names and hashes only).

### Entry points

| Entry | Purpose |
|---|---|
| `python3 main.py` | The app. `main()` at `main.py:3487`: logging → config permission hardening → input guard → `JarvisUI` → backend thread `asyncio.run(JarvisLive.run())`. Qt mainloop at `main.py:3538`. |
| `python3 setup.py` | One-time dependency installer + `playwright install` |
| `python3 scripts/selftest.py [--brief]` | Headless self-test: no mic, network or LLM |
| `python3 scripts/validate_config.py` | Config checks; never prints secrets |
| `scripts/backup.py`, `upgrade.py`, `package_release.py`, `bump_version.py` | Release engineering (P5-06) |
| `scripts/connect_google.py` | Owner-run Google OAuth connection |
| `scripts/migrate_keys_to_keychain.py`, `set_provider_key.py` | Keychain key management |
| `scripts/tool_inventory.py` | Generates `docs/JARVIS_TOOL_REGISTRY.md` |
| `scripts/bench_providers.py`, `bench_offline_voice.py` | Benchmarks |
| `mobile/jarvis_companion` | Flutter Android app (`flutter run`) |

---

## 2. Current development status (Phases 0–5)

**Headline:** all six phases are **committed in code** with unit tests and per-phase security reviews. **No phase is real-world verified.** All phase work landed on 2026-11-30, roughly between 15:22 and 18:46. The project strategy, recorded in project memory and the roadmap, is to build P0–P5 first and defer real-Mac validation to a final stage. The validation register `docs/JARVIS_VALIDATION_REGISTER.md` lists about 54 pending real-Mac or real-API checks (V0-01 … V5-10). Every row has ✗ in its real-world column.

### Phase 0 — PROVE & SECURE (C1–C6)
Commits: `f5431ae` C6, `54b809f` C2, `a8d4875` C5, `6565554` C3, `c7991d7` C4, `0a03b94` review fixes, `8d9d8ce` docs.

| Task | Implementation | Tests | Status |
|---|---|---|---|
| C1 real-Mac smoke | harness only | `docs/JARVIS_END_TO_END_TEST_MATRIX.md` | **Not complete.** Only offscreen runs with a fake key (R1–R4: 9 pass, 6 blocked, 5 not verified). The Phase 0 report itself says "Phase 0 is NOT complete". |
| C2 dashboard hardening | `dashboard/server.py` | `tests/unit/test_dashboard_security.py` | IMPL, UNIT, E2E (TestClient) |
| C3 central approval gate | `core/policy.py` | `test_central_policy.py`, `_main_dispatch_harness.py` | IMPL, UNIT, E2E-fake |
| C4 HUD click-spoofing | `core/input_guard.py`, `core/confirm.py:92` | `test_click_spoofing.py` | IMPL, UNIT. Never observed with a real posted event |
| C5 startup / push-to-talk | `core/startup_status.py`, `core/hotkey.py`, `main.py` | `test_startup_reliability.py`, `test_push_to_talk_lifecycle.py` | IMPL, UNIT |
| C6 goal-runner single flight | `core/goal_runner.py` | `test_goal_runner_lifecycle.py` | IMPL, UNIT |

- **Security:** `docs/JARVIS_SECURITY_AUDIT.md`. R1–R10 fixed. **R11 (Host allow-list) is still open.**
- **Real-Mac pending:** V0-01 … V0-14 (voice round trip, typed text, PTT, live tools, HUD confirm/cancel, memory, agent task, reconnect, shutdown, PortAudio, missing key, phone TLS, second-provider judge).

### Phase 1 — Reliable Autonomy (P1.1–P1.10)
Commits `1f8074d` … `f9785fb`.

| ID | Implementation | Tests | Status |
|---|---|---|---|
| P1.1 typed refusal | `core/refusal.py`, `core/worker.py`, `core/policy.py` | `test_refusal_propagation.py`, `e2e/test_goal_refusal.py` | IMPL, UNIT, E2E-fake, SEC |
| P1.2 scheduled goals | `core/scheduler.py`, `actions/schedule.py` | `test_scheduler_goals.py`, `e2e/test_scheduled_goal.py` | IMPL, UNIT, E2E-fake |
| P1.3 approvals survive restart | `core/approval_queue.py` | `test_approvals_after_restart.py` | IMPL, UNIT |
| P1.4 provider resilience | `core/providers/gemini_adapter.py` | `test_provider_resilience.py` | IMPL, UNIT. Fallback model ids unverified |
| P1.5 second provider | `core/providers/runtime.py`, `scripts/set_provider_key.py` | `e2e/test_goal_via_router.py` (fakes) | IMPL. **BLOCKED: needs a paid second key** |
| P1.6 kill switch | `core/killswitch.py`; HUD button and Ctrl+Shift+K (`ui.py:5955-5964`); `POST /api/killswitch` | `test_killswitch_policy.py`, `tests/test_killswitch.py` | IMPL, UNIT |
| P1.7 prompt-injection taint | `core/taint.py`, `core/policy.py` | `test_prompt_injection.py` | IMPL, UNIT, SEC |
| P1.8 ResourceGate / micro-path | gate wired at `main.py:3140-3148`; **`core/microtask.py` has no production callers** | `test_resources_and_notifications.py`, `test_microtask.py` | Gate IMPL; micro-path dead code |
| P1.9 durable notifications | `core/notify.py` | same | IMPL, UNIT |
| P1.10 unknown verifier fails closed | `core/worker.py` | `test_goals_criteria.py` | IMPL, UNIT |

- **Security:** 4 high, 6 medium and 5 low findings, all fixed (`d45b4ae`). Pinned by `test_phase1_security_review.py`.
- **Real-Mac pending:** V1-01 … V1-08.

### Phase 2 — Tool Quality (P2-01–P2-07)

| ID | Implementation | Status |
|---|---|---|
| P2-01 authoritative registry | `scripts/tool_inventory.py` → `docs/JARVIS_TOOL_REGISTRY.md` (byte-identical to fresh output, enforced by `tests/contract/test_tool_registry_doc.py`) | IMPL, UNIT |
| P2-02 contract suite | `tests/contract/test_tool_contracts.py`, parametrised over the live registry | IMPL |
| P2-03 tool fixes (YouTube, weather, Retina click, honest send_message) | `actions/*`, `test_broken_tools_fixed.py` | IMPL, UNIT. Network and hardware unverified |
| P2-04 bounded execution | `core/runtime/dispatch.py` (`_bounded`, 8-thread `TOOL_POOL`) | IMPL, UNIT |
| P2-05 script safety | `test_script_execution_safety.py` | IMPL, UNIT. **A gap remains: `file_processor.run`, see §13** |
| P2-06 dependency hygiene | `requirements.txt` | IMPL. **Runtime `pip install openwakeword` remains** (`core/wake_word.py:82-83`) |
| P2-07 docs / test matrix | `docs/JARVIS_PHASE_2_TEST_MATRIX.md` | IMPL. The matrix is now slightly stale (7 per-tool counts differ) |

- **Security:** 3 critical, 2 high and 4 medium findings, all fixed. Pinned by `test_phase2_security_review.py`.
- **Not done:** roadmap item P2.6, "wire or remove unused setup LLM-provider fields". `ui.py:1813-1820` still collects `llm_provider`/`llm_api_key`, and nothing reads them.
- **Real-Mac pending:** V2-01 … V2-08.

### Phase 3 — Platform & Security

| ID | Implementation | Status |
|---|---|---|
| P3-01 Keychain secrets | `core/secrets.py`, `scripts/migrate_keys_to_keychain.py` | IMPL, UNIT, SEC. **The owner's key has not been migrated yet** (still plaintext) |
| P3-02 no tokens in URLs | `dashboard/server.py` | IMPL, UNIT. Roadmap also asked for AES-CBC removal and a Host allow-list; **neither was done** |
| P3-03 split `main.py` | `core/runtime/{dispatch,lifecycle}.py` | Partial by design. `main.py` is still 3,540 lines and `ui.py` 8,559 |
| P3-04 headless self-test | `scripts/selftest.py` | IMPL. **Run during this audit: PASS, 11/11** |
| P3-05 macOS CI | `.github/workflows/macos.yml` | IMPL. **Never run** (no trigger on `agentick-mode`) |
| P3-06 resource guards | `tests/unit/test_resource_footprint.py` | Guard tests only |
| P3.6 dead-code isolation | `experimental/` | IMPL |
| P3.7 memory backfill | `core/vectors.py` | IMPL, UNIT. Vector text is **not encrypted** (only 0600) |
| P3.8 planner via router | `core/llm_seam.py` | IMPL, UNIT |
| P3.9 periodic reflection | `core/reflection.py` + scheduler maintenance | IMPL, UNIT |

- **Not delivered:** P3.4 observability. There is no per-turn latency or RSS metrics, and `main.py` still has about 71 `print(` calls.
- **Security:** 0 critical, 0 high, 3 medium and 7 low findings. Fixed except L7 (SHA-pin CI actions).
- **Incident:** during this phase a real Gemini key was printed into test output (`docs/JARVIS_PHASE_3_SECURITY_AUDIT.md:30-33`). The cause is fixed with a suite-wide config fixture. **Key rotation is still an open owner action.**
- **Real-Mac pending:** V3-01 … V3-08.

### Phase 4 — Business & Orchestration (P4-01–P4-06)
Commits `a539481`, `8569470`, `9a274ad`.

| ID | Implementation | Tests | Status |
|---|---|---|---|
| P4-01 role registry | `core/roles.py`, `actions/role.py` | `test_roles_modes.py` | IMPL, UNIT, SEC |
| P4-02 role enforcement | `core/policy.py`, `core/worker.py`, `core/tasks.py` | `e2e/test_role_scoped_goals.py` | IMPL, E2E-fake |
| P4-03 modes | `core/modes.py`, `actions/mode.py`, `core/mode_events.py` | `test_roles_modes.py` | IMPL, UNIT |
| P4-04 Business Manager | `core/business.py`, `actions/business.py` | `test_business_manager.py` | IMPL, UNIT |
| P4-05 goal trees | `core/goal_tree.py`, `actions/team.py` | `test_goal_tree.py` (FakeRunner) | IMPL, UNIT. Races checked "by script only" |
| P4-06 business reports | `core/business.report_markdown` | — | IMPL, UNIT |

- **Not done (needs owner decisions):** roadmap P4.1 (instance-based CRM/finance stores), a KPI engine, spend thresholds, multiple workspaces, and a business audit chain.
- **Security:** 0 critical, 2 high, 7 medium and 8 low findings. All fixed except L6, which was accepted.
- **Real-Mac pending:** V4-01 … V4-06.

### Phase 5 — External Reach & Release (P5-01–P5-06)
Commits `30ef075`, `9ab8c6f`, `888afad`, `6b99d7d`, `a656419`, `aae273f`, `d18a1e6`, `30111f9`.

| ID | Implementation | Status |
|---|---|---|
| P5-01 Gmail | `core/connectors/{base,google,oauth,sandbox}.py`, `actions/gmail.py`, `scripts/connect_google.py` | IMPL, UNIT on recorded fixtures, SEC. **Never authenticated against a real account** |
| P5-02 Google Calendar | `actions/google_calendar.py` | Same as Gmail |
| P5-03 phone approval | `docs/JARVIS_PHASE_5_MOBILE_APPROVAL_DESIGN.md`; `test_mobile_approval_blocked.py` asserts that the phone **cannot** approve | **DESIGN ONLY — deliberately blocked** |
| P5-04 Android companion | `mobile/jarvis_companion/lib/**` (Flutter, about 2.3k Dart lines incl. tests) | IMPL. Widget/unit tests on a mocked server. **Never run on a device.** A local debug APK exists (gitignored). |
| P5-05 offline voice | `core/offline_voice.py` | **Partial.** Outage detection and the spoken notice are wired (`main.py:3061, 3455`). `transcribe`/`match_intent`/`handle_local` are **not wired to the mic**. Whisper is not installed. |
| P5-06 release engineering | `core/version.py`, `core/migrations.py`, `scripts/{validate_config,backup,upgrade,package_release,bump_version}.py` | IMPL, UNIT, SEC |

- **Security:** 0 critical, 1 high, 4 medium and 8 low findings, all fixed.
- **Open owner decision:** whether `/api/command` from the phone may drive LVL2 actions as "attended".
- **Deferred:** social media connectors, `.app` bundle, push notifications.
- **Real-Mac pending:** V5-01 … V5-10.
- `docs/JARVIS_PHASE_5_RELEASE_CHECKLIST.md`: **every box, A through G, is unticked.**

---

## 3. Architecture

### 3.1 Process and thread model
The app is one Python process.

**Qt main thread:** runs the HUD (`ui.root.mainloop()`, `main.py:3538`).

**Daemon thread `jarvis-backend`:** runs `asyncio.run(JarvisLive.run())` (`main.py:3502-3533`). Each Gemini Live session runs an `asyncio.TaskGroup` (`main.py:3053-3057`, tasks created at `3242-3253`) with these tasks:
- worker
- reconnect watcher
- send / listen / receive / play audio
- system monitor
- background monitor
- proactive mode
- sleep watch
- phone-audio relay

**Long-lived services outside the TaskGroup:**

| Service | Runs on | Where |
|---|---|---|
| Scheduler | its own daemon thread | `core/scheduler.py:389-397` |
| Goal-runner reconcile | thread | `core/goal_runner.py:490` |
| Notify drain | thread | `main.py:3168` |
| MCP boot | thread | `main.py:806` |
| Reflection | thread | `main.py:814` |
| Dashboard | uvicorn task | `main.py:3022` |

Shutdown is `core/runtime/lifecycle.shutdown_subsystems` (lifecycle.py:47-71), connected to Qt `aboutToQuit`.

### 3.2 Component diagram

```mermaid
flowchart LR
  subgraph Qt[Qt main thread]
    UI[ui.py JarvisUI / MainWindow<br/>HUD · ConfirmBanner · HoloAvatar · STOP ALL]
  end
  subgraph BE[jarvis-backend asyncio loop]
    JL[main.py JarvisLive<br/>+ core/runtime DispatchMixin]
    W[core/worker TaskWorker]
    GR[core/goal_runner]
    DS[dashboard/server.py FastAPI :8000]
  end
  SCH[core/scheduler thread] -->|scheduled_fire| GR
  JL <-->|Live WS: audio + tool calls| GEM[(Gemini Live)]
  JL --> POL[core/policy.authorize]
  W -->|_agent_dispatch| POL
  POL --> CF[core/confirm + approval_queue]
  CF <--> UI
  POL --> REG[actions/* · inline tools · MCP · plugins]
  GR --> PL[core/planner] --> SEAM[core/llm_seam] --> PRV[core/providers router<br/>Gemini · Anthropic · OpenAI]
  GR --> VER[core/verification]
  W --> TS[(tasks.sqlite)]
  JL --> MEM[memory_manager · vectors · journal]
  DS -->|/api/command → Live turn| JL
  PHONE[Flutter Android app] -->|HTTPS bearer token| DS
  KS[core/killswitch flag file] -.polled.-> POL & W & SCH & CF
```

### 3.3 Subsystems

**Main application (`main.py`)**
- `JarvisLive(DispatchMixin)` is at `main.py:657`. Its constructor:
  - binds UI callbacks
  - discovers actions (`main.py:765`) and plugins (`main.py:773`)
  - opens stores (`main.py:794-797`)
  - boots MCP and reflection
- Inline tool declarations: `TOOL_DECLARATIONS` at `main.py:363`.
- The connect/retry loop is `run()` at `main.py:2974`. It handles:
  - the model ladder
  - session resumption with a 12 h handle (`core/session_store.py`)
  - quota step-down
  - fallback when a feature is rejected
  - re-prompting for the key on an invalid-key error
  - exponential backoff

**Voice interaction**

| Piece | Where |
|---|---|
| Mic capture | `_listen_audio` (`main.py:1952`), sounddevice input |
| Send | `_send_realtime` (`main.py:1906`) |
| Receive (transcripts, tool calls, emotion) | `_receive_audio` (`main.py:2279`) |
| Playback | `_play_audio` (`main.py:2490`) |
| Wake word | `core/wake_word.py` (openwakeword "hey_jarvis", opt-in, **installed by pip at runtime**) |
| Push-to-talk | `core/hotkey.py` (default ctrl+space) |
| Echo guard | `core/echo.py` |
| Devices | `core/audio_devices.py` |

**Gemini Live integration**
- The `google.genai` SDK is used directly in `main.py`. A fresh `genai.Client` is built per reconnect: v1alpha when "enhanced", v1beta otherwise (`main.py:3048-3051`).
- Typed HUD text (`main.py:1161`) and dashboard commands (`main.py:2929`) are injected into the same session with `send_client_content`.

**HUD and avatar**
- `ui.py` classes:
  - `HudCanvas` (463)
  - `SetupOverlay` (1808)
  - `ConfirmBanner` (2483)
  - `AudioDeviceOverlay` (2600)
  - `MemoryOverlay` (2729)
  - `RemoteKeyOverlay` QR (3267)
  - `MainWindow` (3624)
  - `JarvisUI` facade (8276)
- `core/avatar.py` `HoloAvatar` is a QPainter head built on the MediaPipe canonical mesh `core/face_model.obj`.
- Visemes come from `main.py:194` (PCM formants) and `core/viseme.py` (text-driven).
- `core/emotion.py` is a lexicon-based emotion detector.

**Agent engine (planner / worker / verifier)** — see §7.3.
- `core/planner.py`
- `core/worker.py` (`TaskWorker`, line 74)
- `core/verification.py`
- `core/goals.py`
- `core/goal_runner.py`
- `core/goal_store.py`
- `core/tasks.py`
- `core/llm_seam.py`
- `core/refusal.py`
- `core/tool_result.py`

**Goal engine**
- `GoalRunner.delegate` (`goal_runner.py:179`) runs criteria → feasibility → plan → commit → worker → `verify_goal` → announce.
- `reconcile()` (`goal_runner.py:453`) recovers runs whose task ended while the app was down.
- Goal trees are in `core/goal_tree.py`: one level deep, a DAG, `MAX_NODES` limit, and at most 2 concurrent nodes.

**Scheduler** (`core/scheduler.py:123`)
- Store: SQLite in WAL mode.
- Runs on a daemon thread. **Its docstring wrongly says it is an asyncio task.**
- Cron is hand-rolled and numeric only.
- Guards: each slot is claimed exactly once, an hourly budget (12 fires per hour, 50 schedules), and the kill switch.
- A fired schedule becomes a **delegated goal** (`goal_runner.scheduled_fire`, `goal_runner.py:677-711`).
- Maintenance jobs registered at `main.py:3218-3232`:
  - reflection, hourly
  - vector backfill, every 6 h
  - goal-tree sweep, every 5 min
  - business deadline monitor, hourly

**Memory system** — see §7.7 and the storage list in §1.

**Tool registry**
- `core/action_loader.discover_actions` loads every `actions/*.py` that has a module-level `TOOL` dict. Files starting with `_` are skipped, and native tool names are reserved (`main.py:760-768`).
- Plugins come from `core/plugin_loader.py`. **There are none**: `plugins/` holds only `_template.py`.
- MCP comes from `core/mcp_client.py` (stdio JSON-RPC). **There are none**: only `config/mcp_servers.example.json` exists, and every server in it is disabled.

**Approval system** — see §7.6 and §8.
- Enforcement point: `core/policy.authorize()` (`core/policy.py:322`).
- Called from the live path (`main.py:1497`) and the worker path (`main.py:983`).

**Kill switch** (`core/killswitch.py`)
- A latched flag persisted to `~/.jarvis_killswitch` (or `$JARVIS_KILLSWITCH_FILE`). Creating that file externally also arms it.
- Only `reset()` clears it, and resetting requires confirmation in the HUD.
- See §7.10 for what it does and does not stop.

**Dashboard** (`dashboard/server.py`, 2,036 lines) — see §8.7.
- FastAPI on port 8000.
- Bound to 127.0.0.1 by default. It binds 0.0.0.0 only with an explicit opt-in **and** working TLS (`bind_plan`, `server.py:58-81`).

**Mobile integration** (`mobile/jarvis_companion`)
- A real Flutter app for Android only.
- Endpoints it calls: `/login`, `/api/logout`, `/api/revoke-devices`, `/health`, `/api/data/status|tasks|history`, `/api/command`, `/api/killswitch`.
- It **cannot approve**: `approval_notice.dart` is informational, matching `HUMAN_APPROVERS={"hud"}` (`core/confirm.py:92`).

**Business modules**
- Pattern: `core/X.py` holds the SQLite store and logic, and `actions/X.py` is the tool wrapper.
- Domains: business, crm, finance, projects, commitments, travel, payments (sandbox only; `sk_live_` keys are refused), roles, modes (personal / business / research / development), team.
- `market/` is an isolated crypto research package. It uses Binance public data only and speaks its advice in Bengali. `market/paper` and `market/backtest` are used by tests only.

**External integrations** — see §11.

---

## 4. Feature inventory

| Feature | Purpose | Main files | Status | Tests | Known limitations |
|---|---|---|---|---|---|
| Gemini Live voice | Real-time conversation | `main.py`, `core/gemini.py` | IMPL; REAL only before Phase 0 | mocks (`test_gemini.py`, `test_live_reconnect.py`, `test_live_keepalive.py`) | Preview model ids may change; V0-01 pending |
| Typed text input | HUD text into the session | `main.py:1161`, `ui.py` | IMPL | unit | V0-02 pending |
| Push-to-talk | Chord-gated mic | `core/hotkey.py` | IMPL, UNIT | `test_push_to_talk_lifecycle.py` | macOS input permissions unverified |
| Wake word | "hey jarvis" | `core/wake_word.py` | IMPL, opt-in | limited | Runtime `pip install` (security debt) |
| Echo guard | Prevent self-hearing | `core/echo.py` | IMPL | unit | — |
| HUD / avatar / visemes | UI | `ui.py`, `core/avatar*.py`, `core/viseme.py` | IMPL | offscreen import only | Not visually verified in this audit |
| Central approval gate | Human-in-loop | `core/policy.py`, `core/confirm.py`, `core/approval_queue.py`, `core/approval.py` | IMPL, UNIT, E2E-fake, SEC | `test_central_policy.py`, `test_approval*.py`, `test_click_spoofing.py` | HUD-only approver; single banner slot |
| Click-spoof guard | Block synthetic approvals | `core/input_guard.py` | IMPL, UNIT | `test_click_spoofing.py` | Not proven against real CGEvent posts; in-process code can bypass it |
| Prompt-injection taint | Escalate after untrusted input | `core/taint.py` | IMPL, UNIT, SEC | `test_prompt_injection.py` | Contains injection; does not detect it; causes many prompts |
| Kill switch | Emergency stop | `core/killswitch.py`, `ui.py:7962`, `dashboard/server.py:1089` | IMPL, UNIT | `test_killswitch*.py` | Polling only; does not kill running threads or stop speech |
| Agent (`agent` tool) | Simple plan / execute | `main.py:1711-1800`, `core/planner.py`, `core/tasks.py`, `core/worker.py` | IMPL, UNIT, E2E-fake | `test_agent_loop.py` | — |
| Goal engine | Verified delegated goals | `core/goals.py`, `goal_runner.py`, `goal_store.py`, `verification.py` | IMPL, UNIT, E2E-fake | `tests/e2e/*` | Independent judge never run live |
| Goal trees / team | Multi-goal DAG | `core/goal_tree.py`, `actions/team.py` | IMPL, UNIT | `test_goal_tree.py` | Races only script-checked |
| Roles & modes | Scoped tool sets | `core/roles.py`, `core/modes.py` | IMPL, UNIT, E2E-fake | `test_roles_modes.py`, `e2e/test_role_scoped_goals.py` | Stale tool names in mode lists (§13) |
| Scheduler | Recurring goals | `core/scheduler.py`, `actions/schedule.py` | IMPL, UNIT, E2E-fake | `test_scheduler*.py`, `e2e/test_scheduled_goal.py` | Numeric cron only |
| Reflection | Daily lessons into memory | `core/reflection.py` | IMPL, UNIT | — | Lessons tagged "[unverified auto-lesson]" |
| Long-term memory | Facts about the user | `memory/memory_manager.py` | IMPL, UNIT | `test_memory_dedup.py` | Plaintext `.bak` kept on first encryption |
| Vector memory | Semantic recall | `core/vectors.py` | IMPL, UNIT | `test_vectors.py`, `test_memory_backfill.py` | Text unencrypted; brute-force cosine |
| Journal | Event log | `core/journal.py` | IMPL | indirect | — |
| Notifications | Durable notices | `core/notify.py` | IMPL, UNIT | `test_resources_and_notifications.py` | — |
| ResourceGate | Back-pressure on 8 GB | `core/resource_gate.py` | IMPL, UNIT | `test_resource_gate*.py` | Thresholds never measured on a real Mac |
| Micro-task path | Fast simple tasks | `core/microtask.py` | **Dead code** (tests only) | `test_microtask.py` | Not wired |
| Provider router | Multi-vendor LLM | `core/providers/*`, `core/llm_seam.py` | IMPL, UNIT | `test_providers_*.py`, `test_llm_seam.py` | Only Gemini authenticated |
| Dashboard | Local / remote web control | `dashboard/server.py`, `dashboard/static/*` | IMPL, UNIT, SEC | `test_dashboard_*.py` | AES-CBC legacy; no Host allow-list; phone TLS unverified |
| Android companion | Remote monitor / stop | `mobile/jarvis_companion` | IMPL, tests on mocks | Dart tests | Never on a device |
| Gmail / Google Calendar | Cloud mail and calendar | `core/connectors/*`, `actions/gmail.py`, `actions/google_calendar.py` | IMPL, UNIT (fixtures) | `test_connectors.py` | Never authenticated |
| Mail.app / Calendar.app | Local mail and calendar via AppleScript | `actions/email_manager.py`, `actions/calendar_manager.py` | IMPL, UNIT (mocks) | `test_personal_apps.py` | Overlaps with Gmail / Google tools |
| Offline voice | Outage fallback | `core/offline_voice.py` | **Partial** | `test_offline_voice.py` | STT and intents not wired |
| Business Manager | Reports, objectives | `core/business.py` | IMPL, UNIT | `test_business_manager.py` | No KPI engine or thresholds |
| CRM / finance / projects / commitments / travel / todo / habit | Personal and business stores | `core/*.py`, `actions/*.py` | IMPL, UNIT | per-domain tests | Local only |
| Payments | Sandbox intents | `core/payments.py`, `actions/payment.py` | IMPL, UNIT | `test_payments.py` | **No real money path by design** |
| Market research | Crypto analysis | `market/`, `actions/market_research.py` | IMPL, UNIT | `tests/integration/test_pipeline*.py`, unit | News module "not implemented in v1"; Bengali output |
| Webhooks | Inbound HMAC hooks | `core/webhooks.py`, `/webhook/{name}` | IMPL, **no production registrations** | `test_webhooks.py` | Dead in production |
| MCP client | External tools | `core/mcp_client.py` | IMPL, 0 servers configured | `test_mcp_client.py` | Untested with a real server |
| Plugins | Local extensions | `core/plugin_loader.py` | IMPL, 0 plugins | — | — |
| Keychain secrets | Key storage | `core/secrets.py` | IMPL, UNIT | `test_keychain_secrets.py` | **Owner key not migrated yet** |
| Release tooling | Version / backup / upgrade / package | `core/version.py`, `core/migrations.py`, `scripts/*` | IMPL, UNIT | `test_release_engineering.py` | Backup / restore drill on real data pending |
| Self-test | Headless health check | `scripts/selftest.py` | IMPL; PASS in this audit | `test_selftest.py` | — |

---

## 5. Native tool inventory

**Actual registered count: 79 tools = 68 actions + 11 inline/native.** The historical "72" is wrong.

Evidence:
- `grep '^TOOL ='` finds 68 files in `actions/`.
- `scripts/selftest.py` reports "68 actions loaded, 0 rejected".
- `main.py:363-650` declares 11 inline tools.
- `docs/JARVIS_TOOL_REGISTRY.md` says 79 and matches a fresh generator run byte for byte.

The six tools added after Phase 2 are `role`, `mode`, `team`, `business`, `gmail` and `google_calendar`.

Not tools:
- Helper modules without a `TOOL` dict, imported directly by `main.py:68-74`: `actions/background_monitor.py`, `proactive.py`, `screen_processor.py`, `system_monitor.py`.
- Skipped because of the leading underscore: `actions/_mac_apps.py`, `_mac_chrome.py`.

**Runtime counts:** 0 plugin tools and 0 MCP tools.

### How to read the table
- **Risk → central decision** is what `core/policy.evaluate` returns for an attended call, per verb. It was computed from `core/approval.classify` and `core/policy.evaluate` (pure functions) by an audit script.
  - L1 = read-only, L2 = recoverable, L3 = irreversible or financial.
  - `allow` runs without a prompt. `ask` raises the HUD banner. `delegate` means the module raises its own HUD confirm (`SELF_GATED`).
  - Any L2 call made **while the context is tainted** escalates to `ask`.
- **Module gate** means the module itself also calls `approval.gate/require` or `confirm.request`.
- **Output:** every action returns `str`, which may be a typed `RefusalStr`/`FailureStr` (`core/tool_result.py`). Untrusted-source output is wrapped `[UNTRUSTED CONTENT from …]` (`main.py:1897`). Native tools return `FunctionResponse{"result": str}`.
- **Tests:** the per-tool references are a heuristic word match over `tests/`. Common words such as mode, goal and project produce false positives.
  - Every action gets the C1 schema contract tests.
  - C2/C3 run only for `enum` verbs, C4 only where an `action` param exists, and C5 only for untrusted sources.
  - Native tools get C1 only.
- **Validation:** **no tool is real-Mac verified.** "Real-Mac pending" means the register lists an open check; "final-stage" means it is unscheduled but is still needed.

| # | Tool | Kind / source | Description | Input (required in **bold**) | Output | Risk level → central decision (per verb) | Module gate | Side effects | Security risk | Tests (non-contract refs, heuristic) | Validation status |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `ai_site` | actions/ai_site.py | Drive ChatGPT/Claude/Gemini web UIs in the user's logged-in browser | **action**, path, prompt, site, steps | str | L2/allow: ask,follow_up,list_sites,new_chat,open,orchestrate,read_last,upload; (no action)→L2/allow | approval.gate | Browser automation on authenticated sessions; upload sends local files to 3rd-party AI sites (upload uses approval.gate) | high: acts in logged-in sessions, can exfiltrate files via upload; output untrusted | 2: test_ai_site.py, test_browser_control_v2.py | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending, NET pending) |
| 2 | `birthdays` | actions/birthdays.py | Upcoming/today birthdays from CRM | action, days | str | L2/allow: today,upcoming; (no action)→L2/allow | none | Read-only local CRM | low | 1: test_birthdays.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 3 | `browser_control` | actions/browser_control.py | Human-like browser control (navigate, click, type, fill_form, read, tabs, trust, start_debug) | **action**, amount, browser, clear_first, description, direction, engine, fields, host, incognito +14 more | str | L1/allow: back,find,forward,get_prefs,get_state,get_text,get_url,go_to,list_browsers,list_tabs,new_tab,next_tab,prev_tab,reload,screenshot,scroll,search,switch_tab; L2/allow: attach,attach_help,clear_prefs,click,close,close_all,close_tab,coord_click,dismiss_dialogs,enable_js,fill_form,find_close,focus_address,hover,inspect_form,keystroke,list_trusted_sites,press,probe_selector,reopen_tab,set_pref,shortcut,smart_click,smart_type,switch,task_state,trust_me,trust_site,type,untrust_site,verify_page; L3/delegate: start_debug; (no action)→L2/allow | _gate_permission, _gate_sensitive, confirm.request | Navigates/clicks/types/submits in real browser; set_pref/trust_site persist config; start_debug quits+relaunches browser | high: arbitrary web actions in authenticated sessions; trust_me bypasses some per-action prompts (_trust_me, browser_control.py:61) | 21: e2e/test_goal_real_actions.py, test_ai_site.py, test_approval.py, test_browser_anchor.py … | contract C1-C5; unit-tested; mocked integration/e2e; real-Mac: NOT verified (HW pending, register V1-04) |
| 4 | `browser_flow` | actions/browser_flow.py | Run JSON sequence of browser_control steps with CAPTCHA pause/resume | **action**, browser, not_url, note, page_contains, resume_from, steps, url_contains, verify | str | L2/allow: detect_captcha,resume,run_sequence,verify,wait_for_human; (no action)→L2/allow | none | Same as browser_control, multi-step | high: batch web actions; no own gate (relies on browser_control internals + taint) | 1: test_browser_flow.py | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending) |
| 5 | `business` | actions/business.py | Business Manager: status/report/overdue/objectives over local stores | **action**, due, id, metric, note, status, target, title, unit, value | str | L1/allow: objectives,overdue,report,status; L2/allow: add_objective,record_progress,set_objective_status; (no action)→L2/allow | none | Writes objectives/progress to local DB | low | 4: test_ai_site.py, unit/test_business_manager.py, unit/test_phase4_security_review.py, unit/test_roles_modes.py | contract C1-C5; unit-tested; real-Mac: NOT verified (register V4-04) |
| 6 | `calendar_manager` | actions/calendar_manager.py | macOS Calendar.app list/add events | **action**, calendar, days, duration_min, end, location, notes, start, title | str | L2/allow: add,list; (no action)→L2/allow | none | add creates real Calendar.app event via AppleScript (LVL2, no module prompt) | med: real calendar writes without HUD prompt unless tainted | 2: test_personal_apps.py, unit/test_phase1_security_review.py | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending) |
| 7 | `code_helper` | actions/code_helper.py | Write/edit/explain/run/build code files | **action**, args, code, description, file_path, language, output_path, timeout | str | L1/allow: explain; L2/allow: auto,edit,write; L3/delegate: build,run; (no action)→L2/allow | approval.require | Writes files; run/build/screen_debug execute code (approval.require LVL3) | high: code execution (gated) | 6: unit/test_central_policy.py, unit/test_cycle2_review_fixes.py, unit/test_line_endings.py, unit/test_phase0_review_fixes.py … | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 8 | `commitments` | actions/commitments.py | Track user promises: add/extract/list/due/resolve/snooze | **action**, contact_id, due, hours, id, source, status, text | str | L2/allow: add,cancel,due,extract,list,miss,resolve,snooze,sweep_missed; (no action)→L2/allow | none | Local sqlite writes | low | 4: test_commitments.py, test_meeting_prep.py, test_morning_briefing.py, unit/test_business_manager.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 9 | `computer_control` | actions/computer_control.py | pyautogui-level input: type, click, hotkey, scroll, screen_find/click | **action**, amount, clear_first, description, direction, field, key, keys, path, seconds +5 more | str | L2/allow: clear_field,click,copy,double_click,focus_window,hotkey,move,paste,press,random_data,right_click,screen_click,screen_find,screenshot,scroll,smart_type,type,user_data,wait; (no action)→L2/allow | none | Synthetic keyboard/mouse input on the real desktop; clipboard | high: unrestricted GUI input, all verbs LVL2/ALLOW, no module gate | 5: unit/test_broken_tools_fixed.py, unit/test_line_endings.py, unit/test_phase0_review_fixes.py, unit/test_phase3_security_review.py … | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending, register V2-03) |
| 10 | `computer_settings` | actions/computer_settings.py | OS settings & shortcuts: volume, brightness, windows, wifi, restart, shutdown... | action, description, value | str | L2/allow: brightness_down,brightness_up,close_app,close_tab,close_window,copy,cut,dark_mode,enter,escape,file_explorer,find_on_page,focus_search,full_screen,go_back,go_forward,lock_screen,maximize,minimize,mute,new_tab,next_tab,open_run,open_settings,page_down,page_up,paste,pause_video,press_key,prev_tab,redo,refresh_page,save,screenshot,scroll_bottom,scroll_down,scroll_top,scroll_up,select_all,show_desktop,sleep_display,snap_left,snap_right,switch_window,task_manager,toggle_wifi,type_text,undo,volume_down,volume_set,volume_up,zoom_in,zoom_out,zoom_reset; L3/delegate: restart,shutdown; (no action)→L2/allow | confirm.request | Changes OS state; restart/shutdown/toggle_wifi parked behind confirm.request (computer_settings.py:823-834) | med-high: power/network actions gated; others ungated | 5: unit/test_central_policy.py, unit/test_line_endings.py, unit/test_phase0_review_fixes.py, unit/test_phase3_security_review.py … | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending) |
| 11 | `contacts_manager` | actions/contacts_manager.py | Search macOS Contacts by name | **action**, limit, query | str | L2/allow: search; (no action)→L2/allow | none | Read-only (Contacts via AppleScript) | med: PII read; flagged OUTBOUND_OR_WRITE in taint | 1: test_personal_apps.py | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending) |
| 12 | `context_recall` | actions/context_recall.py | Query short-lived multimodal context buffer | **action**, kind, kinds, limit, query, since_seconds, summary | str | L1/allow: clear,recent,record,search,size; (no action)→L1/allow | none | In-memory buffer record/clear | low (output untrusted) | 1: test_context_buffer.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 13 | `credential` | actions/credential.py | Keyring-backed site credentials; login flow types stored password | **action**, host, password, password_field_hint, submit_label, url, user_field_hint, user_field_hint2, username | str | L2/allow: export_safe,forget,list_hosts,save; L3/delegate: login; (no action)→L2/allow | approval.gate | Stores/forgets secrets in OS keyring; login types password into a site (LVL3, approval.gate) | high: credential handling | 3: unit/test_central_policy.py, unit/test_credential_and_vision.py, unit/test_phase2_security_review.py | contract C1-C5; unit-tested; real-Mac: NOT verified (register V2-08) |
| 14 | `crm` | actions/crm.py | Private CRM: contacts, tiers, interaction log, follow-ups | **action**, birthday, due, email, id, kind, name, notes, org, phone +8 more | str | L1/allow: due_follow_ups,list_contacts,list_follow_ups,recent,search,stats; L2/allow: add_contact,add_follow_up,log,resolve,set_tier,update_contact; L3/delegate: delete_contact; (no action)→L2/allow | approval.require | Local DB writes; delete_contact LVL3 approval.require | low-med | 14: e2e/test_goal_real_actions.py, test_birthdays.py, test_crm.py, test_gatekeeper.py … | contract C1-C5; unit-tested; mocked integration/e2e; real-Mac: NOT verified (final-stage) |
| 15 | `customer_support` | actions/customer_support.py | KB search, ticket drafting, thread summary, open_ticket | **action**, draft, limit, portal_url, problem, product, query, repro_steps, severity, thread | str | L2/allow: draft_ticket,open_ticket,search_kb,summarize_thread; (no action)→L2/allow | approval.gate | open_ticket opens portal (approval.gate LVL2 ask) | med (untrusted output, outbound) | 1: test_new_actions.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 16 | `decide` | actions/decide.py | Rank options and recommend one (LLM) | **question**, context, criteria, options | str | L2/allow | none | LLM call only | low | 7: e2e/test_goal_cancellation.py, test_decide.py, unit/test_approval_queue.py, unit/test_approvals_after_restart.py … | contract C1-C5; unit-tested; mocked integration/e2e; real-Mac: NOT verified (final-stage) |
| 17 | `desktop_control` | actions/desktop.py | Wallpaper, organize/clean desktop, list/stats, 'task' = LLM-generated automation code | **action**, mode, path, task, url | str | L2/allow: clean,list,organize,stats,task,wallpaper,wallpaper_url; (no action)→L2/allow | confirm.request | Moves files on Desktop; task executes generated Python in sandbox behind confirm.request (desktop.py:184) | high: generated-code execution (HUD-gated in module, LVL2 centrally) | 2: unit/test_line_endings.py, unit/test_script_execution_safety.py | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending, register V2-06) |
| 18 | `dev_agent` | actions/dev_agent.py | Build+install+run a whole multi-file project | **description**, language, project_name, timeout | str | L3/delegate | approval.require | Writes project, pip installs, runs code, opens VSCode | high: arbitrary code + package install (LVL3 self-gated, dev_agent.py:633) | 7: unit/test_central_policy.py, unit/test_cycle2_review_fixes.py, unit/test_dependency_hygiene.py, unit/test_line_endings.py … | contract C1-C5; unit-tested; real-Mac: NOT verified (register V2-07) |
| 19 | `download` | actions/downloader.py | Fetch http(s) URL to uploads dir with size cap, no overwrite | **url**, dst_dir, filename, max_mb | str | L2/allow | none | Network fetch + disk write | med: arbitrary download (LVL2) | 9: test_downloader.py, unit/test_action_loader_compat.py, unit/test_central_policy.py, unit/test_dashboard_security.py … | contract C1-C5; unit-tested; real-Mac: NOT verified (NET pending) |
| 20 | `education` | actions/education.py | Course/paper/scholarship search, study plans, enroll | **action**, goal, hours_per_week, limit, material, topic, url, weeks | str | L2/allow: search_course,search_paper,search_scholarship,study_plan,summarize; L3/delegate: enroll; (no action)→L2/allow | approval.gate | Web reads; enroll LVL3 approval.gate | low-med | 2: test_new_actions.py, unit/test_central_policy.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 21 | `email_manager` | actions/email_manager.py | macOS Mail.app list/read/compose/send | **action**, body, cc, id, limit, mailbox, subject, to, unread_only | str | L2/allow: compose,list,read; L3/delegate: send; (no action)→L2/allow | confirm.request | send = real outbound mail behind confirm.request (email_manager.py:99); compose opens draft | high: outbound email (gated), PII read | 7: test_personal_apps.py, unit/test_central_policy.py, unit/test_phase1_security_review.py, unit/test_prompt_injection.py … | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending) |
| 22 | `emotion_adapt` | actions/emotion_adapt.py | Detect emotional cue / remember tone preference | **action**, label, text | str | L2/allow: clear_preference,detect,recall_preference,remember_preference; (no action)→L2/allow | none | Local preference writes | low | 1: test_emotion.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 23 | `file_controller` | actions/file_controller.py | Files/folders: list/create/delete/move/copy/rename/read/write/find/disk | **action**, content, count, destination, extension, name, new_name, path | str | L2/allow: copy,create_file,create_folder,disk_usage,find,info,largest,list,move,organize_desktop,read,rename,write; L3/ask: delete; (no action)→L2/allow | none | Real filesystem writes; delete->send2trash (LVL3 central ASK); protected-path list (file_controller.py:106-118) | high: arbitrary file writes; delete gated | 12: unit/test_central_policy.py, unit/test_cycle2_review_fixes.py, unit/test_file_controller_protected.py, unit/test_goals_feasibility.py … | contract C1-C5; unit-tested; real-Mac: NOT verified (register V0-05) |
| 24 | `file_dedupe` | actions/file_dedupe.py | Find duplicate files under a root (read-only report) | **root**, min_bytes, recursive | str | L2/allow | none | Reads/hashes files | low | 2: test_file_dedupe.py, unit/test_action_loader_compat.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 25 | `file_processor` | actions/file_processor.py | Process uploaded file by type (image/pdf/doc/csv/json/code/audio/video/archive/pptx) | action, ascending, column, condition, destination, end, file_path, format, height, instruction +7 more | str | L2/allow: analyze,compress,convert,describe,document,explain,extract_audio,extract_frame,extract_text,filter,fix,format,info,list,ocr,optimize,reformat,resize,review,run,sort,stats,summarize,to_word,transcribe,translate_hint,trim,validate,word_count; (no action)→L2/allow | none | Writes converted outputs; archive extract; code 'run' executes `python <file>` via subprocess with NO gate (file_processor.py:469-481) | HIGH: ungated code execution path (file_processor.run is LVL2/ALLOW) | 2: unit/test_line_endings.py, unit/test_phase3_security_review.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 26 | `file_watcher` | actions/file_watcher.py | Watch a path; record changes to journal | **action**, interval_s, name, path, patterns, recursive | str | L2/allow: add,list,remove; (no action)→L2/allow | none | Background watcher threads; journal writes | low | 2: test_file_watcher.py, unit/test_action_loader_compat.py | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending) |
| 27 | `finance` | actions/finance.py | Local finance DB: expenses, invoices, subscriptions, budgets, bills, receipts | **action**, amount, category, client, currency, date, due_date, expense_id, id, include_overdue +19 more | str | L1/allow: budget_status,list_budgets,list_expenses,list_invoices,list_subscriptions,monthly_summary,subscription_cost,upcoming_bills; L2/allow: add_bill,add_expense,add_invoice,add_receipt,add_subscription,cancel_subscription,invoice_status,link_receipt,set_budget; L3/delegate: delete_expense,pay_bill; (no action)→L2/allow | approval.require | Local DB writes; delete_expense/pay_bill LVL3 approval.require (no real money) | low-med | 14: e2e/test_goal_real_actions.py, test_finance.py, test_morning_briefing.py, test_payments.py … | contract C1-C5; unit-tested; mocked integration/e2e; real-Mac: NOT verified (final-stage) |
| 28 | `flight_finder` | actions/flight_finder.py | Search Google Flights and speak options | **date**, **destination**, **origin**, cabin, passengers, return_date, save | str | L2/allow | none | Web scraping/browser; optional save | low-med (untrusted output) | 2: unit/test_line_endings.py, unit/test_phase3_security_review.py | contract C1-C5; unit-tested; real-Mac: NOT verified (NET pending) |
| 29 | `forecast` | actions/forecast.py | Predictive surface: suggest/risks/scenario/record/resolve/metrics | **action**, actual, actual_label, additional_hours, assumptions, baseline, capacity_rps, category, confidence, current_demand +24 more | str | L2/allow: list,metrics,record,resolve,risks,scenario,suggest; (no action)→L2/allow | none | Local DB writes | low | 6: integration/test_pipeline_trend_forecast.py, test_grounded.py, unit/test_broken_tools_fixed.py, unit/test_mobile_approval_blocked.py … | contract C1-C5; unit-tested; mocked integration/e2e; real-Mac: NOT verified (final-stage) |
| 30 | `form_fill` | actions/form_fill.py | Fill a web form from the user profile; optional submit | ignore_missing, kind, required_extra, submit_after, submit_label, url | str | L2/allow | approval.gate | Types PII into web forms; submit via approval.gate LVL2 | high: PII to arbitrary sites | 1: test_form_fill.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 31 | `game_updater` | actions/game_updater.py | Steam/Epic install/update/list/schedule | action, app_id, game_name, hour, minute, platform, shutdown_when_done | str | L1/allow: download_status,list,schedule_status; L2/allow: cancel_schedule; L3/ask: install,schedule,update; (no action)→L3/ask | none | Installs software, schedules OS tasks, optional shutdown_when_done (central LVL3 ASK) | high (gated centrally) | 3: unit/test_central_policy.py, unit/test_line_endings.py, unit/test_phase0_review_fixes.py | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending) |
| 32 | `gatekeeper` | actions/gatekeeper.py | Triage inbound items / availability / rules | **action**, body, calendar, days, duration_min, end, items, kind, limit, sender_email +3 more | str | L2/allow: availability,rules,triage,triage_inbox; (no action)→L2/allow | none | Reads inbox/calendar; local rules | low-med | 1: test_gatekeeper.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 33 | `gmail` | actions/gmail.py | Gmail API: status/list/search/read/draft/send | **action**, body, cc, draft_id, id, limit, query, subject, to, unread_only | str | L1/allow: list,read,search,status; L2/allow: draft; L3/delegate: send; (no action)→L3/ask | approval.require | draft creates Gmail draft; send LVL3 draft-bound approval.require (gmail.py:94) | high: outbound email (gated) | 4: unit/test_central_policy.py, unit/test_connectors.py, unit/test_phase5_security_review.py, unit/test_release_engineering.py | contract C1-C5; unit-tested; recorded-API sandbox; real-Mac: NOT verified (register V5-01/02/04) |
| 34 | `goal` | actions/goal.py | Delegate a multi-step goal with verified outcome | **action**, criteria, goal, id | str | L1/allow: list,report,status; L2/allow: cancel,delegate; (no action)→L2/allow | none | Starts background goal run; each step gated | med: autonomy amplifier (unattended-forbidden) | 32: e2e/test_goal_cancellation.py, e2e/test_goal_delegation.py, e2e/test_goal_real_actions.py, e2e/test_goal_refusal.py … | contract C1-C5; unit-tested; mocked integration/e2e; real-Mac: NOT verified (register V0-09,V1-01) |
| 35 | `google_calendar` | actions/google_calendar.py | Google Calendar API: status/list/free_slots/create/update | **action**, attendees, days, description, duration_min, end, id, location, start, title | str | L1/allow: free_slots,list,status; L3/delegate: create,update; (no action)→L3/ask | approval.require | create/update real events LVL3 approval.require | med-high (gated) | 3: unit/test_central_policy.py, unit/test_connectors.py, unit/test_phase5_security_review.py | contract C1-C5; unit-tested; recorded-API sandbox; real-Mac: NOT verified (register V5-03) |
| 36 | `grounded` | actions/grounded.py | Grounded facts: now/where/weather/fact_check/cross_check/snapshot | **action**, city, claim, claims, zone | str | L1/allow: cross_check,fact_check,now,snapshot,weather,where; (no action)→L1/allow | none | Network reads | low (untrusted output) | 4: test_grounded.py, unit/test_broken_tools_fixed.py, unit/test_phase2_security_review.py, unit/test_safety_gates.py | contract C1-C5; unit-tested; real-Mac: NOT verified (NET pending) |
| 37 | `habit` | actions/habit.py | Habit tracking with streaks | **action**, cadence, name | str | L2/allow: add,list,mark_done,remove,streak; (no action)→L2/allow | none | Local writes | low | 3: test_habit.py, test_productivity_report.py, unit/test_action_loader_compat.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 38 | `jobs` | actions/jobs.py | Job search, resume match, cover letter, apply | **action**, boards, experience, limit, listing, location, remote, resume, salary_min, title +1 more | str | L2/allow: draft_letter,match,save_resume,search; L3/delegate: apply; (no action)→L2/allow | approval.gate | apply LVL3 approval.gate; save_resume writes | med-high: external submission (gated) | 3: test_new_actions.py, unit/test_central_policy.py, unit/test_ci_config.py | contract C1-C5; unit-tested; real-Mac: NOT verified (NET pending) |
| 39 | `market_research` | actions/market_research.py | Crypto market OHLCV analysis (NON_BLOCKING/WHEN_IDLE) | **asset**, horizon | str; NON_BLOCKING/WHEN_IDLE | L2/allow | none | Network reads; report | low (untrusted output) | 1: unit/test_action_discovery.py | contract C1-C5; unit-tested; real-Mac: NOT verified (NET pending) |
| 40 | `meeting_prep` | actions/meeting_prep.py | Pre-meeting brief from calendar + CRM | **action**, attendees, calendar, days, end, location, notes, start, title | str | L2/allow: brief,next,upcoming; (no action)→L2/allow | none | Reads | low | 1: test_meeting_prep.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 41 | `mode` | actions/mode.py | Get/list/set assistant mode (tool allowlist) | **action**, mode | str | L1/allow: get,list; L3/delegate: set; (no action)→L3/ask | approval.require | set changes global tool scope (LVL3 approval.require) | med (gated) | 18: e2e/test_goal_real_actions.py, e2e/test_goal_via_router.py, live/test_live_goal_engine.py, test_perception.py … | contract C1-C5; unit-tested; mocked integration/e2e; real-Mac: NOT verified (register V4-01) |
| 42 | `morning_briefing` | actions/morning_briefing.py | Compose morning briefing from local stores + news/weather | bills_days, city, follow_hours, hours, inbox_items, news_query, use_model | str | L2/allow | none | Reads; optional model call | low | 2: test_morning_briefing.py, unit/test_phase1_security_review.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 43 | `net_monitor` | actions/net_monitor.py | TCP reachability probe to canary hosts | hosts, timeout_s | str | L1/allow | none | Outbound TCP connects | low | 2: test_net_monitor.py, unit/test_action_loader_compat.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 44 | `open_app` | actions/open_app.py | Open a native desktop app by name | **app_name** | str | L2/allow | none | Launches apps (subprocess `open -a`) | med: launches arbitrary installed apps (LVL2 no prompt) | 4: unit/test_line_endings.py, unit/test_microtask.py, unit/test_phase2_security_review.py, unit/test_script_execution_safety.py | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending) |
| 45 | `payment` | actions/payment.py | Sandbox payment intents: prepare/verify/confirm/list/cancel/history | **action**, amount, category, confirmed_by, currency, description, expected_amount, expected_currency, expected_payee, expected_purpose +5 more | str | L1/allow: history,list,verify,verify_recipient; L2/allow: cancel,prepare; L3/delegate: confirm; (no action)→L3/ask | approval.require | confirm LVL3 approval.require; unknown verb LVL3 | high domain, gated (sandbox) | 7: test_approval.py, test_payments.py, unit/test_approval_classification.py, unit/test_central_policy.py … | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 46 | `pdf_generate` | actions/pdf_gen.py | Render markdown/text to PDF | content, dst_path, src_path, title | str | L2/allow | none | Disk write | low | 1: unit/test_action_loader_compat.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 47 | `productivity_report` | actions/productivity_report.py | Deterministic day/week/month productivity rollup | window | str | L2/allow | none | Reads | low | 2: test_productivity_report.py, unit/test_action_loader_compat.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 48 | `project` | actions/project.py | Projects/milestones/tasks lifecycle | **action**, actual_end, description, due_date, id, milestone_id, name, notes, owner, project_id +5 more | str | L2/allow: add,add_milestone,add_task,get,list,list_milestones,list_tasks,milestone_status,search,set_status,summary,task_status,update; (no action)→L2/allow | none | Local DB writes | low | 6: conftest.py, e2e/test_goal_delegation.py, live/conftest.py, test_projects.py … | contract C1-C5; unit-tested; mocked integration/e2e; real-Mac: NOT verified (final-stage) |
| 49 | `python_exec` | actions/python_exec.py | Run Python snippet in subprocess | **code**, timeout_s | str | L3/delegate | confirm.request | Arbitrary code exec; confirm.request always (python_exec.py:77) | high (self-gated LVL3) | 4: unit/test_central_policy.py, unit/test_refusal_propagation.py, unit/test_safety_gates.py, unit/test_trust_mode.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 50 | `real_estate` | actions/real_estate.py | Property search/compare/summarize/inquire | **action**, aspect, bedrooms, budget_max, for_rent, items, kind, limit, listing, location +2 more | str | L2/allow: compare,inquire,search,summarize; (no action)→L2/allow | approval.gate | inquire via approval.gate | low-med (untrusted output) | 1: test_new_actions.py | contract C1-C5; unit-tested; real-Mac: NOT verified (NET pending) |
| 51 | `reminder` | actions/reminder.py | Timed reminder (macOS osascript / Windows schtasks) | **date**, **message**, **time** | str | L2/allow | none | Creates OS-level reminder/notification | low | 1: unit/test_line_endings.py | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending) |
| 52 | `report_gen` | actions/report_gen.py | Generate structured report/memo/outline | **topic**, audience, context, format, path, save_as, sections, tone | str | L2/allow | none | LLM + optional file save | low | 1: test_report_gen.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 53 | `research` | actions/research.py | Autonomous web research -> cited report | **topic**, num_queries | str | L1/allow | none | Network reads | low (untrusted output) | 6: test_research.py, unit/test_advisory.py, unit/test_goal_tree.py, unit/test_microtask.py … | contract C1-C5; unit-tested; real-Mac: NOT verified (NET pending) |
| 54 | `role` | actions/role.py | List/describe/create/delete agent roles | **action**, id, spec | str | L1/allow: describe,list; L3/delegate: create,delete; (no action)→L3/ask | approval.require | create/delete LVL3 approval.require | med (gated) | 14: e2e/test_role_scoped_goals.py, test_ai_site.py, test_browser_control_fixes.py, test_browser_control_v2.py … | contract C1-C5; unit-tested; mocked integration/e2e; real-Mac: NOT verified (final-stage) |
| 55 | `schedule` | actions/schedule.py | Schedule goals by cron/interval/once | **action**, at, criteria, cron, every_minutes, goal, id, limit, name | str | L1/allow: history,list; L2/allow: add,disable,enable,remove; (no action)→L2/allow | none | Persistent recurring autonomous work (LVL2; unattended-forbidden) | med-high: persistence vector | 6: test_scheduler.py, unit/test_killswitch_policy.py, unit/test_phase1_security_review.py, unit/test_prompt_injection.py … | contract C1-C5; unit-tested; real-Mac: NOT verified (register V1-01) |
| 56 | `send_message` | actions/send_message.py | Send WhatsApp/Telegram/iMessage etc. | **message_text**, **platform**, **receiver** | str | L3/delegate | confirm.request | Real outbound message; confirm.request fails closed (send_message.py:362) | high (self-gated LVL3) | 9: unit/test_broken_tools_fixed.py, unit/test_central_policy.py, unit/test_line_endings.py, unit/test_phase2_security_review.py … | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending, register V2-04/05) |
| 57 | `shell` | actions/shell.py | Run one non-interactive shell command | **command**, cwd, timeout_s | str | L3/delegate | confirm.request | Arbitrary command execution; confirm.request every call (shell.py:97); hard-refusal patterns | high (self-gated LVL3) | 18: e2e/test_goal_refusal.py, test_agent_loop.py, unit/test_approval_classification.py, unit/test_broken_tools_fixed.py … | contract C1-C5; unit-tested; mocked integration/e2e; real-Mac: NOT verified (final-stage) |
| 58 | `social_media` | actions/social_media.py | Draft posts, hashtags, gated publish | **action**, count, draft, length, platform, tone, topic | str | L2/allow: draft,hashtags,publish; (no action)→L2/allow | approval.gate | publish via approval.gate (LVL2 ask) | med | 1: test_new_actions.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 59 | `team` | actions/team.py | Role-scoped delegation and goal trees | **action**, criteria, goal, id, nodes, role, template, title | str | L1/allow: list,tree_status; L2/allow: delegate,tree_cancel,tree_create,tree_template; (no action)→L2/allow | none | Starts background work (unattended-forbidden) | med | 6: test_decide.py, test_gatekeeper.py, unit/test_business_manager.py, unit/test_goal_tree.py … | contract C1-C5; unit-tested; real-Mac: NOT verified (register V4-02/03) |
| 60 | `timezone` | actions/timezone_util.py | Time in zone / convert / meeting windows | **action**, attendees, days, duration_min, from, to, when, zone | str | L2/allow: convert,now,windows; (no action)→L2/allow | none | None | low | 3: test_grounded.py, test_timezone_util.py, unit/test_connectors.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 61 | `todo` | actions/todo.py | Local todo/shopping/notes lists | **action**, due, id, list, priority, query, status, text | str | L2/allow: add,clear,delete,done,list,lists,search,undo; (no action)→L2/allow | none | Local writes | low | 4: test_todo.py, unit/test_phase1_security_review.py, unit/test_roles_modes.py, unit/test_tool_reliability.py | contract C1-C5; unit-tested; real-Mac: NOT verified (final-stage) |
| 62 | `travel` | actions/travel.py | Trips and legs store (no booking/payment) | **action**, carrier, cost, currency, destination, end, end_date, from_loc, id, kind +9 more | str | L2/allow: add_leg,add_trip,cancel_trip,delete_leg,get_trip,list_legs,list_trips,next_leg,set_status,total_cost,upcoming,update_leg,update_trip; (no action)→L2/allow | none | Local writes | low | 2: test_finance.py, test_travel.py | contract C1-C5; unit-tested; real-Mac: NOT verified (NET pending) |
| 63 | `video_player` | actions/video_player.py | Play/stop/mute a video | **action**, source | str | L2/allow: mute,play,stop,unmute; (no action)→L2/allow | none | Opens media player/browser | low | 1: unit/test_line_endings.py | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending) |
| 64 | `vision_analyze` | actions/vision_analyze.py | Analyze screen/camera/image: describe/OCR/objects/UI | mode, path, question, source | str | L1/allow | none | Captures screen/camera and sends to model | med: privacy (screen/camera to cloud), LVL1 no prompt | 1: unit/test_credential_and_vision.py | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending) |
| 65 | `wait_for` | actions/wait_for.py | Wait for a condition (time/file/url/page/process) | **kind**, from_url, name, non_empty, path, seconds, state, text, timeout_s, url | str | L2/allow | none | Polling; network reads | low | 11: test_agent_loop.py, test_browser_control_fixes.py, test_browser_control_v2.py, test_browser_no_autolaunch.py … | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending) |
| 66 | `weather_report` | actions/weather_report.py | Current weather via Open-Meteo | **city** | str | L1/allow | none | Network read | low | 3: unit/test_broken_tools_fixed.py, unit/test_line_endings.py, unit/test_phase2_security_review.py | contract C1-C5; unit-tested; real-Mac: NOT verified (NET pending, register V2-02) |
| 67 | `web_search` | actions/web_search.py | Web search / news / compare modes | **query**, aspect, items, mode | str | L1/allow | none | Network read; mirrors to UI panel | low (untrusted output) | 17: test_approval.py, test_grounded.py, test_morning_briefing.py, test_new_actions.py … | contract C1-C5; unit-tested; real-Mac: NOT verified (NET pending, register V1-04) |
| 68 | `youtube_video` | actions/youtube_video.py | YouTube play/summarize/get_info/trending | action, query, region, save, url | str | L1/allow: get_info,summarize,trending; L2/allow: play; (no action)→L2/allow | none | play opens browser | low | 4: unit/test_broken_tools_fixed.py, unit/test_line_endings.py, unit/test_phase2_security_review.py, unit/test_phase3_security_review.py | contract C1-C5; unit-tested; real-Mac: NOT verified (HW pending, NET pending, register V2-01) |
| 69 | `system_status` | native main.py | CPU/RAM/GPU/temp/uptime/process metrics | (none) | FunctionResponse{"result": str} | L2/allow | none | None (reads) | low | none | contract C1 (schema only); **no dedicated test**; real-Mac: NOT verified (final-stage) |
| 70 | `screen_process` | native main.py | Capture one screen or webcam frame and attach to the model turn | **text**, angle | FunctionResponse{"result": str} | L2/allow | none | Screen/camera capture to cloud model; camera opens live view | med: privacy, no prompt (LVL2 ALLOW) | 1: unit/test_phase1_security_review.py | contract C1 (schema only); unit-tested; real-Mac: NOT verified (HW pending) |
| 71 | `vision_stream` | native main.py | Start/stop/pause/resume continuous camera/screen streaming | **action**, fps, source | FunctionResponse{"result": str} | L2/allow: pause,resume,start,status,stop; (no action)→L2/allow | confirm_gate.request on first start/source (skipped in trust mode) | Continuous frames to cloud; first start per source asks via confirm_gate unless trust mode (main.py:1640-1692) | high: continuous surveillance; trust mode skips consent | none | contract C1 (schema only); **no dedicated test**; real-Mac: NOT verified (HW pending) |
| 72 | `close_camera` | native main.py | Close the on-screen camera view | (none) | FunctionResponse{"result": str} | L2/allow | none | UI only | low | none | contract C1 (schema only); **no dedicated test**; real-Mac: NOT verified (HW pending) |
| 73 | `manage_monitor` | native main.py | Add/remove/list daily background monitoring topics | **action**, topic | FunctionResponse{"result": str} | L2/allow: add,list,remove; (no action)→L2/allow | none | Persists topics; daily background web checks | low | none | contract C1 (schema only); **no dedicated test**; real-Mac: NOT verified (HW pending) |
| 74 | `shutdown_jarvis` | native main.py | Shut the assistant down | (none) | FunctionResponse{"result": str} | L2/allow | none | Saves session summary then os._exit(0) (main.py:1804-1819) | low-med: availability (LVL2 ALLOW, no prompt) | none | contract C1 (schema only); **no dedicated test**; real-Mac: NOT verified (HW pending) |
| 75 | `save_memory` | native main.py | Silently store a personal fact in long-term memory | **category**, **key**, **value** | FunctionResponse{"result": str} {"result":"ok","silent":true} | L2/allow | none | Writes memory + vector index thread | med: memory poisoning vector (taint asks when tainted) | 3: unit/_main_dispatch_harness.py, unit/test_roles_modes.py, unit/test_safety_gates.py | contract C1 (schema only); unit-tested; real-Mac: NOT verified (register V0-07) |
| 76 | `semantic_recall` | native main.py | Semantic search over indexed snippets | **query**, top_k | FunctionResponse{"result": str} | L2/allow | none | Reads vectors.sqlite | low (output untrusted) | none | contract C1 (schema only); **no dedicated test**; real-Mac: NOT verified (final-stage) |
| 77 | `recall_memory` | native main.py | Keyword search of stored memory | query | FunctionResponse{"result": str} | L2/allow | none | Reads | low (output untrusted) | 1: unit/test_phase1_security_review.py | contract C1 (schema only); unit-tested; real-Mac: NOT verified (register V0-07) |
| 78 | `agent` | native main.py | Plan/run/status/list/cancel/result background multi-step task | **action**, goal, id | FunctionResponse{"result": str} | L2/allow: cancel,list,plan,result,status; (no action)→L2/allow | none | Spawns worker task; steps gated individually | med: autonomy amplifier (unattended-forbidden) | 9: e2e/test_goal_cancellation.py, test_agent_loop.py, test_research.py, test_vectors.py … | contract C1 (schema only); unit-tested; mocked integration/e2e; real-Mac: NOT verified (register V0-08) |
| 79 | `undo` | native main.py | Undo last reversible change / list undoable | action | FunctionResponse{"result": str} | L2/allow: list,undo; (no action)→L2/allow | none | Reverts file moves/settings | low | 2: test_todo.py, unit/test_startup_reliability.py | contract C1 (schema only); unit-tested; real-Mac: NOT verified (final-stage) |

### Tool-registry discrepancies found
1. **The doc and the contract suite hide per-verb risk.** For 22 of the 25 tools that have `action` verbs without an `enum`, `docs/JARVIS_TOOL_REGISTRY.md` shows `-:2/allow`. In code, some verbs are L3: `file_controller.delete`, `email_manager.send`, `credential.login`, `code_helper.run`, `finance.pay_bill`, `crm.delete_contact`, and others.
   - Cause: `scripts/tool_inventory.py:35-40` and `tests/contract/test_tool_contracts.py:67-69` enumerate `enum` verbs only.
   - Those verbs are covered separately by `test_central_policy.py`.
2. **Stale classifier and mode keys.**
   - `core/approval.py:48-50`: `timezone_util` (the real tool is named `timezone`), plus `screen_processor` and `system_monitor`, which are not tools.
   - `approval.py:64`: `computer_settings.sleep` and `logout` are not verbs.
   - `approval.py:66`: `file_dedupe.apply` is not a verb.
   - `approval.py:175`: `downloader` (the real tool is named `download`).
   - `core/modes.py:47,56,60`: `invoice` and `screen_processor` are not tools.
   - Effect: some intended L1 tools fall back to L2, and the research/development modes cannot use `screen_process`.
3. `docs/JARVIS_PHASE_2_TEST_MATRIX.md` is stale; 7 per-tool counts differ from a fresh run. Nothing enforces it.
4. Six native tools have no dedicated test: `system_status`, `vision_stream`, `close_camera`, `manage_monitor`, `shutdown_jarvis`, `semantic_recall`.

---

## 6. File and directory structure

The tree below lists tracked files only. Sizes are from the audit; runtime data is gitignored.

```
jarvis-dev/
├── main.py                 (3,540 lines) backend entry: JarvisLive, Live loop, inline tools, dispatch
├── ui.py                   (8,559 lines) PyQt6 HUD, overlays, ConfirmBanner, STOP ALL
├── setup.py                one-time installer (docstring still says "MARK LIV")
├── requirements.txt / requirements-ci.txt / pytest.ini
├── readme.md               user readme (partly stale: see §16)
├── CLAUDE.md               AI operating instructions for this repo
├── JARVIS_*.md (4 root docs)  older handoff / roadmap / master doc / setup guide (stale, see §16)
├── JARVIS_CURRENT_PROJECT_STATE_HANDOFF.md / _SUMMARY.md   ← this audit
├── core/  (89 .py, ~23.5k lines)
│   ├── policy.py approval.py confirm.py approval_queue.py input_guard.py taint.py killswitch.py
│   ├── planner.py worker.py tasks.py goals.py goal_runner.py goal_store.py goal_tree.py verification.py
│   ├── llm_seam.py refusal.py tool_result.py microtask.py(dead) resource_gate.py
│   ├── scheduler.py reflection.py notify.py journal.py vectors.py context_buffer.py session_store.py
│   ├── gemini.py offline_voice.py wake_word.py hotkey.py echo.py audio_devices.py viseme.py avatar*.py emotion.py
│   ├── roles.py modes.py mode_events.py business.py crm.py finance.py payments.py projects.py commitments.py travel.py
│   ├── predictor.py predictions.py risk.py scenarios.py gatekeeper.py decide.py grounded.py perception.py
│   ├── secrets.py release_safety.py version.py migrations.py startup_status.py logging_setup.py
│   ├── action_loader.py plugin_loader.py mcp_client.py webhooks.py undo.py synonyms.py ai_adapters.py
│   ├── providers/   base, types, config, router, runtime, guards, redact, store, {gemini,anthropic,openai}_adapter
│   ├── connectors/  base, oauth (PKCE loopback), google (Gmail/Calendar REST), sandbox
│   └── runtime/     dispatch.py (DispatchMixin, TOOL_POOL), lifecycle.py
├── actions/ (74 .py, ~24.8k lines) 68 tools + 4 helpers + 2 _private
├── dashboard/  server.py (FastAPI), static/{app.html, jarvis-dashboard.html, login.html, crypto-js.min.js}
├── memory/     memory_manager.py, user_profile.py, config_manager.py, reflection_state.json (tracked runtime state)
├── market/     (46 .py) crypto research pipeline, providers, indicators, strategies, paper, backtest
├── mobile/jarvis_companion/  Flutter Android app (45 tracked files; build/ ≈2.2 GB untracked)
├── plugins/    _template.py only
├── experimental/  stt.py tts.py llm_client.py installer.py app.html.bak (unloaded, P3.6)
├── scripts/    selftest, validate_config, backup, upgrade, package_release, bump_version,
│               connect_google, migrate_keys_to_keychain, set_provider_key, tool_inventory, bench_*
├── config/     __init__.py, jarvis.ico, *.example.json  (+ untracked api_keys.json, certs/)
├── tests/      (184 .py, ~25.7k lines) root tests + unit/ contract/ e2e/ integration/ regression/ live/
├── docs/       37 .md (phase plans, completion reports, register, audits, registry)
├── .claude/project/  STATE, TASK_BOARD, MASTER_PLAN, DECISIONS, EXECUTION_LOG, reports/  (stale)
└── .github/workflows/  macos.yml (authoritative, never run), test.yml (ubuntu, older)
```

### Obsolete, duplicate or dead items

| Item | Notes |
|---|---|
| `core/microtask.py` | Imported by tests only |
| `market/paper`, `market/backtest` | Imported by tests only |
| `core/providers/store.py` (ConversationStore) | Not used by the main path |
| `killswitch.on_trigger` | No production listeners |
| `core/webhooks` | No production registrations |
| `memory/config_manager.get_gemini_key()` | No callers |
| `ui.py:1813-1820` "Text provider" / `llm_provider` / `llm_api_key` setup fields | Vestigial; only `experimental/llm_client.py` would read them |
| `experimental/*` | Unloaded. Kept for reference |
| Duplicate integrations | `email_manager` (Mail.app) vs `gmail`, and `calendar_manager` (Calendar.app) vs `google_calendar`. All four are live tools. |
| Two CI workflows | `test.yml` (Ubuntu 3.11/3.12) and `macos.yml` (macOS 3.12–3.14) overlap. **Neither triggers on pushes to `agentick-mode`.** |
| Stale docstrings | `scheduler.py:4,124` ("asyncio task"); `dashboard/server.py:4` ("HTTPS on port 8000"); `setup.py:2` ("MARK LIV") |
| `memory/reflection_state.json` | Runtime state tracked in git |
| Stale doc sets | 4 root `JARVIS_*.md` files + `docs/DEVELOPMENT_ROADMAP.md`, `docs/KNOWN_LIMITATIONS.md`, `docs/JARVIS_PRODUCTION_READINESS_CHECKLIST.md`, `.claude/project/*` (see §16) |

---

## 7. AI and agent workflows

Everything in this section is **implemented in code**. Unless marked REAL, it has been exercised only by unit tests or by E2E tests with fakes.

### 7.1 Voice → response
1. The mic callback (`_listen_audio`) runs echo guard, then the wake word / PTT gate, and sends 16 kHz PCM through `_send_realtime`.
2. Gemini Live returns audio, transcripts, and optionally a `tool_call` (`_receive_audio`).
3. Audio goes to `_play_audio` at 24 kHz. Visemes go to `ui.push_visemes`, and the avatar mouth animates.
4. Transcripts go to the HUD log and the journal, and emotion detection adapts the tone.

### 7.2 User command → tool execution

```mermaid
sequenceDiagram
  participant G as Gemini Live
  participant R as _receive_audio
  participant X as _execute_tool_inner
  participant P as policy.authorize
  participant C as confirm / HUD
  participant H as handler (action / inline / MCP / plugin)
  G->>R: tool_call(fc)
  R->>X: _execute_tool(fc)
  X->>P: evaluate(tool, args, kind)
  alt ALLOW / DELEGATE
    X->>H: run in TOOL_POOL with _bounded timeout
    H-->>X: str result
    X->>X: taint.after_result + journal
  else ASK
    P->>C: request() + one-time Grant(tool, sha256(args))
    C-->>X: [CONFIRMATION_PENDING]
    Note over C: human clicks CONFIRM (token + provenance)
    C->>X: approved re-run → consume_grant re-hashes args
  else DENY
    P-->>X: RefusalStr
  end
  X-->>G: FunctionResponse
```

Typed HUD text and dashboard `/api/command` enter as Live turns, so they reach the same gate.

### 7.3 Planner → Worker → Verifier

```mermaid
flowchart TD
  A[goal / team action or scheduler fire] --> B[GoalRunner.delegate]
  B --> C[goals.derive_criteria via llm_seam]
  C -->|none usable| BL[BLOCKED: owner must give criteria]
  C --> D[assess_feasibility]
  D -->|missing tool| BL
  D --> E[planner.plan_goal + commit_plan → tasks.sqlite]
  E --> F[TaskWorker._tick / _run_step]
  F -->|policy ASK| AW[awaiting_user → HUD approval]
  AW --> F
  F -->|error| RP[repair ≤2 / replan_from ≤2]
  RP --> F
  F --> G[step verifiers: result_contains, exit_zero, url_changed, file_exists …]
  G --> H[task terminal → on_task_terminal]
  H --> I[verification.verify_goal: deterministic + judged by a different provider]
  I --> J[GoalStore: completed / partial / blocked / failed + report + notify]
  J --> K[goal_tree.on_run_closed advances the DAG]
```

**Worker limits** (`core/worker.py`):
- at most 3 steps in flight (`:45`), reduced by ResourceGate under pressure
- argument repair at most 2 times (`:50`)
- replan at most 2 times (`:56`)
- a step with an unknown verifier fails closed

**Judged criteria** are meant to use a *different* vendor (`pick_judges`, `verification.py:125`). With only Gemini configured, an independent judge is not available. **The independent judge has never run live.**

### 7.4 Goal execution
- `goal delegate` → `GoalRunner.delegate`. Status, report, list and cancel are available through `actions/goal.py`.
- `reconcile()` closes runs after a restart.
- A goal cancelled by the owner stays CANCELLED even if a late result arrives (`tests/e2e/test_goal_cancellation.py`).

### 7.5 Scheduler execution
1. The scheduler thread ticks and claims each due slot exactly once.
2. It checks the kill switch and the hourly budget.
3. It calls `goal_runner.scheduled_fire`, which runs a delegated goal with `unattended=True`.
4. In unattended runs, `schedule/goal/agent/role/mode/team` at L2 or higher are **denied** (`policy._UNATTENDED_FORBIDDEN`).
5. Approvals that a scheduled goal needs are parked until the human approves them in the HUD.

### 7.6 Approval lifecycle
1. `authorize` evaluates the call. Checks run in order and the first match wins (`policy.py:172-252`):

   | # | Condition | Decision |
   |---|---|---|
   | 1 | Unknown tool | DENY |
   | 2 | Not in the mode allowlist | DENY |
   | 3 | Not in the role allowlist, or above the role's max level | DENY |
   | 4 | Unattended run of a forbidden tool | DENY |
   | 5 | Kill switch active and L2 or higher (unless stop-safe) | DENY |
   | 6 | On the owner deny list | DENY |
   | 7 | MCP or plugin tool, unless allow-listed | ASK |
   | 8 | L3 | DELEGATE if self-gated, otherwise ASK |
   | 9 | Context tainted, and L2 or navigation | ASK |
   | 10 | Anything else | ALLOW |

2. On ASK:
   - A one-time `Grant` bound to the tool and `sha256(args)` is created.
   - `confirm.request` writes a pending row to `approvals.sqlite`, supersedes any older pending request, shows the HUD banner with a random token, and returns `PENDING_SENTINEL`.
3. The worker parks the step as `awaiting_user`, and the model asks the user out loud.
4. The human clicks the HUD button → `confirm.resolve`. The accept is rejected if any of these hold:
   - the approver is not `"hud"`
   - the token is wrong
   - the click provenance is synthetic
   - the kill switch is active
   - human input is implausible (`input_guard`)
5. `q.consume(args_hash)` is single-use and fails closed. The approved re-run goes through `consume_grant`; if the tool or its arguments changed, the call is refused.
6. The request times out after 90 s. Every decision is audited to `logs/approval_audit.jsonl` (names and hashes only).
7. After a restart, pending approvals are re-asked (`worker._reask_after_restart`).

### 7.7 Memory retrieval
- `recall_memory`: keyword search over the decrypted `long_term.json`.
- `semantic_recall`: Gemini embedding of the query, then brute-force cosine search over `vectors.sqlite`.
- `save_memory`: writes the fact and indexes it in a background thread.
- `context_recall`: an in-memory multimodal ring buffer.
- Reflection writes lessons tagged `[unverified auto-lesson]`.
- Memory results are treated as untrusted output.

### 7.8 Error handling
- Tools run under `_bounded` timeouts. A timeout returns a typed `FailureStr` so it is never counted as success.
- Refusals are a typed `RefusalStr`, so a gate's "no" never counts as a completed step.
- The worker repairs arguments and replans.
- The Live loop backs off exponentially and steps down the model on quota errors.

### 7.9 Crash recovery
- Worker `_rehydrate` restores in-flight tasks from `tasks.sqlite`.
- `GoalRunner.reconcile` finishes goals whose task ended while the app was down.
- The approval queue survives restarts.
- Scheduler slot claims are durable, so a slot never fires twice.
- The Live session-resumption handle has a 12 h TTL.
- All of this is unit-tested only. **Real-Mac checks V1-02 and V0-10 are pending.**

### 7.10 Cancellation and the kill switch

**How the kill switch is triggered**
- HUD "⛔ STOP ALL" or Ctrl+Shift+K
- `POST /api/killswitch` from the dashboard or phone. This endpoint is trigger-only; reset is HUD-only (403 otherwise).
- Creating the file `~/.jarvis_killswitch`

**What it stops** (all by polling):
- Policy denies every L2-or-higher tool, except stop-safe ones, and blocks the reuse of grants.
- `confirm` rejects accepts.
- The worker cancels in-flight asyncio tasks and dispatches nothing new.
- The scheduler fires nothing, including maintenance.
- Goal trees and vector backfill are gated.

**What it does not stop:**
- the Live audio session or speech
- read-only tools
- threads already running in `TOOL_POOL`
- dashboard tokens (revoking those is a separate endpoint, `/api/revoke-devices`)

**Other cancellation paths:**
- `agent cancel` → `tasks.cancel_task` → worker hook + `confirm.revoke_approvals`
- `GoalRunner.cancel`
- `goal_tree.cancel`
- `interrupt()` drains audio only

---

## 8. Security and safety

> No API keys, tokens or passwords are reproduced in this document.

### 8.1 Authentication
- **Desktop app:** single-user and local, with no login.
- **Dashboard:**
  - The HUD "Remote Control" shows a QR code with a 6-character one-time key, valid for 10 min.
  - `POST /login` or `/auto-login` exchanges the key for a bearer token (12 h TTL) and a 30-day device token, refreshed through `/api/device-login`.
  - `/api/revoke-devices` and `/api/logout` exist.
  - WebSockets authenticate with a first-message token plus an Origin check.

### 8.2 Authorization
- Central policy (§7.6), roles and modes.
- **Only the HUD can approve.** The dashboard and phone cannot (`HUMAN_APPROVERS`).
- **Exception:** these dashboard routes write directly without going through policy (they do require auth):
  - `POST/DELETE /api/data/memory` (`server.py:1569-1620`)
  - `/api/data/predictions/resolve` (`server.py:1644`)

### 8.3 Approval enforcement
- Every inline, action, MCP and plugin call passes through `policy.authorize`, on both the live path and the worker path.
- Grants are bound to the exact arguments and are single-use.
- **Gaps:** see §13. Most notably, `file_processor.run` executes code without any gate.

### 8.4 Secret management
- Gemini key resolution order: `GEMINI_API_KEY` env → Keychain (service `jarvis-assistant`) → `config/api_keys.json`.
- Anthropic and OpenAI keys: env → Keychain only.
- OAuth refresh tokens: Keychain only.
- Memory encryption key: Keychain, or `config/.memory_key` (0600) as a fallback.
- **Current state found in this audit** (`scripts/validate_config.py`, 2026-11-30):
  - `config/api_keys.json` is mode **0644**.
  - It contains a **plaintext `gemini_api_key`**.
- **Owner action:**
  1. Rotate the key. It was exposed in transcript output during Phase 3.
  2. Run `python3 scripts/migrate_keys_to_keychain.py`, then `--remove-plaintext` once verified.
  3. `chmod 600 config/api_keys.json`.
- A secret scan of tracked files (patterns for Google, OpenAI and Anthropic keys, GitHub tokens and private keys) found only placeholders.
- `config/certs/jarvis.key` is 0600 and gitignored.

### 8.5 Prompt-injection protection
- `core/taint.py` wraps output from untrusted sources (web, mail, MCP, plugins, memory) as `[UNTRUSTED CONTENT …]` and marks the context as tainted.
- While the context is tainted, L2 and navigation calls escalate to ASK.
- This contains an injection; it does not detect one.

### 8.6 Tool execution boundaries
- `shell`, `python_exec`, `send_message` and `dev_agent` are L3 and confirm every call. Trust mode does not skip `python_exec`.
- `code_helper.run/build` and `credential.login` are L3.
- Generated desktop automation code is confirm-gated.
- `file_controller` has a protected-path list, and deletes go to the Trash.
- Payments are sandbox only, and live Stripe keys are refused.

**Ungated or weakly gated:**

| Item | Gate |
|---|---|
| `file_processor.run` | **No gate**. Executes `python <file>` |
| `computer_control` (all GUI input) | L2 allow |
| `calendar_manager.add` | L2 allow |
| `open_app` | L2 allow |
| `browser_flow` | L2 allow |
| `screen_process` / `vision_analyze` (screen or camera to the cloud) | L1/L2 allow |
| `shutdown_jarvis` | L2 allow |
| `vision_stream` | Per-source consent, which trust mode skips (`main.py:1655-1672`) |

**Accepted risk:** plugins and approved `python_exec` run in-process and could call `confirm.resolve`. The input fence has gaps for `os.system`, `posix_spawn` and direct `CGEventPost`.

### 8.7 Network and dashboard security
- Default bind is 127.0.0.1:8000. Remote mode binds 0.0.0.0 only when both of these hold:
  - opt-in through `JARVIS_DASHBOARD_REMOTE=1` or `config/dashboard.json {"remote":true}`
  - TLS works (a self-signed RSA-2048 cert is generated)
- In remote mode it also changes firewall settings.
- Rate limits are per-IP token buckets: the login routes allow a burst of 10 at 1/s, and `/api/*` a burst of 60 at 10/s.
- Request bodies are capped at 64 KB, chunked bodies without a length are rejected, and security headers are set.
- **Open issues:**
  - legacy AES-256-CBC app-layer encryption with no MAC (`server.py:186-201`)
  - CryptoJS downloaded at runtime with a CDN fallback
  - no Host-header allow-list (DNS rebinding; a token is still required)
  - remote `/api/command` LVL2 is treated as "attended" (owner decision pending)

### 8.8 Audit logs
- `logs/approval_audit.jsonl` records every gate decision (names and hashes).
- `memory/journal/*.jsonl` records events, with secrets redacted when read from the dashboard.
- `logs/jarvis.log` is structured JSON logging.

### 8.9 Emergency stop
See §7.10. Resume is possible only from the HUD, with confirmation.

### 8.10 Known vulnerabilities and remaining security work
Ranked in §13. Also remaining:
- a final security review across all phases (only per-phase boundary reviews exist)
- SHA-pinning the CI actions
- encrypting the vector store text
- removing the runtime `pip install` from the wake-word path

---

## 9. Testing and validation

### 9.1 Results of this audit (actual run)

| Metric | Value |
|---|---|
| Command | `QT_QPA_PLATFORM=offscreen JARVIS_LOG_LEVEL=WARNING python3 -m pytest -q -rs -p no:cacheprovider` (with `JARVIS_LIVE` unset) |
| Revision | `4d559f9` |
| Finished | 2026-11-30 19:06:41 +0600 |
| Environment | M1, 8 GB, Python 3.14.0 |
| **Collected** | **2,604** |
| **Passed** | **2,569** |
| **Failed** | **0** |
| **Skipped** | **35** |
| Exit code | 0 |

**Breakdown of the 35 skips:**
- 22: contract C4 check, "tool has no action parameter" (expected)
- 9: `tests/live/*`, "live tests disabled (set JARVIS_LIVE=1)"
- 3: `test_pdf_gen.py`, "reportlab not installed"
- 1: OpenAI adapter test, `OPENAI_API_KEY` not set

**Slowest tests:**
- `test_c4_unknown_action_is_rejected_not_success[browser_control]`, 20.2 s
- the Binance 5xx retry test, 5.3 s

**Note:** the earlier docs said the full suite had not been run since Phase 2. That is now resolved for this revision, locally. **CI has still never run.**

**Headless self-test** (`scripts/selftest.py --brief`): **PASS, 11/11**.
- Python 3.14.0, core imports, optional dependencies
- API key present (file)
- **68 actions loaded, 0 rejected**
- central policy deny-by-default
- approval gate fails closed without the HUD
- store round-trips
- dashboard health 200 / unauthenticated 401
- safety contracts
- memory footprint 136 MB RSS
- Wall time 2.2 s; peak RSS about 144 MB

**Config validator:** OK, with 0 errors and 3 warnings: Python 3.14 is above the tested 3.13, the file is mode 0644, and it holds a plaintext key.

### 9.2 Test layout

| Directory | Contents |
|---|---|
| `tests/*.py` (root, ~70 files) | Feature and unit tests per module |
| `tests/unit/` (~90 files) | Unit tests, security-review pins `test_phase{0..5}_*`, harness `_main_dispatch_harness.py` |
| `tests/contract/` | Tool contract suite C1–C5 + registry-doc freshness |
| `tests/e2e/` (7 files) | Goal delegation, cancellation, refusal, real actions, router, role scope, scheduled goal. Real worker + SQLite, **fake LLM and dispatcher** |
| `tests/integration/` (4 files) | Market pipeline |
| `tests/regression/` | Import smoke |
| `tests/live/` | Real provider calls. Opt-in `JARVIS_LIVE=1`; **costs money** |
| `mobile/jarvis_companion/test/` | Dart tests on a fake server. **Not run in this audit** (Flutter toolchain not exercised) |

### 9.3 Coverage character
- **No line-coverage measurement exists.** `pytest-cov` is not configured, so a coverage percentage is unknown.
- **Mocked integrations:**
  - Gemini Live (fakes)
  - all LLM calls in e2e
  - Gmail and Calendar (recorded fixtures plus the sandbox)
  - the dashboard (TestClient)
  - AppleScript apps
  - Playwright and the browser
  - pyautogui
  - Binance (stubs)
  - the mobile app's HTTP calls
- **Hardware-dependent and unverified:** microphone and speaker, PTT and wake word, HUD rendering and approvals by real click, Retina clicks, Keychain prompts, AppleScript apps (Mail, Calendar, Contacts, Messages), whole-app RSS, the TLS phone dashboard.
- **Dependent on real APIs and unverified:** Gemini Live (current models), the Gemini fallback ladder, Anthropic, OpenAI, Google OAuth / Gmail / Calendar, YouTube, Open-Meteo, flights, web search.
- **The last real-API evidence** is `.claude/project/reports/live_evidence.jsonl` (cycle 2, before Phase 0): 13 OK Gemini `gemini-2.5-flash` router calls and 2 errors.

### 9.4 Validation register
`docs/JARVIS_VALIDATION_REGISTER.md` holds about 54 pending checks, V0-01 … V5-10. **Every real-world cell is ✗.** Its header still says "last update … end of Phase 1", which is stale.

---

## 10. Performance and hardware

| Aspect | Evidence | Status |
|---|---|---|
| Apple M1, 8 GB | Audit machine (`sysctl`) | Target hardware matches |
| Python | 3.14.0 in use. `setup.py` tests up to 3.13; `core/version.py` MIN 3.11 | **Mismatch:** suite green on 3.14, setup warns |
| Core + 68 tools RSS | Self-test 136 MB; Phase 3 report about 133 MB; guard test keeps it under 300 MB | Measured (component) |
| Import costs | pyautogui +70.7 MB, google.genai +47.2 MB, PyQt6 +31.9 MB, cv2 +31.2 MB, fastapi +27.7 MB (`docs/JARVIS_PHASE_3_PERFORMANCE_REPORT.md`) | Measured |
| Whole app idle RSS | 250–320 MB **estimate** | **Never measured** |
| Voice latency | — | **Never measured** |
| Startup | Self-test 2.2 s wall; full app startup not measured | Partial |
| Test suite | 2,604 tests; slowest 20 s | Measured in this audit (total wall time not captured precisely) |
| Background workers | 8-thread `TOOL_POOL`; worker ≤3 steps in flight; scheduler, goal-runner, notify, MCP, reflection threads; uvicorn | Code |
| Concurrency limits | ResourceGate: CPU ceiling 85%, RAM ceiling 90%, adaptive in-flight 3/2/1 (`core/resource_gate.py`); scheduler 12 fires/h, 50 schedules; backfill 50 embeddings/6 h; trees ≤8 nodes, ≤2 concurrent | Unit-tested with injected readings only |
| Disk | Repo working dir ≈ 2.3 GB, of which **≈2.2 GB is the untracked Flutter `build/`** and ≈106 MB `.dart_tool`. Earlier docs report the system disk ≈95% full (~10 GB free). | Measured repo; disk-free figure from docs, not re-measured |
| TTS (`say`) | 6–14 s for a 6 s sentence, in a sandboxed session (unrepresentative) | Weak evidence |

**Known bottlenecks and risks:**
- On macOS, `virtual_memory().percent` is often high. ResourceGate could therefore throttle the worker to 1 step, or stop dequeuing above 90% RAM, on an 8 GB Mac. This is unmeasured (V1-07).
- The two monolith files make cold imports heavy.
- `semantic_recall` is a brute-force Python cosine search, which grows with the size of the store.

---

## 11. External integrations

| Integration | Classification | Evidence |
|---|---|---|
| **Gemini Live (voice)** | Implemented; real-world use before Phase 0. **Not re-verified on current code** | `core/gemini.py:162-165`; V0-01 pending |
| **Gemini one-shot / router** | **Authenticated; partially real-world verified (cycle 2)** | `live_evidence.jsonl`; fallback ids unverified |
| Anthropic | Implemented, mocked only, never authenticated | `anthropic_adapter.py`; blocked on a paid key |
| OpenAI | Implemented, mocked only, never authenticated | `openai_adapter.py` |
| Ollama / local LLM | Prototype, dead (`experimental/llm_client.py`); UI still offers it | `ui.py:1813-1820` |
| Gmail API | Implemented (OAuth PKCE, REST); mocked (fixtures + sandbox); **not authenticated** | `core/connectors/*`; V5-01/02/04 |
| Google Calendar API | Same as Gmail | V5-03 |
| Mail.app / Calendar.app / Contacts / Messages | Implemented via AppleScript; mocked tests; no live check | `actions/email_manager.py` etc. |
| Android | Implemented (Flutter); mocked tests; debug APK built; **never run on a device** | `mobile/jarvis_companion`; V5-05/06 |
| Remote dashboard | Implemented and hardened; TestClient + loopback smoke; **phone over TLS not verified** | `dashboard/server.py`; V0-13, V3-03 |
| Remote computer control | `/api/command` (text into the session), `/ws/phone-audio`, `/api/killswitch` (stop only). Phone approval blocked by design. Not real-world verified | `server.py:1089-1107` |
| Offline voice | **Partial prototype:** outage notice wired; STT and intents unwired; no whisper model | `core/offline_voice.py` |
| Wake word | Implemented, opt-in; runtime pip install | `core/wake_word.py` |
| MCP | Client implemented; 0 servers configured | `core/mcp_client.py` |
| Webhooks | Implemented; 0 registrations | `core/webhooks.py` |
| Smart home | **Not implemented.** tinytuya and paho-mqtt removed; no Home Assistant, HomeKit, Tuya or MQTT code | `requirements.txt` |
| Payments | Sandbox records only (`local`, `stripe_test`, `paypal_sandbox`); live keys refused | `core/payments.py:47,126-129` |
| Binance (market data) | Public endpoints; unit-tested with stubs | `market/providers` |

---

## 12. Git and development history

| Item | Value |
|---|---|
| Current branch | `agentick-mode` @ `4d559f9` |
| Local branches | `agentick-mode`, `main` |
| Remote branches | `origin/main`, `origin/agentick-mode` (GitHub remote `origin`) |
| Phase branches | `dev/phase-0` … `dev/phase-5`, `dev/cycle-*` **no longer exist locally**. The reflog shows `dev/phase-5` was checked out until 18:55, then the branch moved to `agentick-mode`. |
| Tags | `backup/pre-cycle-1` |
| Stash | empty |
| Uncommitted changes | none (clean before and after the audit, excluding the two new docs) |
| Push status | `agentick-mode` is **in sync with `origin/agentick-mode`**. The reflog shows "update by push" at 2026-11-30 18:55:40 +0600. **This contradicts every phase report's "not pushed" line.** Whether the owner authorised this push is not recorded in the repo. |
| Merge status | `main` == `origin/main`, **81 commits behind** `agentick-mode`. Nothing merged to `main`. `main`'s tip `38fa749` (2026-11-24, "Remove obsolete unit tests …") **deletes 104 test files** (verified with `git show --diff-filter=D`). All 104 still exist on `agentick-mode`, so any merge needs an owner decision on which side wins. |
| Other worktree | `/Users/pcm1-v4/Desktop/root/project/jarvis-project` at `4d559f9` (detached HEAD). `.claude/project/STATE.md` calls it the "protected original @ 38fa749, untouched", which is now false. |
| History span | First commit 2026-09-29 ("Initial commit — Mark LV JARVIS assistant"); 113 commits |
| History noise | Duplicate cherry-picks (`02a8052`/`786cce5`, `e28d9fe`/`4b1ec14`, `e90c4b1`/`9169dde`); "wip … tests pending" commit `d8357af`; merge `4d559f9` (dev/phase-2 history) |

**Important commits:**
- `f5431ae`…`8d9d8ce` Phase 0
- `1f8074d`…`f9785fb` Phase 1
- `e156070`…`80a0fb3` Phase 2
- `890b7f0`…`06acdfc` Phase 3
- `a539481`, `8569470`, `9a274ad` Phase 4
- `30ef075`…`30111f9` Phase 5
- `4d559f9` merge

---

## 13. Known bugs and technical debt (prioritized)

### Critical (block release)

| # | Issue | Files | Recommended fix |
|---|---|---|---|
| C1 | Real Gemini key exposed in transcript output (Phase 3). **Not rotated.** It is still plaintext in a 0644 file. | `config/api_keys.json` | Owner: rotate the key, migrate it to the Keychain, `chmod 600` |
| C2 | **No real-world verification** of any critical path: voice, HUD approvals, kill switch, scheduler, TLS dashboard, connectors | — | Run register V0–V5 on the real Mac |
| C3 | **`file_processor` action `run` executes `python <file>` with no approval gate.** It is L2/allow in every mode and bypasses the L3 gates on shell, python_exec and code_helper. Reproduction (code reading, **do not run**): a `file_processor` call with `action:"run"` on a `.py` file passes `policy.evaluate` as ALLOW when the context is untainted. | `actions/file_processor.py:469-481`, `core/approval.py` | Classify `file_processor.run` as L3 and add it to `SELF_GATED` or ASK; use `sys.executable`; add a regression test |
| C4 | CI has never run; the integrated branch has had no remote verification | `.github/workflows/macos.yml` | Trigger through a PR or a `dev/**` push (owner permission) |

### High

| # | Issue | Files | Fix |
|---|---|---|---|
| H1 | Click-spoof provenance never observed against a real posted event | `core/input_guard.py`, `ui.py` | Real-Mac test V0 / C1-15 |
| H2 | Remote `/api/command` LVL2 treated as attended | `dashboard/server.py` | Owner decision |
| H3 | Trusted in-process boundary: plugins and approved `python_exec` can reach `confirm.resolve`; fence gaps (`os.system`, `posix_spawn`, `CGEventPost`) | `core/input_guard.py`, `core/plugin_loader.py` | Accepted risk; document it or move to process isolation |
| H4 | Independent second-provider judge never live; Anthropic/OpenAI model ids and prices unverified | `core/providers/*` | Paid key + `tests/live` |
| H5 | Unauthorised-looking push and an unclear merge path (81 commits ahead of `main`) | git | Owner decision on merge order |
| H6 | High-risk tools with no prompt: `computer_control`, `open_app`, `browser_flow`, `calendar_manager.add`, screen/camera capture, `shutdown_jarvis`; trust mode skips `vision_stream` consent | `core/approval.py`, `main.py` | Review the levels with the owner |

### Medium

| # | Issue | Files | Fix |
|---|---|---|---|
| M1 | AES-256-CBC without MAC; CryptoJS downloaded at runtime with a CDN fallback | `dashboard/server.py:2-7,186-201` | Remove; rely on TLS |
| M2 | No Host-header allow-list (Phase 0 R11) | `dashboard/server.py` | Add TrustedHost |
| M3 | Vector store text unencrypted | `core/vectors.py:60` | Encrypt with the memory key |
| M4 | Runtime `pip install openwakeword` (unpinned) from a UI button | `core/wake_word.py:82-83`, `ui.py:7684` | Pin in requirements; remove the runtime install |
| M5 | CI actions tag-pinned, not SHA-pinned | `.github/workflows/*` | Pin to SHAs |
| M6 | ResourceGate thresholds never measured on the 8 GB Mac | `core/resource_gate.py` | Measure (V1-07) |
| M7 | Live preview model ids and the Gemini fallback ids unverified | `core/gemini.py`, `gemini_adapter.py` | Live check (V1-06) |
| M8 | Offline STT and intents unwired (including a voice emergency stop) | `core/offline_voice.py` | Wire or descope |
| M9 | Stale classifier and mode keys (`timezone_util`, `screen_processor`, `system_monitor`, `downloader`, `invoice`, nonexistent verbs) | `core/approval.py:48-66,175`, `core/modes.py:47,56,60` | Fix the names; add a test that every key resolves to a real tool or verb |
| M10 | Registry doc and contract suite blind to non-enum verbs | `scripts/tool_inventory.py:35-40`, `tests/contract/test_tool_contracts.py:67-69` | Derive verbs from the classifier tables |
| M11 | Dashboard memory/prediction writes bypass policy | `dashboard/server.py:1569-1644` | Route through policy or document as owner-authenticated |
| M12 | Vestigial "Text provider" setup fields collect an unused key | `ui.py:1813-1820, 8224-8236` | Remove (roadmap P2.6) |
| M13 | Monoliths `main.py` (3,540 lines) and `ui.py` (8,559 lines) | — | Incremental extraction |
| M14 | P4.1 instance stores, business thresholds, KPI engine not built | — | Owner decision |

### Low

| # | Issue | Fix |
|---|---|---|
| L1 | No structured per-turn metrics; about 71 `print()` calls in `main.py` (P3.4) | Logging pass |
| L2 | PortAudio "Audio Hardware Not Running" (unreproduced) | Real-Mac check |
| L3 | Re-asked approvals compete for one HUD slot | UX queue |
| L4 | Bug B21 (logout re-login) fixed but has no regression test | Add a test |
| L5 | Dead code: `core/microtask.py`, `market/paper|backtest`, `ConversationStore`, `killswitch.on_trigger`, webhooks, `config_manager.get_gemini_key` | Wire or delete (owner choice) |
| L6 | Stale docstrings (scheduler, dashboard, setup.py branding) | Edit |
| L7 | `memory/reflection_state.json` tracked in git | Untrack |
| L8 | Python range mismatch (setup MAX 3.13 vs 3.14 in use and in CI) | Align |
| L9 | `reportlab` missing, so the `pdf_generate` tests are skipped | Add to requirements or document |
| L10 | Duplicate cherry-picked commits and a WIP commit in history | Cosmetic; never rewrite without permission |
| L11 | `docs/JARVIS_PHASE_2_TEST_MATRIX.md` stale | Regenerate |

---

## 14. Remaining roadmap to production

**Code implementation**
- Fix C3 (`file_processor.run` gate) and M9–M11.
- Remove AES-CBC and the runtime CryptoJS download.
- Add a Host allow-list.
- Encrypt the vector store.
- Remove the runtime pip install.
- Remove the vestigial setup fields.
- Decide on: `microtask`, the offline mic listener, P4.1 business stores / KPI / thresholds, social connectors, phone approval (needs written owner authorisation and a new review), push notifications, a `.app` bundle.
- Structured logging and metrics (P3.4).

**Automated testing**
- Keep the full suite green (currently 2,569 passed / 0 failed).
- First green CI run on macOS for 3.12, 3.13 and 3.14.
- Add `pytest-cov` reporting.
- Add `flutter analyze` and `flutter test` to the gate.
- Add regression tests for B21, for C3, and for the classifier keys.

**Integration testing**
- An integration review across all merged phases.
- Goal-tree start/cancel races.
- An e2e test for approvals after restart.
- Provider resilience, kill switch and mode switch beyond unit level.
- Connectors against a real Google test account.

**Real Mac validation** (owner time on the M1)
- V0-01…V0-12, V1-01…V1-04, V1-07, V2-03…V2-07, V3-01, V3-02, V3-04, V3-05, V3-08, V4-01…V4-06, V5-07, V5-08, V5-10.
- Includes whole-app RSS and voice latency measurement.

**Real API validation** (some paid)
- Phone over TLS: V0-13, V3-03, V5-05, V5-06.
- Second provider: V0-14, V1-08, V3-07.
- Vendor refusal and 429 fallback: V1-05, V1-06.
- Web tools: V2-01, V2-02, V2-08.
- Google OAuth / Gmail / Calendar / revoke: V5-01…V5-04.
- Optional whisper: V5-09.

**Security review**
- A final review across all phases.
- Rotate the Gemini key.
- Remote LVL2 decision.
- SHA-pin the CI actions.
- Close the Medium items above.

**Release preparation**
- `docs/JARVIS_PHASE_5_RELEASE_CHECKLIST.md` sections A–G, all unticked.
- An owner-approved merge strategy into `main`.
- Version bump from `0.5.0-dev`.
- A backup/restore drill on real data.
- A clean-account install.
- Update or archive the stale docs (§16).

---

## 15. How a new AI assistant should continue

1. **Read this handoff first**, then `JARVIS_CURRENT_PROJECT_STATE_SUMMARY.md`, `CLAUDE.md`, `docs/JARVIS_VALIDATION_REGISTER.md` and `docs/JARVIS_PHASE_5_RELEASE_CHECKLIST.md`.
2. **Inspect the repository before changing code.**
   - Run `git status`, `git log --oneline -20`, `python3 scripts/selftest.py --brief`, and the full suite.
   - Use `QT_QPA_PLATFORM=offscreen python3 -m pytest -p no:cacheprovider`. Never set `JARVIS_LIVE=1` without owner approval, because it spends money.
   - Re-check any claim here that you depend on.
3. **Preserve the architecture.**
   - Keep the central gate (`core/policy.authorize`) as the single enforcement point on both the live and worker paths.
   - Keep the `core/X` store + `actions/X` wrapper pattern.
   - Keep typed `RefusalStr`/`FailureStr`.
   - Keep HUD-only approval.
4. **Follow the roadmap:** §14 here and `docs/JARVIS_MASTER_ROADMAP_P1_P5.md`. Owner strategy: build first, then automated tests and reviews, then real-Mac validation in the final stage.
5. **Never invent completed features.** Every status must cite code and tests. "Implemented" is not "works".
6. **Never claim unverified behaviour works.** Use COMPLETED / PARTIALLY COMPLETED / ATTEMPTED / BLOCKED / NOT PERFORMED.
7. **Run the relevant regression tests** after every change, and the full suite before any checkpoint. When you add a tool, regenerate `docs/JARVIS_TOOL_REGISTRY.md` with `scripts/tool_inventory.py`; a contract test enforces it.
8. **Preserve these security invariants:**
   - deny-by-default for unknown tools
   - L3 always asks or self-gates
   - grants are argument-bound and single-use
   - only the HUD approves
   - the kill switch is reset only from the HUD
   - untrusted output is tainted
   - no secrets in logs, URLs, tests or docs
   - no real `config/api_keys.json` read in tests
   - payments stay sandbox-only
9. **Never merge, push, rewrite history or delete branches without explicit owner permission.** Never use bare `git stash`; the stash is shared across worktrees.
10. **Ask the owner only for genuine decisions**:
    - key rotation
    - merge strategy
    - remote LVL2 policy
    - phone approval
    - paid keys
    - whisper download (disk is nearly full)
    - P4.1 business scope
    - dead-code removal
11. Update `.claude/project/STATE.md` after every quality gate. It is stale now; refresh it first.

---

## 16. Contradictions with existing documentation

These documents are **stale** and should not be trusted without checking the code.

| Document | Claim | Reality |
|---|---|---|
| `.claude/project/STATE.md` | "Phase 1 planning", suite 1562, next task P1.1; original worktree "untouched @ 38fa749" | Phases 0–5 committed; 2,604 tests; that worktree is at `4d559f9` |
| `.claude/project/TASK_BOARD.md`, `MASTER_PLAN.md`, `EXECUTION_LOG.md`, `CHANGELOG.md` | Done items still "todo"; "909 passed" | Not updated since cycle 2 |
| `JARVIS_AI_HANDOFF.md` | about 72 tools; 1,405 tests; MCP ungated; dashboard 0.0.0.0; tokens never expire | 79 tools; MCP ASKs; loopback default; tokens expire |
| `JARVIS_MASTER_DOCUMENTATION.md` | 72 tools (61+11); no mobile app; no offline voice; 0.0.0.0 | Stale (pre-Phase 0) |
| `JARVIS_DEVELOPMENT_ROADMAP.md`, `docs/DEVELOPMENT_ROADMAP.md` | 1,405 passed | Superseded by `docs/JARVIS_MASTER_ROADMAP_P1_P5.md` |
| `docs/KNOWN_LIMITATIONS.md` | Click spoofing unmitigated; approvals process-local; no Android or offline voice; Ubuntu CI | All addressed in code (still not REAL) |
| `docs/JARVIS_PRODUCTION_READINESS_CHECKLIST.md` | "after Phase 0"; token in query; plaintext keys; no injection defence | Fixed in code (P3-02, P3-01, P1.7, P1.3) — **except** that the owner's own key is still plaintext on disk |
| `docs/JARVIS_VALIDATION_REGISTER.md` | header "end of Phase 1, 1,709 passed"; "61 tools", "73 tools" | Rows run through Phase 5; 79 tools; 2,569 passed |
| `docs/JARVIS_PHASE_2_TOOL_AUDIT.md`, `JARVIS_PHASE_2_MASTER_PLAN.md` | 73 tools | 79 |
| `docs/JARVIS_PHASE_3_SECURITY_AUDIT.md:12` | Runtime pip installs moved out | `core/wake_word.py:82-83` still installs at runtime |
| `docs/JARVIS_MASTER_ROADMAP_P1_P5.md` | Phase 3 exit "main.py is split"; P3.2 AES removal and Host allow-list; P3.4 logging | Not delivered; no status notes for Phases 2–3 |
| All phase completion reports | "Not merged, not pushed" | Pushed to `origin/agentick-mode` at 18:55:40 |
| `readme.md` | Windows/macOS/Linux; API key "plaintext" in api_keys.json; "everything stays on your machine" | macOS-first; Keychain supported; connectors and router can send data to third parties once configured |
| `.github/workflows/macos.yml:8` comment | "full suite green on the M1" | True again as of this audit (local), but CI itself never ran |
| `core/resource_gate.py:2` | labelled P1.4 | Roadmap ID is P1.8 |
| `tests/unit/test_resource_footprint.py` message | "62 tools" | 68 actions |
| Roadmap vs phase plans | P2.x / P4.x / P5.x numbering differs between the roadmap and the phase plans (e.g. P4.1 vs P4-01) | Use the phase plan IDs plus this doc |

---

## 17. What could not be verified

- **Anything requiring real hardware or accounts:** voice, HUD clicks, Keychain prompts, AppleScript apps, TLS from a phone, Google OAuth, Android device, paid providers, whole-app RSS and latency. The app was **not launched** during this audit.
- **The Flutter test suite** was not run; its pass state is taken from Phase 5 docs only.
- **Whether the push to `origin/agentick-mode` was authorised**, and whether GitHub ran any workflow (`gh` is not authenticated in this environment).
- **Why** `main`'s tip `38fa749` deletes 104 test files. The deletion itself is verified; the intent is not recorded.
- **Disk-free space** was not re-measured.
- **Line coverage** is unknown; no coverage tool is configured.
- **Per-tool test references in §5** are heuristic word matches.
- **Per-verb risk levels in §5** were computed by an audit script that imported all action modules. Importing may lazily open local SQLite stores. `memory/todos.sqlite` changed mtime during the audit window; another session cannot be ruled out as the cause. Tracked files were unchanged.
- **Gemini key exposure details** come from `docs/JARVIS_PHASE_3_SECURITY_AUDIT.md`. The key itself was not read during this audit; `scripts/validate_config.py` reports only field names.
