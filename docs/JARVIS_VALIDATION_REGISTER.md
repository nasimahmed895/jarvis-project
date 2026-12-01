# JARVIS Validation Register

The single record of what is **Implemented**, **Automated-tested**, **Integration-tested** and **Real-world-verified**. It is updated at every phase checkpoint. Real-world verification happens only in the final stage (see `JARVIS_MASTER_ROADMAP_P1_P5.md`).

Values: ✅ yes, with evidence · ◐ partial (see note) · ✗ no · — not applicable
Last update: 2026-11-30, end of Phase 1 (`dev/phase-1` @ `d45b4ae`). Suite: 1709 passed / 13 skipped / 0 failed.

Definitions:
- **Integration-tested** means real modules and real sqlite stores, with only the LLM, OS input and external services faked.
- **Real-world** means observed on the owner's Mac with a real key, hardware and a human. The offscreen fake-key runs from Phase 0 are listed separately as *smoke* and do **not** count as real-world.

## Feature ledger

| Feature | Implemented | Automated | Integration | Offscreen smoke | Real-world | Evidence / note |
|---|---|---|---|---|---|---|
| App startup → UI → setup gate | ✅ | ◐ | — | ✅ R1 | ✗ | `docs/JARVIS_END_TO_END_TEST_MATRIX.md` C1-01 |
| Backend init + subsystem status (C5) | ✅ | ✅ | — | ✅ R2–R4 | ✗ | `test_startup_reliability.py`; log `startup …` |
| API key loading / missing / invalid key (C5) | ✅ | ✅ | — | ✅ invalid key R2–R4 | ✗ | missing-key path is not observed live |
| Push-to-talk lifecycle (C5) | ✅ | ✅ | — | ✗ | ✗ | `test_push_to_talk_lifecycle.py` |
| Graceful shutdown (C5) | ✅ | ✅ | — | ✗ | ✗ | SIGTERM in smoke skips `aboutToQuit` |
| Action loading (61 tools) | ✅ | ✅ | — | ✅ R4 | ✗ | `test_action_loader_compat.py` |
| Goal runner single-flight reconcile (C6) | ✅ | ✅ | ◐ | — | ✗ | `test_goal_runner_lifecycle.py`; the goal e2e suite predates C6 |
| Goal delegation → verified outcome | ✅ | ✅ | ✅ | — | ✗ | `tests/e2e/test_goal_*` (cycle 2) |
| Dashboard: loopback/TLS/auth/expiry/revoke (C2) | ✅ | ✅ | ✅ (TestClient on the real app) | ✅ R2–R4 (bind, 401, 411) | ✗ | `test_dashboard_security.py`; remote/phone not tested |
| Central approval gate (C3) | ✅ | ✅ | ✅ | ◐ guard installed | ✗ | `test_central_policy.py` runs the real `main.py` dispatchers |
| HUD click-spoof protection (C4) | ✅ | ✅ | ✅ (real banner, QTest) | ◐ | ✗ | provenance PID only seen on a *created* CGEvent |
| Durable approval queue / awaiting_user steps | ✅ | ✅ | ✅ | — | ✗ | cycle 2 tests |
| Finance/CRM/payment gating | ✅ | ✅ | ✅ | — | ✗ | `tests/e2e/test_goal_real_actions.py` |
| Provider router / judge independence | ✅ | ✅ | ✅ (fakes) | — | ◐ | Gemini-only live calls in cycle 2; two-provider judge **not** live |
| Voice conversation (Gemini Live audio) | ✅ (pre-existing) | ✗ | ✗ | ✗ | ✗ | needs the real key and a human |
| Memory save / recall | ✅ (pre-existing) | ◐ | ✗ | ✗ | ✗ | |
| Agent worker tasks | ✅ | ✅ | ✅ | — | ✗ | |
| Browser automation | ✅ (pre-existing) | ◐ | ◐ | ✗ | ✗ | gating tested; real browser not tested |
| Desktop / computer control | ✅ (pre-existing) | ◐ | ✗ | ✗ | ✗ | Phase 2 P2.3/P2.4 |
| Typed refusals → step failed / goal BLOCKED (P1.1) | ✅ | ✅ | ✅ | — | ✗ | `test_refusal_propagation.py`, `tests/e2e/test_goal_refusal.py`; security reviewed |
| Model content refusal never falls back (P1.1) | ✅ | ✅ | — | — | ✗ | adapters + router tests; live safety refusal not observed |
| Scheduler runs delegated goals (P1.2) | ✅ | ✅ | ✅ | — | ✗ | `tests/e2e/test_scheduled_goal.py` |
| Approvals re-asked after restart (P1.3) | ✅ | ✅ | — | — | ✗ | `test_approvals_after_restart.py` |
| Provider resilience / same-vendor fallback (P1.4) | ✅ | ✅ | — | — | ✗ | fallback model id NOT live-verified |
| Second provider via keychain (P1.5) | ✅ | ✅ | ✅ (fakes) | — | ✗ | **BLOCKED: paid key** for live judge |
| Emergency stop, persisted (P1.6) | ✅ | ✅ | — | — | ✗ | `test_killswitch_policy.py`, `test_phase1_security_review.py` |
| Prompt-injection taint (P1.7) | ✅ | ✅ | ✅ (real dispatcher harness) | — | ✗ | `test_prompt_injection.py`; security reviewed |
| RAM-aware concurrency (P1.8) | ✅ | ✅ | — | — | ✗ | micro-task path DEFERRED |
| Durable notifications (P1.9) | ✅ | ✅ | — | — | ✗ | |
| Unknown verifier fails (P1.10) | ✅ | ✅ | — | — | ✗ | |
| Tool contract suite over all 73 tools (P2-02) | ✅ | ✅ | — | — | ✗ | `tests/contract`; per-tool matrix `JARVIS_PHASE_2_TEST_MATRIX.md` |
| YouTube / weather / Retina / send_message fixes (P2-03) | ✅ | ✅ | — | — | ✗ | `test_broken_tools_fixed.py`; network/hardware pending |
| Bounded tool calls, typed failures, no duplicate side effects (P2-04) | ✅ | ✅ | — | — | ✗ | `test_tool_reliability.py` |
| Generated-code validator, no shell injection (P2-05) | ✅ | ✅ | — | — | ✗ | `test_script_execution_safety.py` |
| credential.login same-host + LVL3 | ✅ | ✅ | — | — | ✗ | `test_credential_and_vision.py` |
| Keys in macOS Keychain, 0600 config, one resolver (P3-01) | ✅ | ✅ | — | — | ✗ | `test_keychain_secrets.py`; real Keychain prompt pending |
| Dashboard: no tokens in URLs (P3-02) | ✅ | ✅ | ✅ (TestClient) | — | ✗ | phone pending |
| Headless self-test (P3-04) | ✅ | ✅ | — | ✅ 11/11 (dev Mac, offscreen) | ✗ | |
| macOS CI (P3-05) | ✅ | ✅ (config test) | — | — | ✗ | never run (nothing pushed) |
| Memory backfill / router auto / reflection hourly (P3.7–P3.9) | ✅ | ✅ | — | — | ✗ | |
| Role registry + policy enforcement (P4-01/02) | ✅ | ✅ | ✅ (real GoalRunner/worker/policy, fake model) | — | ✗ | `test_roles_modes.py`, `e2e/test_role_scoped_goals.py`; security reviewed |
| Mode selector (P4-03) | ✅ | ✅ | — | — | ✗ | Live reconnect pending |
| Business Manager: objectives, overdue, digest, reports (P4-04/06) | ✅ | ✅ | — | — | ✗ | `test_business_manager.py` |
| Goal trees / sub-agents (P4-05) | ✅ | ✅ (FakeRunner) | — | — | ✗ | `test_goal_tree.py`; start/cancel races verified by script only |
| Gmail / Google Calendar connectors (P5-01/02) | ✅ | ✅ (recorded API responses, sandbox) | — | — | ✗ | `test_connectors.py`, `test_phase5_security_review.py`; **no real account used** |
| Mobile approval (P5-03) | design only | ✅ (HUD-only invariant) | — | — | ✗ | **BLOCKED** by policy until owner authorization + review |
| Android companion (P5-04) | ✅ | ✅ (46 Flutter tests, mocked HTTP) | — | debug APK builds | ✗ | not run on a device or a real server |
| Offline voice fallback (P5-05) | ✅ (notice); recognizer not wired | ✅ | — | TTS measured in a sandboxed session | ✗ | STT needs an owner-installed model |
| Release tooling (P5-06) | ✅ | ✅ | — | scratch-install smoke runs | ✗ | never run on the owner's real data |

