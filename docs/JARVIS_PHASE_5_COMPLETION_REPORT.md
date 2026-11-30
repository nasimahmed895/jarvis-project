# JARVIS Phase 5 Completion Report: External Reach and Release

Branch `dev/phase-5` (from `dev/phase-4`). Not merged, not pushed.

Commits:
- `30ef075` connectors
- `9ab8c6f` offline voice
- `888afad` mobile
- `6b99d7d` release tooling
- `a656419` release checklist
- `aae273f` and `d18a1e6` review fixes

| ID | Task | Status | Evidence |
|---|---|---|---|
| P5-01 | Gmail | IMPLEMENTED · UNIT TESTED (recorded API-shaped responses + sandbox) · SECURITY REVIEWED · **real account NOT validated** | `test_connectors.py`, `test_phase5_security_review.py` |
| P5-02 | Google Calendar | IMPLEMENTED · UNIT TESTED · SECURITY REVIEWED · **real account NOT validated** | same |
| P5-03 | Mobile approval architecture | DESIGN ONLY (reviewed, revised). **Production phone approval BLOCKED** | `JARVIS_PHASE_5_MOBILE_APPROVAL_DESIGN.md`, `test_mobile_approval_blocked.py` |
| P5-04 | Android companion | IMPLEMENTED · UNIT/WIDGET TESTED (46, mocked HTTP) · debug APK builds · SECURITY REVIEWED · **not run on a device or real server** | `mobile/jarvis_companion` |
| P5-05 | Offline voice | IMPLEMENTED (outage detection + spoken notice) · UNIT TESTED · TTS measured. The offline recognizer and intents are implemented and tested but **NOT WIRED** to a microphone listener | `test_offline_voice.py`, `scripts/bench_offline_voice.py` |
| P5-06 | Release engineering | IMPLEMENTED · UNIT TESTED (89) · SECURITY REVIEWED · scratch-install smoke runs; **not run on the owner's real data** | `test_release_engineering.py`, `JARVIS_PHASE_5_RELEASE_CHECKLIST.md`, `JARVIS_USER_GUIDE.md` |

Deferred: social media connectors (roadmap P5.1, second half), the `.app` bundle, and push notifications for the companion.

## Security review
Independent review of the whole Phase 5 diff, including release tooling: **0 critical, 1 high, 4 medium, 8 low. All fixed**, each with a regression test or doc change.

| Finding | Fix |
|---|---|
| H1 the calendar HUD hid the description; "not emailed" implied guests would not see the event | Full description shown; truthful attendee label; attendees refused while tainted |
| M1 the Gmail send binding missed Bcc, attachments, HTML and text after 1200 chars | Fingerprint = sha256 of the full raw message; HUD shows every address header and the whole body; drafts with attachments or HTML refused. *Residual:* a tiny race between the last check and Gmail's send (no conditional send in the API) |
| M2 the offline notice promised a voice emergency stop that is not wired | Notice changed; docs say the recognizer is not wired |
| M3 restoring a crafted backup could weaken approval policy | HMAC-signed manifests (key in Keychain); security state excluded by default; restorable only with a valid signature and an explicit flag |
| M4 phone-approval design: summary display, content not signed, weak tainted check, optional attestation | Full content shown and its fingerprint signed; outbound actions HUD-only while tainted; attestation mandatory |
| L1–L8 | Invariant tests hardened (cannot pass vacuously); upgrade `--ref` validated; `--dest` chmod; case-insensitive checks; `memory/models/` refused on restore; loopback ignores forged requests; event fields single-line and untrusted; token network errors wrapped |

**Noted, out of scope (pre-existing):** `/api/command` lets an authenticated phone session send text into the attended session; the companion app exposes it. LVL3 actions still need the physical HUD, so this is not an approval bypass. Whether LVL2 actions from remote text should be treated as unattended is an **owner decision** for the final stage.

## Testing
Owner policy: targeted tests only, with no full suite or app launch unless asked.
- **Broad targeted run:** contract suite, all e2e, every phase security-review regression file, policy, killswitch, taint, Keychain, dashboard security, roles/modes, goal trees, business, all Phase 5 files, line endings, import smoke. Result: **686 passed, 22 skipped, 0 failed**.
- **Flutter:** `flutter analyze` clean, 46/46 tests pass, `flutter build apk --debug` succeeds (re-run by me, not only by the agent).
- **Lint:** clean on all Phase 5 files with `E9,F63,F7,F82,F401,F811,F841`. One pre-existing warning, `main.py:1005` from 2026-11-04, is untouched.

## Measurements (this Mac, M1 8 GB)
- **TTS with macOS `say`:** a 6.0 s sentence took 6.1–14.1 s to render to a file; child peak RSS was 12–17 MB. Even two words took 6–12 s, at only 5–9% CPU. That points to this session's sandbox, not to synthesis cost, so it must be re-measured in a normal login session (V5-08).
- **Offline STT:** not measured. No engine is installed, and downloading a model is the owner's decision.

## Pending real-world checks
V5-01..V5-10 in the validation register: Google account (connect, send-to-self, calendar, revoke), the phone (APK over TLS, revoke), the Wi-Fi-off drill, the TTS benchmark in a normal session, optional STT, and backup/restore/upgrade on the real install.

**Still open from Phase 3:** rotate the Gemini API key.

## Owner decisions needed
1. Phone approval: stays BLOCKED unless you authorize it in writing (design ready).
2. Offline speech recognition: download a whisper.cpp model? (75–466 MB.)
3. Treat remote dashboard commands as unattended for LVL2?
4. Merge order of `dev/phase-0` … `dev/phase-5` and the start of the final real-world validation stage.
