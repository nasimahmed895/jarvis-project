# JARVIS Phase 5: Integration Plan

How each external integration connects, what it may do, how it fails, and how the owner validates it for real. Nothing here has been run against a real account or device yet.

## 1. Google (Gmail and Calendar)

### Architecture
```
actions/gmail.py, actions/google_calendar.py          (tools; central policy runs first)
        │  provider interface (core/connectors/base.py)
        ├── SandboxMail / SandboxCalendar      local JSON, never the network
        └── GmailProvider / GoogleCalendarProvider
                │  HTTPS REST (requests), 20 s timeout, ids validated as path segments
                └── TokenManager (core/connectors/oauth.py)
                        refresh token  -> macOS Keychain only (never a file)
                        access token   -> memory only
```
`memory/connectors.json` picks the provider per capability (`none` by default).

### Scopes (requested per capability; granted scopes enforced before any request)
| Capability | Scope | Enabled by |
|---|---|---|
| Read mail | `gmail.readonly` | `--mail read` |
| Drafts and send | `gmail.compose` | `--mail drafts` |
| Read calendar | `calendar.readonly` | `--calendar read` |
| Write events | `calendar.events` | `--calendar write` |

The full-access `https://mail.google.com/` scope is never requested (a test pins this).

### Approval matrix
| Action | Level | Gate |
|---|---|---|
| gmail status/list/search/read | 1 | none; output wrapped as UNTRUSTED and taints the context |
| gmail draft | 2 | central policy; ASK while tainted |
| gmail send | 3 | HUD shows the draft fetched as a raw message: every address header (incl. Bcc and Reply-To) and the whole body. The send re-checks the raw-message sha256. Drafts with attachments or HTML parts are refused |
| calendar status/list/free_slots | 1 | none (list and update output are untrusted) |
| calendar create/update | 3 | HUD shows the event, including the full description (update: current → new). Attendees are refused while tainted, because guests see the event even though no email is sent |
| unknown action | 3 | fail closed |

No built-in role can draft or send mail. Roles may list calendars and propose slots.

### Failure behaviour
- Not connected → the tool says so (typed failure, so a goal step fails and does not report success).
- Token revoked or expired → "reconnect" message.
- Network → typed failure.
- 4xx/5xx → status code plus Google's message (first 100 chars). Tokens never appear in errors or URLs.

### Owner setup (real)
1. Google Cloud Console: create a project and enable the Gmail API and/or Calendar API. Configure the OAuth consent screen (External, test user = yourself) and create an OAuth client of type **Desktop app**. Download its JSON.
2. `python3 scripts/connect_google.py --client <file> --mail read --calendar read`
3. Optional: rerun with `--mail drafts` and/or `--calendar write`.
4. `python3 scripts/connect_google.py --status` to check; `--revoke` to disconnect.
5. To try without an account: `python3 scripts/connect_google.py --sandbox`.

### Real validation (register V5-01..V5-04)
| ID | Check |
|---|---|
| V5-01 | Connect with read scopes. `gmail list`/`read` show real mail. The token is in the Keychain (Keychain Access → "jarvis-assistant"), and `config/` has no new file |
| V5-02 | `--mail drafts`: create a draft (visible in Gmail Drafts), send it to yourself after HUD approval, and check it arrives. Edit the draft in Gmail between approval display and accept, then check the send is refused |
| V5-03 | Calendar: list, `free_slots` match the real busy times, create and update on a test calendar after approval; an attendee receives NO email |
| V5-04 | `--revoke`: access disappears at myaccount.google.com/permissions; tools report not connected |

## 2. Android companion
- **Transport:** existing dashboard (FastAPI). Remote is TLS-only; the app refuses `http://` except loopback and the emulator.
- **Auth:** one-time Remote Control key → `POST /login` → bearer token (12 h, revocable) stored with `flutter_secure_storage`.
- **Capabilities:** status, metrics, tasks, task detail, activity feed (history polling every 10 s), text command, emergency stop (confirm dialog), logout, revoke all devices.
- **Not included:** approving actions (BLOCKED, see the mobile approval design), push notifications, WebSocket feed, self-signed certificate trust.
- **Real validation:**
  - V5-05: install the debug APK on the phone, log in over TLS, see live task progress, send a command, trigger the emergency stop and check the HUD shows it.
  - V5-06: "revoke all devices" logs the phone out.

## 3. Offline voice
- **Trigger:** after 3 consecutive network failures of the Live connection, offline mode starts. It is left on the next successful session.
- **Modes** (`memory/voice_offline.json`):
  - `off`;
  - `tts` (default: speak the outage notice once, with macOS `say`);
  - `full` (adds whisper.cpp speech recognition once the owner installs it). The STT recognizer is implemented but not yet wired to the live microphone loop.
- **Offline intents:** emergency stop, time and status are implemented and tested. They are **not wired to an offline microphone listener yet**, so the spoken notice does not promise a voice stop; use the HUD STOP ALL button or Ctrl+Shift+K.
- **Real validation:**
  - V5-07: turn off Wi-Fi during a session; the notice is spoken once; turn it back on; "Cloud voice is back" appears.
  - V5-08: re-run `scripts/bench_offline_voice.py` in a normal login session. This session measured `say` with a fixed 6–12 s delay at 5–9% CPU, which looks like the sandbox, not synthesis cost.
  - V5-09: if the owner installs whisper.cpp plus a model, record STT RTF, peak RSS and WER with the same script.

## 4. Release tooling
See `JARVIS_PHASE_5_RELEASE_CHECKLIST.md`.