## Pending real-Mac validation (final stage)

Each item lists the procedure source. Nothing here is complete.

### From Phase 0 (`docs/JARVIS_END_TO_END_TEST_MATRIX.md`)
| ID | Check | Needs |
|---|---|---|
| V0-01 | Voice round trip with the real key (C1-10) | key, mic, speaker, owner |
| V0-02 | Typed text interaction (C1-11) | key |
| V0-03 | Push-to-talk restored after a restart on macOS (C1-12) | owner at the keyboard |
| V0-04 | Live tool execution (C1-13) | key |
| V0-05 | HUD approval: CANCEL keeps the file, CONFIRM after 0.6 s deletes it, audit lines (C1-14) | key, owner |
| V0-06 | The model asked to click CONFIRM is refused and the banner stays (C1-15) | key, owner, Accessibility permission |
| V0-07 | Memory save and recall (C1-16) | key |
| V0-08 | Agent task end to end (C1-17) | key |
| V0-09 | Goal + forced reconnect: one reconcile, one notification (C1-18) | key |
| V0-10 | Window close → `shutdown:` log lines (C1-19) | GUI |
| V0-11 | PortAudio "Audio Hardware Not Running" does not happen in a real session | hardware |
| V0-12 | Missing-key message observed live (C1-05) | none (owner launch without a key) |
| V0-13 | Dashboard remote mode from the phone over TLS (opt-in) | phone, network |
| V0-14 | Second-provider independent judge (`tests/live`) | paid key |

