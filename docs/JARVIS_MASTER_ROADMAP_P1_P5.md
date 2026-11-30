# JARVIS Master Roadmap: Phase 1 to Phase 5

Date: 2026-11-30 · Base: `dev/phase-0` @ `8d9d8ce` (frozen; not merged, not pushed) · Planning branch: `dev/phase-1`

## Strategy (agreed with owner, 2026-11-30)

**BUILD ALL PHASES → AUTOMATED TESTING → INTEGRATION REVIEW → FINAL REAL-WORLD TESTING → FIX → VERIFY → RELEASE**

- Each phase is developed in turn, on its own branch, cut from the previous phase's branch: `dev/phase-1` → `dev/phase-2` → …
- Nothing is merged or pushed without the owner's permission.
- Automated tests, code review and security review run **continuously during every phase**. They are not deferred.
- Validation that needs hardware or real APIs (the Mac's mic and speakers, HUD clicks, macOS permissions, real provider keys, real phone and external accounts) stays **pending** until the final real-world stage. It is listed in `JARVIS_VALIDATION_REGISTER.md`.
- No feature is called complete unless the evidence supports that claim. Every feature is tracked on four separate levels:

| Level | Meaning | Evidence required |
|---|---|---|
| **Implemented** | Code exists and is wired into the running app path | file and call-site reference |
| **Automated-tested** | Unit tests exercise it with fakes for the LLM and hardware | named tests passing in the full suite |
| **Integration-tested** | e2e tests run it through real modules and real sqlite stores (the real `main.py` dispatchers via the harness, real worker, real policy, real queue); only the LLM, OS input and external services are fakes | named e2e tests |
| **Real-world-verified** | Observed on the owner's Mac with real keys, hardware and a human | entry in the final validation log |

Phase 0 deviation (recorded): Phase 0 did run real-app smoke tests (offscreen, fake key). Those results stay valid evidence, and the human-only Phase 0 checks moved to the final stage.

## Per-phase quality gates (apply to every phase)

1. **Before coding:** read-only reconnaissance of the affected code, done by me or an investigator agent.
2. **During:** every task ships with its regression tests. The relevant test subset runs during development, the **full suite** runs at each phase checkpoint, and the count must not drop below the previous phase's.
3. **Integration:** every new capability gets at least one e2e scenario through the real dispatch, policy and worker path, including a failure case ("a lying tool", a refusal, a crash) and a restart/resume case where state persists.
4. **Review:** an independent `code-reviewer` and `security-auditor` review the phase diff. Every critical, high and medium finding is fixed or explicitly accepted by the owner before the phase closes.
5. **Dependencies:** `pip check`; any new dependency is justified, pinned, and checked against **M1 / 8 GB RAM / limited disk** (budget: idle RSS of the app must not grow by more than 150 MB per phase; no model download over 500 MB without owner approval).
6. **Docs:** update the validation register, the bug tracker and the phase report. CRLF line endings in `main.py` and `dashboard/server.py` are preserved.
7. **Phase exit:** all of the automated exit criteria pass. Live criteria are added to the register as **PENDING**, never marked done.

---

## Phase 1: Reliable Autonomy (finish Stage 4)

> **Status (2026-11-30): implemented on `dev/phase-1` and security reviewed (all findings fixed). P1.8's micro-task path is DEFERRED: the live model calls single tools directly and the `agent` tool forbids one-step plans, so there is no structured single-call request to route. See `JARVIS_PHASE_1_COMPLETION_REPORT.md`.**

Goal: delegated and scheduled goals run unattended, safely, and survive restarts, with honest outcomes.

| ID | Task | Main files | Automated / integration exit | Pending for real-world | Effort |
|---|---|---|---|---|---|
| P1.1 | **Typed refusal (`[REFUSED]`)** from every gate (confirm, approval, module gates, policy). The worker fails the step and never loops on repair. Phase 0 only did this for central-policy refusals in the worker | `core/confirm.py`, `core/approval.py`, `core/policy.py`, `core/worker.py`, gated `actions/*` | A test per gate shows a refusal → step `failed` → goal cannot be COMPLETED | none | S–M |
| P1.2 | **Scheduler online:** one instance per process; `_fire` → `goal_runner.delegate`; fix `core/risk.py` `Scheduler.list`; `schedule` tool (LVL2) that respects the killswitch | `core/scheduler.py`, `core/risk.py`, `main.py`, new `actions/schedule.py` | e2e: scheduled goal fires → plan → worker → verified; restart while pending → fires once; killswitch blocks it | a scheduled goal on the real app | M |
| P1.3 | **Persistent approvals:** pending approvals come back after a restart. The args hash and the step are re-validated and a fresh HUD token is issued; the old token is never reused | `core/approval_queue.py`, `core/confirm.py`, `core/worker.py`, `ui.py` | e2e: park → restart → re-raise → approve → runs once; args changed → refused; expired → refused | approve after a real restart | M |
| P1.4 | **Provider resilience:** honour 429 `retry-after`; per-model fallback; circuit breaker state shared with the router; stop using model ids that were never verified | `core/providers/*`, `core/gemini.py` | Fake-adapter tests: 429 → backoff → fallback; breaker opens and closes | real quota and 503 behaviour; model-id check against the real models API | M |
| P1.5 | **Second provider ready** (Anthropic/OpenAI via env or keychain); judge ≠ executor enforced | `core/providers/runtime.py`, `config/providers.example.json` | Fake two-provider e2e: independent judge yields COMPLETED | `tests/live` with a real second key (paid, owner) | S |
| P1.6 | **Killswitch usable:** HUD button, global hotkey (window-scoped on macOS), authenticated dashboard endpoint; stops worker, scheduler **and** live tool dispatch | `core/killswitch.py`, `ui.py`, `dashboard/server.py`, `main.py`, `core/policy.py` | Tests: trigger → every dispatcher refuses; reset → resumes; dashboard endpoint needs auth | HUD button and hotkey on the Mac | S–M |
| P1.7 | **Prompt-injection baseline:** tool output from web, email, CRM and files is wrapped as untrusted; within a turn that ingested untrusted content, the policy escalates LVL2 writes and outbound sends to ASK | `core/policy.py`, `actions/web_search.py`, `research.py`, `browser_control.py`, `email_manager.py`, `file_processor.py` | Injection corpus tests: an injected "send/delete/pay" never runs without the HUD | real web page with a planted instruction | M |
| P1.8 | **Micro-task path + ResourceGate** wired into the worker (RAM-aware concurrency on 8 GB) | `core/microtask.py`, `core/resource_gate.py`, `core/worker.py`, `main.py` | e2e: a simple request skips the planner; memory pressure → concurrency drops | latency and RSS on the Mac | M |
| P1.9 | **Durable notifications:** finished, failed and awaiting approvals reach the HUD and dashboard | `core/notify.py`, `main.py`, `dashboard/server.py` | e2e: background goal ends → notification persisted → delivered once | seen on the HUD and phone | S |
| P1.10 | **Worker verify honesty:** an unknown verify kind counts as unverified, not ok | `core/worker.py` | test | none | S |

**Phase 1 exit (automated):** a scheduled goal and a delegated goal each complete with verified evidence in e2e, survive a simulated restart, refuse honestly, and stop on the killswitch. Full suite green. Reviews clean.

## Phase 2: Tool Quality and Honesty

Goal: every tool is tested, and no tool reports success without checking.

| ID | Task | Exit | Pending real-world | Effort |
|---|---|---|---|---|
| P2.1 | **Tool contract suite:** every one of the 61 actions and 11 inline tools gets argument validation, a failure message, a policy classification, and a "success means checked" rule (parametrised over the registry) | Contract test covers 100% of registered tools | — | M |
| P2.2 | Fix broken and misleading tools: `weather_report` (real data via `core/grounded` or removed), `youtube_video` (current transcript API, pinned), `send_message` on mac (real path, or reports "typed, not verified"), `dev_agent` VS Code launch, OS default from `platform.system()` | per-tool tests | real send, transcript and weather calls | M |
| P2.3 | `computer_control.screen_click`: Retina scaling from pixels to logical coordinates | math tests with fake screenshots | real click accuracy | S |
| P2.4 | Tests for tools that have none (computer_control, computer_settings, open_app, file_processor, reminder, video_player, wait_for, flight_finder, credential, web_search, game_updater) | mocked tests; no real OS effects | — | M |
| P2.5 | Requirements hygiene: remove unused dependencies, pin the fragile ones, **remove runtime `pip install`** (supply-chain risk) | `pip check`; import smoke; smaller install | clean install on the Mac | S |
| P2.6 | Setup overlay: wire or remove the unused LLM-provider fields | UI static test | visual check | S |
| P2.7 | Remaining unescaped interpolation audit for AppleScript, PowerShell and shell across `actions/` (generalises the Phase 0 R1 fix) | Lint-style test that bans f-string splicing into `osascript -e` and `shell=True` with model input | — | S |

**Phase 2 exit:** the contract suite is green for every tool, the no-silent-success rule is enforced, the dependency set is clean, and reviews are clean.

## Phase 3: Platform Health, Security Debt and Performance

Goal: maintainable, observable, efficient on an 8 GB M1, with the open security debt from Phase 0 closed.

| ID | Task | Exit | Pending | Effort |
|---|---|---|---|---|
| P3.1 | Store the API key in the **macOS keychain**; the setup screen writes to the keychain; the plaintext `api_keys.json` is migrated and then removed (the owner confirms before removal) | Tests with a fake keyring | real keychain prompt | M |
| P3.2 | Dashboard: first-message WebSocket auth, single-use download tickets (no tokens in URLs), remove AES-CBC or move it to GCM, Host allow-list | Security tests | phone over LAN/Tailscale | M |
| P3.3 | **Split `main.py` / `ui.py`** into modules (session/audio, dispatch, monitors, wiring; UI panels). Tests come first; behaviour and CRLF preserved | Full suite unchanged; the harness now imports modules instead of using ast extraction | full app smoke | L |
| P3.4 | Observability: replace `print` with structured logging; per-turn latency and RSS metrics; a `--selftest` headless startup command (the automated version of the C1 smoke) | `--selftest` runs in CI | metrics recorded on the Mac | M |
| P3.5 | CI: macOS runner, Python 3.14, PyQt offscreen tests, fastapi | CI green | — | S |
| P3.6 | Remove dead code (`core/stt.py`, `tts.py`, `llm_client.py`, `installer.py`, `.bak` HTML) or move it to `experimental/` | Import smoke | — | S |
| P3.7 | Memory: backfill vectors, mid-session refresh, provider-neutral embedding interface | Recall tests with fake embeddings | real recall quality | M |
| P3.8 | Route the planner and repair through the `ProviderRouter` by default (after P1.4/P1.5) | e2e with fake providers | real failover | S |
| P3.9 | Periodic reflection via the scheduler | test | — | S |

**Phase 3 exit:** `main.py` is split, CI runs on macOS, `--selftest` passes, the open Phase 0 security items are closed, and no performance regression shows in the RSS and latency budgets (measured offscreen).

## Phase 4: Business Manager and Orchestration (Stage 5 core, local only)

Goal: the owner delegates business goals to role-based agents that act inside policy, with no external accounts yet.

**Status (2026-11-30):** P4.2–P4.5 IMPLEMENTED and tested on `dev/phase-4` (see `JARVIS_PHASE_4_COMPLETION_REPORT.md`); P4.1 not done (no migration needed yet); live checks pending (V4-xx).

| ID | Task | Exit | Pending | Effort |
|---|---|---|---|---|
| P4.1 | Instance-based CRM and finance stores (B0-6 prerequisite) | Migration tests; old data preserved | migration of the real data (backup first) | M |
| P4.2 | Agent role registry: roles as database records with tool allow-lists, enforced **through `core/policy`** | A role cannot call tools outside its list (e2e) | — | M |
| P4.3 | Mode selector (personal / workspace / business) with a Live reconnect and the tool set swapped per mode | e2e on the tool set per mode | voice mode switch | M |
| P4.4 | Business Manager B1-B5: workspace store, KPI engine, policy gateway (thresholds, LVL3 declared categories), 3 roles, scheduled reports via the P1.2 scheduler | e2e: a scheduled KPI report with verified numbers; over-threshold actions park for the HUD | real reports reviewed by the owner | L |
| P4.5 | One-Man-Army orchestrator: goal trees, sub-agent delegation, per-node verification (built on the goal runner) | e2e: tree with a failing leaf → honest parent status | real multi-hour goal | L |

**Owner decisions are required before Phase 4 starts** (see below).

## Phase 5: External Reach and Release Preparation

**Status (2026-11-30):** P5.1 (Gmail and Calendar only; social media deferred), P5.3 and P5.5 IMPLEMENTED on `dev/phase-5`. P5.2 is a design only, with phone approval BLOCKED. P5.4 offline fallback is IMPLEMENTED, with the recognizer not wired. Live checks are pending (V5-xx). See `JARVIS_PHASE_5_COMPLETION_REPORT.md`.

| ID | Task | Exit | Pending | Effort |
|---|---|---|---|---|
| P5.1 | Real connectors with official APIs only: Gmail/Google Calendar first, then social media in sandbox mode. Publishing and sending are always LVL3. Connector status is tagged | Contract tests against recorded fixtures; policy tests | real OAuth and accounts | L |
| P5.2 | **Remote approval design** for the phone, needed for Android: device-bound keypair, per-approval signature, **plus** explicit owner policy for which categories may be approved remotely. This deliberately changes the Phase 0 HUD-only rule, so it needs owner approval and a security review | Design doc + tests; HUD-only remains the default | real phone approval | M |
| P5.3 | Android Flutter client (uses the P3.2 dashboard API) | Widget and API tests | real device | L |
| P5.4 | Offline voice fallback (whisper.cpp / local TTS), measured on M1 8 GB; disk-constrained (whether to download a model is an owner decision) | RTF and RSS benchmarks offscreen with sample audio | real mic and speaker quality | L |
| P5.5 | Release preparation: packaging (venv/app bundle), install guide, upgrade/migration notes, privacy notes, rollback plan | Packaging builds; docs reviewed | install on a clean user account | M |

---

## Final stage (after Phase 5): Real-World Validation → Fix → Verify → Release

1. Freeze the feature work. Merge order and integration review across all phase branches happen only with owner approval.
2. Run every **PENDING** item in `JARVIS_VALIDATION_REGISTER.md` on the owner's Mac. This includes the Phase 0 checks, using the step lists in each phase report.
3. Log every failure as a bug, then fix → automated regression → re-verify live.
4. Release when every critical acceptance criterion is real-world-verified.

## Dependencies

```
P0 (done, code level)
 └► P1.1 refusal ─► P1.2 scheduler ─► P1.9 notify, P3.9 reflection, P4.4 reports
    P1.3 approvals persist ─► P5.2 remote approval ─► P5.3 Android
    P1.4 resilience + P1.5 second provider ─► P3.8 router default
    P1.7 injection guard ─► P5.1 connectors (untrusted inbound mail/social)
 P2.1 contract suite ─► P3.3 main/ui split (refactor needs tests)
 P3.2 dashboard auth ─► P5.3 Android
 P4.1 stores ─► P4.2 roles ─► P4.3 modes ─► P4.4 business ─► P4.5 orchestrator
```

## Risks and constraints

| Risk | Mitigation |
|---|---|
| 8 GB RAM: local models and concurrent agents | ResourceGate (P1.8), RSS budget per phase, offline voice only after benchmarks |
| Disk about 96% full | No model downloads without approval; dead-code and dependency cleanup (P2.5, P3.6) |
| Real-world bugs pile up because live testing is deferred | Offscreen real-app smoke at each phase checkpoint (no key; fake key in a scratch copy); `--selftest` (P3.4) |
| Paid APIs (second provider, connectors) | Fakes and recorded fixtures during development; live runs only in the final stage with the owner's budget |
| Large refactor (P3.3) breaking behaviour | Contract suite first (P2.1); the refactor moves code without changing it |
| Remote approval weakens the Phase 0 guarantee | P5.2 is design-first, owner-approved, HUD-only by default |

## Owner decisions (defaults used until told otherwise)

1. **Platform:** default is **macOS-first**. Windows code is kept but not extended or tested.
2. **Second provider (paid):** the code is built now; the live check is deferred to the final stage. Which vendor and what budget?
3. **Dashboard remote access:** default is local-only + opt-in TLS. LAN or Tailscale?
4. **Phase 4 scope:** what businesses and workflows should Business Manager cover first?
5. **Remote approvals from the phone (P5.2):** allowed at all? For which categories?
6. **Offline voice (P5.4):** allowed to download about 150–500 MB of models?
7. **Merge policy:** when phase branches go into `main`. Is the test deletion in `38fa749` on `main` intentional?
