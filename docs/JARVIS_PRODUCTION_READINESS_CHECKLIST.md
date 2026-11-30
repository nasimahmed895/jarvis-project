# JARVIS Production Readiness Checklist (after Phase 0)

`[x]` = verified with evidence (test or observed run) · `[~]` = implemented, verified in code only · `[ ]` = not done / blocked

## Build and tests
- [x] Full suite green: 1562 passed, 13 skipped (9 live opt-in + 4 legacy), 0 failed. Command: `python3 -m pytest -q`
- [x] No regressions against the baseline (1355 passed); +207 tests
- [x] `main.py` keeps CRLF line endings (test)
- [ ] CI covers only 3.11/3.12 with a 5-package subset; Python 3.14 (this Mac) is not in CI

## Startup (C5)
- [x] App launches to the UI with no key and waits at setup (R1)
- [x] Backend init, dashboard, guard and invalid-key path observed live (R2-R4)
- [x] All 61 action modules load (R4)
- [x] Missing or invalid key gives a specific message, no retry loop, and no key ever printed (0 leaks)
- [x] Partial startup is reported as "Started with N subsystem problem(s)"
- [~] Clean shutdown stops PTT, MCP and the goal sweep (unit tested; not observed with a GUI close)
- [ ] Voice round trip with the real key (owner)
- [ ] PortAudio "Audio Hardware Not Running" seen once offscreen; needs a real-session check

## Push-to-talk (C5)
- [x] Repeated start/stop: no duplicate poller (a test that fails on the old code)
- [~] macOS restore installs the window chord (static test). Live: owner

## Goal engine (C6)
- [x] One runner per process; single-flight reconcile; shutdown and restart (14 tests)
- [ ] Observed across a real reconnect (owner)

## Dashboard (C2)
- [x] Loopback only by default (observed `127.0.0.1:8000`); remote is opt-in and TLS-only
- [x] Unauthenticated → 401 (observed); expired, revoked and logged-out tokens → 401 (tests)
- [x] Rate limits on all login routes; body cap; chunked body → 411 (observed)
- [ ] Token in the WebSocket query string; AES-CBC layer kept for client compatibility
- [ ] Remote mode not exercised from a phone over the LAN/Tailscale

## Approval (C3/C4)
- [x] Central policy in front of every live and worker handler (tests on the real dispatcher code)
- [x] Deny unknown; ASK external and LVL3; grants bound to args, single use, with expiry; fail closed; audit log
- [x] A simulated click or keystroke cannot approve; a human click still works (QTest on the real banner)
- [~] macOS click provenance: PID attribution observed on a created CGEvent, but not on a delivered click
- [ ] Owner HUD procedure (matrix steps 5-6)

## Security hygiene
- [x] Independent security review: every critical, high and medium finding fixed
- [ ] `config/api_keys.json` still plaintext (move to the keychain)
- [ ] No defence against prompt injection
- [ ] Approvals do not survive a restart (fail closed by design)

**Verdict: NOT production-ready.** Code-level Phase 0 work is done, but the owner's live checks (voice, HUD approval, PTT, reconnect, shutdown) have not been run.
