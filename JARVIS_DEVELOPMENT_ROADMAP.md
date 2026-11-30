# JARVIS — DEVELOPMENT ROADMAP

Date: 2026-11-30 · Based on the audit in `JARVIS_MASTER_DOCUMENTATION.md` (branch `dev/audit-docs`, HEAD `226e24d`).
Principle: **consolidate and prove before expanding.** JARVIS is a Stage 3 assistant with a Stage 4 engine that has never been validated in the live app. New big features (Business Manager, Android, connectors) come after the foundation is verified.

Every task's "done" = code + regression test + full suite green (currently 1405 passed / 13 skipped) + observed behaviour where it is UI/voice.

Effort scale: S ≤ 1 day · M 2–4 days · L 1–2 weeks (single developer + AI pair).

---

## Phase overview

| Phase | Goal | Tasks | Exit criterion |
|---|---|---|---|
| 0 Prove | Real app runs; critical risks closed | C1–C6 | Smoke test passes on owner's Mac; no CRITICAL security item open |
| 1 Reliable autonomy | Stage 4 for real | H1–H7 | Scheduled + delegated goals complete with verified evidence, survive restart |
| 2 Tool quality | Tools honest and tested | H8–H9, M1–M3 | Every tool tested; no tool reports success without checking |
| 3 Platform health | Maintainable, efficient | M4–M10 | main.py split; CI covers macOS; dead code removed |
| 4 Expansion | Stage 5 | L1–L7 | Per-feature acceptance in design docs |

---

## CRITICAL

### C1 — Launch the real app and record a smoke test
- **What:** owner-present run of `python main.py` on the Mac; scripted checklist: setup overlay, voice turn, text turn, 3 read-only tools, 1 LVL2 + 1 LVL3 tool (approve and deny), `agent plan`, `goal delegate` + `goal cancel`, reconnect after network drop, dashboard pairing.
- **Why:** nothing in the dev branch has been observed in the live app; every later decision depends on it.
- **Files:** none changed; add `docs/LIVE_SMOKE_TEST.md` (checklist + results).
- **Tech:** manual + logs; optionally `scripts/smoke_checklist.py` to collect logs.
- **Dependencies:** owner's machine and Gemini key.
- **Expected result:** list of working/broken behaviours with evidence; bugs filed.
- **Effort:** S.

### C2 — Dashboard network hardening
- **What:** bind `127.0.0.1` by default (LAN/Tailscale opt-in setting); remove automatic firewall modification (`_ensure_network_access`); refuse to start without TLS instead of HTTP fallback; token expiry + persistence + real revocation; authenticate `/health`; serve CryptoJS locally (or drop app-layer AES-CBC and rely on TLS).
- **Why:** today any device on the network can reach the login surface, and authenticated remote text goes straight into the LLM with tool access.
- **Files:** `dashboard/server.py` (≈192-400, 456, 573-680, 1646-1675), `main.py:2866-2876`, `memory/config_manager.py` (new setting), tests `tests/test_dashboard_*`.
- **Tech:** FastAPI, uvicorn, `secrets`, SQLite for tokens.
- **Dependencies:** none.
- **Expected result:** dashboard unreachable from LAN unless enabled; tokens expire; tests for each rule.
- **Effort:** M.

### C3 — Central approval gate
- **What:** classify every tool call in one place — `_execute_tool_inner` (voice) and `_agent_dispatch` (worker) — using `core/approval.py`; default MCP and plugin tools to LVL2 (LVL3 for write-like names); close gaps: `computer_control` (LVL2 for click/type/hotkey), `file_controller` delete/move (LVL3 as already classified), calendar writes; fix dead approval keys (`timezone_util`, `downloader`, `screen_processor`, `system_monitor`) to real tool names.
- **Why:** gating is opt-in per action; a new or external tool is ungated by default.
- **Files:** `main.py` (~941-989, 1396-1778), `core/approval.py`, `actions/computer_control.py`, `actions/file_controller.py`, `actions/calendar_manager.py`, `core/mcp_client.py`; new `tests/unit/test_central_gate.py`.
- **Dependencies:** none.
- **Expected result:** test proves every registered tool name resolves to a level and that LVL3 is refused headless for actions, MCP and plugins.
- **Effort:** M.

### C4 — HUD click-spoofing mitigation
- **What:** confirm buttons accept only genuine user input: block `computer_control`/pyautogui clicks while a confirmation is pending or when coordinates fall in the HUD window; optionally require a key chord or short hold.
- **Why:** the model could approve its own LVL3 action by clicking the HUD.
- **Files:** `ui.py` (~7807 confirm handlers), `core/confirm.py`, `actions/computer_control.py`; tests.
- **Effort:** M.

