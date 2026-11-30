# JARVIS Phase 5: External Reach and Release (Master Plan)

Branch `dev/phase-5` (from `dev/phase-4`). Not merged, not pushed. Goal: extend JARVIS beyond the Mac without weakening the Phase 0–4 security model. Every external capability is either off by default, or read-only by default with each write approved on the HUD.

| ID | Task | Implementation | Key guarantees |
|---|---|---|---|
| P5-01 | Gmail | `core/connectors/` (base, sandbox, google, oauth), `actions/gmail.py`, `scripts/connect_google.py` | Provider abstraction; installed-app OAuth (PKCE, loopback, owner's own client); refresh token in Keychain only; minimal scopes, read first; drafts need the compose scope; **send is LVL3, bound to the full raw message (all headers, whole body) shown on the HUD; drafts with attachments or HTML are refused**; mail content is untrusted (taint); default not connected |
| P5-02 | Google Calendar | same layer, `actions/google_calendar.py` | Read and proposals are LVL1 and write nothing; create and update are LVL3 with a before/after view and the full description; invitations are never emailed (`sendUpdates=none`), but guests still see the event, so attendees are refused while the context is tainted |
| P5-03 | Mobile approval architecture | `docs/JARVIS_PHASE_5_MOBILE_APPROVAL_DESIGN.md` | **Design only. Production phone approval BLOCKED.** HUD-only pinned by `test_mobile_approval_blocked.py` |
| P5-04 | Android companion | `mobile/jarvis_companion` (Flutter) | Uses the existing dashboard API only; TLS except loopback; no approve control; emergency stop with confirmation; no new server endpoint |
| P5-05 | Offline voice | `core/offline_voice.py`, `scripts/bench_offline_voice.py`, `main.py` hook | Cloud and offline paths separate; engines run as child processes, nothing loaded in-process; no download (model = owner decision); outage announced once. The offline recognizer and fixed intents (incl. emergency stop) are implemented and tested, but **not yet wired** to an offline microphone listener |
| P5-06 | Release engineering | `core/version.py`, `core/migrations.py`, `scripts/{validate_config,backup,upgrade,package_release,bump_version}.py`, `docs/JARVIS_USER_GUIDE.md` | Single version source; config validation without printing secrets; consistent SQLite backups that exclude secrets; restore with hash check and path-traversal refusal; upgrade dry run never runs git writes; source release from `git archive` only |

## Scope decisions
- **No real account is used.** All connector tests replay recorded API-shaped responses through a fake HTTP session. Status is IMPLEMENTED · UNIT TESTED; real OAuth and provider behaviour is PENDING (V5-01..V5-04).
- **Existing Mail.app / Calendar.app tools stay** (`email_manager`, `calendar_manager`). The new tools are separate, so the owner can choose.
- **Social media connectors (roadmap P5.1, second half) are deferred.** Gmail and Calendar come first, as the roadmap orders it. Social publishing needs per-platform sandbox accounts the owner must create.
- **No new dashboard endpoints.** The companion app adapts to the API as it is: key login, and history polling for the feed.
- **Offline STT is evaluated but not enabled.** whisper.cpp plus a ggml model is supported once the owner installs it. The model download (75–466 MB per the whisper.cpp README) is the owner's call on an 8 GB Mac with limited free disk.

## Intelligence roadmap
| Capability | Phase 5 contribution |
|---|---|
| Unified task management | Calendar `free_slots` proposals feed the planner; `google_calendar.list` is added to the project_manager and operations_assistant roles |
| Proactive briefings | Gmail and Calendar are readable by the briefing and roles once connected (LVL1, untrusted) |
| Event-driven coordination | Companion activity feed (history polling); offline/online voice transitions are logged events |
| Unified memory, deadline monitoring, multi-agent research | Unchanged from Phases 3–4 |