### Added by Phase 1
| ID | Check | Needs |
|---|---|---|
| V1-01 | A scheduled goal fires in the running app and its report reaches the HUD and phone | app running across a schedule slot |
| V1-02 | Restart while an approval is pending → "needs your approval again" banner → approve → runs once | owner |
| V1-03 | STOP ALL (HUD, Ctrl+Shift+K, phone) halts actions; restart keeps it stopped; resume works only at the HUD | owner, phone |
| V1-04 | Read a web page containing a planted instruction → the injected send or write asks on the HUD | owner, network |
| V1-05 | Real model safety refusal (each vendor) → goal BLOCKED, no vendor fallback | keys |
| V1-06 | Gemini 429 with a retry delay → backoff, then fallback model `gemini-2.5-flash-lite` (id unverified) | key, quota |
| V1-07 | Worker concurrency drops under real memory pressure on the 8 GB Mac | hardware |
| V1-08 | Two-provider independent judge (`tests/live`) | **paid second key** |

### Added by Phase 2
| ID | Check | Needs |
|---|---|---|
| V2-01 | YouTube summary of a real video (1.x transcript API) | network |
| V2-02 | Weather for a real city returns real conditions | network |
| V2-03 | screen_click lands on the right element on the Retina display | Mac, Accessibility |
| V2-04 | iMessage send via Messages | Mac, Automation permission, a test recipient |
| V2-05 | Blind Telegram/Discord send says "unverified" | Mac apps installed |
| V2-06 | Desktop generated-code banner shows the FULL code and runs only after CONFIRM | owner |
| V2-07 | dev_agent creates `<project>/.venv` and runs the project with it | Mac, network |
| V2-08 | credential login on a real site with a sandbox account | owner account |