### C5 — Startup correctness bugs
- **What:** (a) Live session key via `core/gemini.api_key()` (keychain first) and relax the UI gate accordingly; (b) install the mac/Linux PTT shortcut at startup when PTT is saved on; (c) `sys.excepthook`/try-around `JarvisLive.__init__` that shows the error in the HUD; (d) fix `self._conn_backoff` (`main.py:3170`).
- **Files:** `main.py:315, 819-823, 3170, 3203-3215`, `ui.py:7548-7597, 8078-8084`.
- **Expected result:** keychain-only setup works; PTT works after restart; init failure visible.
- **Effort:** S.

### C6 — Goal-runner wiring per process, not per session
- **What:** move `goal_runner.configure`, listener registration and the reconcile thread out of the per-session TaskGroup (`main.py:2972-2982`).
- **Why:** each reconnect rebuilds the runner and spawns another reconcile thread (duplicate reconciliation).
- **Effort:** S.

## HIGH

### H1 — Second provider + full live test suite
- **What:** add an Anthropic or OpenAI key via env/keychain; run `tests/live` fully; verify model ids and prices in `core/providers/*_adapter.py` / `config.py`.
- **Why:** independent verification is the central unproven claim; with Gemini only, judged criteria cap at PARTIAL.
- **Dependencies:** owner supplies a key (paid). **Effort:** S.

### H2 — REFUSED sentinel
- **What:** tools return a typed refusal (e.g. `[REFUSED] reason`) when a gate refuses; worker marks the step `failed` (no repair loop on refusals).
- **Files:** `core/confirm.py`, `core/approval.py`, `actions/shell.py`, `python_exec.py`, `email_manager.py`, `browser_control.py`, `core/worker.py`; tests. **Effort:** S–M.

### H3 — Scheduler online
- **What:** instantiate `core/scheduler.Scheduler` once per process; `_fire` → `goal_runner.delegate` (or planner) so fired tasks get steps; fix `core/risk.py:118` (`Scheduler.list`); expose `schedule` tool; respect killswitch.
- **Why:** without it there is no unattended autonomy (scheduled briefings, monitoring, recurring goals).
- **Files:** `core/scheduler.py`, `core/risk.py`, `main.py`, new `actions/schedule.py`; e2e test "scheduled goal completes". **Effort:** M.

### H4 — Persistent approvals across restart
- **What:** on restart, re-hydrate pending approvals from `approval_queue` as re-validatable items (args hash re-checked) instead of expiring; HUD lists them.
- **Files:** `core/approval_queue.py`, `core/confirm.py`, `core/worker.py`, `ui.py`. **Effort:** M.

### H5 — Provider resilience
- **What:** honour 429 `retry-after`; per-model fallback (flash → flash-lite) inside the router; prune unverified model ids from `core/gemini.py` ladders after checking the models list API.
- **Files:** `core/providers/router.py`, `gemini_adapter.py`, `core/gemini.py`. **Effort:** M.

### H6 — Killswitch usable
- **What:** HUD button + global hotkey + authenticated dashboard endpoint calling `killswitch.trigger()`/`reset()`; also stop the voice session's tool dispatch, not only the worker.
- **Files:** `core/killswitch.py`, `ui.py`, `dashboard/server.py`, `main.py`. **Effort:** S–M.

### H7 — Prompt-injection guard (baseline)
- **What:** wrap fetched web/email/CRM/file text in an "untrusted content" envelope in tool results; block LVL3 actions in the same turn as untrusted content unless the user re-confirms by voice/HUD; add tests with injected instructions.
- **Files:** `actions/web_search.py`, `research.py`, `browser_control.py`, `email_manager.py`, `file_processor.py`, `core/approval.py`. **Effort:** M.

### H8 — Fix broken/misleading tools
- `weather_report`: return real data via `core/grounded` (Open-Meteo) or remove the tool.
- `youtube_video`: migrate to current `youtube-transcript-api` instance API and pin version.
- `send_message`: implement mac path (AppleScript/iMessage or WhatsApp Desktop) **or** report "typed, not verified" instead of "sent"; restore or remove the `_whatsapp_core` dependency.
- `dev_agent._open_vscode`: cross-platform (`code` CLI / `open -a`).
- Default OS from `platform.system()` when config absent (`send_message.py:31`, `screen_processor.py:65`).
- `computer_control.screen_click`: scale screenshot pixels to logical coordinates (Retina).
- Setup overlay: remove or wire the unused "LLM provider" fields.
- **Effort:** M total.

### H9 — Tests for untested tools
- **What:** mocked unit tests for `computer_control`, `computer_settings`, `open_app`, `file_processor`, `reminder`, `youtube_video`, `video_player`, `wait_for`, `flight_finder`, `credential`, `web_search`, `game_updater` (gating + argument handling + failure messages).
- **Effort:** M.

## MEDIUM

| ID | Task | Files | Why / expected result | Effort |
|---|---|---|---|---|
| M1 | Wire micro-task path for simple requests and `ResourceGate` into worker | `main.py`, `core/microtask.py`, `core/resource_gate.py`, `core/worker.py` | fewer LLM round trips; RAM-aware concurrency on 8 GB | M |
| M2 | Route planner/repair through `ProviderRouter` (enable `use_router_for_agents` after H1/H5) | `core/llm_seam.py`, `config/providers.json` | survive Gemini outages/quotas | S |
| M3 | Requirements hygiene: remove unused deps (google-api-python-client, google-auth-oauthlib, tinytuya, paho-mqtt, openpyxl) or implement; add/pin openwakeword; pin youtube-transcript-api; stop runtime pip install | `requirements.txt`, `main.py:913-918`, `core/installer.py` | reproducible installs, smaller attack surface | S |
| M4 | Remove dead code (`core/stt.py`, `tts.py`, `llm_client.py`, `installer.py`) or move to `experimental/`; delete `dashboard/static/app.html.bak`, unused HTML | those files, smoke import test | less confusion for humans and AIs | S |
| M5 | Split `JarvisLive` (main.py) into modules: session/audio, tool dispatch, monitors, wiring; split `ui.py` panels | `main.py`, `ui.py`, new `core/runtime/*` | maintainability; keep CRLF/behaviour; tests first | L |
| M6 | Memory improvements: backfill vectors from long-term memory; mid-session memory refresh; provider-neutral embedding interface | `memory/memory_manager.py`, `core/vectors.py` | better recall | M |
| M7 | Durable notifications wired (`notify_queue` into worker; HUD/dashboard delivery) | `core/notify.py`, `main.py` | owner learns about finished/failed background work | S |
| M8 | Periodic reflection (daily via scheduler) | `core/reflection.py` | depends on H3 | S |
| M9 | CI: add macOS runner, Python 3.14, fastapi; run on dev branches | `.github/workflows/test.yml`, `requirements-ci.txt` | catches platform regressions | S |
| M10 | Observability: structured logging in `main.py`/`ui.py` (replace `print`), per-turn latency + RSS metrics | `core/logging_setup.py`, `main.py` | measurable performance (currently unmeasured) | M |

## LOW (after Phases 0–2)

| ID | Task | Notes |
|---|---|---|
| L1 | Agent role registry + `biz_run_role` | per `.claude/project/BUSINESS_MANAGER_DESIGN.md` §3; roles as DB records with tool allowlists |
| L2 | Mode selector (personal/workspace/business) with Live reconnect | tool set swaps per mode |
| L3 | Business Manager B1–B5 (workspace store, KPI engine, policy gateway, 3 roles, scheduled reports) | needs instance-based CRM/finance stores first (B0-6) |
| L4 | Real connectors: Gmail/Google Calendar API first, then social (official APIs, sandbox first, owner-approved publishing) | status-tagged connectors |
| L5 | Android Flutter client | needs C2 + remote approvals endpoint |
| L6 | Offline voice fallback (whisper.cpp / local TTS) and true barge-in with AEC | measure RTF on M1 8 GB first; disk space constraint |
| L7 | One-Man-Army orchestrator (goal trees, sub-agents, evaluation) | `.claude/plans/lively-gliding-gray.md`; owner decisions §48 required |

---

## Dependency graph (simplified)

```
C1 ─┬─► everything (reality check)
C2 ─┴─► L5 Android
C3 ─► C4 ─► H7
C5, C6 (independent, quick)
H1 ─► H5 ─► M2
H2 ─► H3 ─► M8, L3 (scheduled reports)
H4 ─► L5 (remote approvals)
H8, H9 (parallel) ─► M5 refactor (safer with tests)
L1 ─► L2 ─► L3 ─► L4
```

## Immediate next 10 tasks (suggested order)

1. C1 live smoke test (owner present).
2. C5 startup bugs (key path, PTT, crash visibility).
3. C6 goal-runner per-process wiring.
4. C2 dashboard hardening.
5. C3 central approval gate.
6. C4 click-spoofing mitigation.
7. H2 REFUSED sentinel.
8. H1 second provider + live suite.
9. H3 scheduler online.
10. H8 fix broken tools.

## Owner decisions needed

1. Primary platform: macOS only, or keep Windows/Linux support (much code is Windows-tuned)?
2. Paid second provider (Anthropic/OpenAI) for independent verification — budget?
3. Dashboard: LAN access needed, or localhost + Tailscale only?
4. Priority: personal-assistant reliability vs. business/orchestrator features?
5. Merge policy: when to bring `dev/cycle-2-hardening` / `dev/audit-docs` into `main`; was the test deletion in `38fa749` intentional?