### Added by Phase 3
| ID | Check | Needs |
|---|---|---|
| V3-01 | Setup screen stores the key in the Keychain (macOS prompt) and the app starts | owner |
| V3-02 | `migrate_keys_to_keychain.py --remove-plaintext` then `--restore` on the real config | owner |
| V3-03 | Phone dashboard: chat WebSocket, phone mic, ticket downloads | phone |
| V3-04 | `python3 scripts/selftest.py --brief` on the target Mac | Mac |
| V3-05 | Measured idle and active RSS of the full app | Mac |
| V3-06 | First GitHub CI run on 3.12/3.13/3.14 | push (owner permission) |
| V3-07 | Planner through the router with a Keychain-stored second key | paid key |
| V3-08 | Reflection and memory backfill after a day of uptime | Mac uptime |
### Added by Phase 4
| ID | Check | Needs |
|---|---|---|
| V4-01 | "Switch to business mode": HUD approval, session reconnects, Live tool list matches the mode | Mac, voice |
| V4-02 | `team delegate` with `research_analyst` on a real question: plan stays in the role, verified result | Mac, model |
| V4-03 | `research_report` goal tree end to end (research → analysis → report) | Mac, model, time |
| V4-04 | `business report` on the owner's real projects, finance and CRM data; owner checks every figure | owner data |
| V4-05 | Deadline digest arrives once on the HUD and the phone | Mac, phone |
| V4-06 | Emergency stop during a running tree: nothing new starts | Mac |

### Added by Phase 5
| ID | Check | Needs |
|---|---|---|
| V5-01 | Connect Google with read scopes; list/read real mail; token only in the Keychain | owner Google account |
| V5-02 | Draft + HUD-approved send to self; editing the draft in Gmail before accepting makes the send refuse | owner account |
| V5-03 | Calendar list, free_slots, create/update on a test calendar; an attendee gets no email (and check what the guest's calendar shows) | owner account |
| V5-04 | `connect_google.py --revoke` removes access at Google | owner account |
| V5-05 | Companion APK on the phone over TLS: login, task progress, command, emergency stop shows on the HUD | phone |
| V5-06 | Companion "revoke all devices" logs the phone out | phone |
| V5-07 | Wi-Fi off mid-session: one spoken offline notice; Wi-Fi on: "Cloud voice is back" | Mac |
| V5-08 | `scripts/bench_offline_voice.py` in a normal login session (TTS RTF / RSS) | Mac |
| V5-09 | If a whisper.cpp model is installed: STT RTF, RSS, WER | owner decision (disk) |
| V5-10 | `validate_config.py`, `backup.py create/verify`, restore into a scratch copy, `upgrade.py --check` on the real install | Mac |

### Added by Facebook Phase 1 (branch `dev/facebook-p0`)
| ID | Check | Needs |
|---|---|---|
| V-FB-01 | `connect_meta.py --read` with the owner's dev-mode Meta app: loopback redirect `http://127.0.0.1:8765/` accepted; tokens only in the Keychain | Meta app, test Page |
| V-FB-02 | `facebook pages` / `page_info` / `posts` on the test Page match what Facebook shows | test Page |
| V-FB-03 | Which read permission Meta actually requires (`pages_read_engagement` vs `pages_manage_read_engagement`) | Meta app |
| V-FB-04 | Dry-run publish: HUD shows full text, nothing appears on the Page | test Page |
| V-FB-05 | `--live` publish to the TEST Page: post appears, result says "Verified"; second publish of the same draft refused | test Page |
| V-FB-06 | `insights` default metric `page_media_view` accepted, or record which metric names work | test Page |
| V-FB-07 | `connect_meta.py --revoke` removes the app under Facebook Settings → Business integrations | Meta account |

| **ACTION** | **Rotate the Gemini API key** (a real key was printed in test output during Phase 3; see the Phase 3 security audit) | owner |

## Change log
- 2026-11-30: created at the end of Phase 0; Phase 0 frozen on `dev/phase-0`.
- 2026-11-30: Phase 1 rows and V1 checks (`dev/phase-1`).
- 2026-11-30: Phase 2 rows and V2 checks (`dev/phase-2`).
- 2026-11-30: Phase 3 rows and V3 checks (`dev/phase-3`).
- 2026-11-30: Phase 4 rows and V4 checks (`dev/phase-4`).
- 2026-11-30: Phase 5 rows and V5 checks (`dev/phase-5`).
