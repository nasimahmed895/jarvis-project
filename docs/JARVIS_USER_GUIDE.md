# JARVIS User Guide (macOS)

Version: see `core/version.py` (`python3 scripts/bump_version.py` prints it).
This guide covers installing, running, protecting and removing JARVIS on a Mac.
Every command is run from the JARVIS folder (the one containing `main.py`).

---

## 1. Install

Requirements: macOS, **Python 3.11, 3.12 or 3.13**, a microphone and speakers,
and a Gemini API key (free tier works) from <https://aistudio.google.com/app/apikey>.

```bash
git clone <your JARVIS repository URL> jarvis
cd jarvis
python3 setup.py
```

`setup.py` checks the Python version first (older than 3.11 stops; newer than
3.13 continues with a warning), installs `requirements.txt` for macOS only,
then installs the Playwright browsers (Chromium + Firefox). A failed browser
download is not fatal: only browser automation is affected and the command to
retry is printed.

Check the installation (no secret is ever printed):

```bash
python3 scripts/validate_config.py
```

It reports errors and warnings for: the shape and field types of
`config/api_keys.json`, its permissions (should be `0600`), which secret
**field names** are still stored in plain text, the Python version, and the
`config/` and `memory/` folders. Exit code 0 = no errors; add `--strict` to
also fail on warnings, `--json` for machine-readable output.

## 2. First run

```bash
python3 main.py
```

On first launch a setup screen asks for your Gemini API key and your names.
When you save, the key goes to the **macOS Keychain** whenever a keychain is
reachable (`core/secrets.py`, verified by reading it back). If no keychain is
available it is kept in `config/api_keys.json`, which is written owner-only
(`0600`).

Optional: the "Hey Jarvis" wake word is a one-click download from
⚙ → WAKE WORD inside the app; it runs fully locally.

## 3. API keys and the Keychain

All entries use the Keychain service name **`jarvis-assistant`**:

| Key | Keychain account | How to set it |
|---|---|---|
| Gemini | `api_key:gemini_api_key` | first-run setup screen |
| Anthropic (optional) | `api_key:anthropic_api_key` | `python3 scripts/set_provider_key.py anthropic` |
| OpenAI (optional) | `api_key:openai_api_key` | `python3 scripts/set_provider_key.py openai` |

`set_provider_key.py` reads the key with a hidden prompt and never prints it;
`--remove` deletes it again.

The Gemini key is looked up in this order: the `GEMINI_API_KEY` environment
variable, then the Keychain, then `config/api_keys.json`.

**Older installs** may still have the key in plain text in
`config/api_keys.json`. `validate_config.py` will name the field. To move it:

```bash
python3 scripts/migrate_keys_to_keychain.py                    # copy + verify, file unchanged
python3 scripts/migrate_keys_to_keychain.py --remove-plaintext # then delete it from the file
python3 scripts/migrate_keys_to_keychain.py --restore          # rollback: Keychain -> file
chmod 600 config/api_keys.json                                 # if validate_config warns about permissions
```

You can inspect or delete the entries in **Keychain Access.app** (search for
`jarvis-assistant`).

## 4. Modes

A mode limits which tools the live conversation may use. It never grants
anything extra.

| Mode | What it allows |
|---|---|
| `personal` (default) | every tool |
| `business` | business records, projects, reports, research, communication |
| `research` | reading and research only |
| `development` | code, files, browser and research |

A small set of session tools (memory, system status, undo, the emergency
shutdown, etc.) works in every mode. Ask JARVIS to "list modes" or "switch to
research mode". Switching is an owner action: it shows an approval on the HUD
(see below), is stored in `memory/mode.json`, and takes effect after the voice
session reconnects. Delegated tasks keep the mode that was active when they
were created.

## 5. Approvals on the HUD

Actions that are hard to undo (sending messages or email, deleting files,
payments, publishing, form submissions, switching modes, and similar) never
run on the model's word alone. JARVIS shows a **⚠ CONFIRM** banner on the HUD
with the action and its details, and two buttons: **▸ CONFIRM** and
**CANCEL**.

- The buttons are inactive for the first 0.6 s, so a click already in flight
  cannot approve an action by accident.
- An approval is single-use and bound to the exact action and arguments it
  was shown for. If you do not answer within 90 seconds it expires.
- Every request and decision is recorded in `memory/approvals.sqlite`; the
  audit trail is in `logs/approval_audit.jsonl`.
- The model cannot approve on your behalf; only the HUD button can.

## 6. Emergency stop

Any of these stops all actions at once and keeps them stopped:

- the **⛔ STOP ALL** button on the HUD, or **Ctrl+Shift+K**;
- from any terminal: `touch ~/.jarvis_killswitch`;
- from the dashboard on your phone (if you enabled remote access): the stop
  button calls `POST /api/killswitch`. The dashboard can only *stop*, never
  resume.

The stop is latched: it stays active until you press **▶ RESUME** on the HUD
and confirm the dialog. Resuming also removes `~/.jarvis_killswitch`.

## 6a. Optional connections (Phase 5, not yet tested with a real account)

**Gmail and Google Calendar** are off until you connect them. You use your own Google OAuth client ("Desktop app"):

    python3 scripts/connect_google.py --client <client.json> --mail read --calendar read
    python3 scripts/connect_google.py --status      # what is connected
    python3 scripts/connect_google.py --revoke      # disconnect
    python3 scripts/connect_google.py --sandbox     # try the tools with fake local data

- **Permissions:** add `--mail drafts` or `--calendar write` only if you want JARVIS to create drafts or events.
- **Approval:** sending a draft, creating an event and changing an event each need your approval on the HUD. The HUD shows the exact content.
- **Invitations:** JARVIS never emails calendar invitations.
- **Where the account token is kept:** only in the macOS Keychain.
- **Step-by-step setup:** `docs/JARVIS_PHASE_5_INTEGRATION_PLAN.md`.

**Android companion** (`mobile/jarvis_companion`, see its README): status, tasks, activity, text commands and the emergency stop, all over the remote dashboard. It cannot approve actions. Approvals happen only on the Mac HUD.

**Offline voice.** If the cloud voice connection fails three times in a row, JARVIS says once that it is offline. It keeps retrying and announces when it is back. You can change this in `memory/voice_offline.json`:

    {"mode": "off"}     no spoken notice
    {"mode": "tts"}     spoken notice (default)
    {"mode": "full"}    also local speech recognition

`full` needs whisper.cpp (`brew install whisper-cpp`) and a model file such as `ggml-base.en.bin` in `memory/models/`. The offline recognizer is not yet connected to the microphone, so during an outage use the on-screen STOP ALL button or Ctrl+Shift+K to stop JARVIS.

## 7. Backup and restore

Backups are stored in `backups/` inside the JARVIS folder. That folder is
`0700`, each archive is `0600`, and `backups/` is in `.gitignore`. If you pass
`--dest`, the folder is made `0700` only when the script creates it; an
existing folder you name keeps its permissions. The archives inside it are
always `0600`.

```bash
python3 scripts/backup.py create              # backups/jarvis-backup-<UTC time>.tar.gz
python3 scripts/backup.py create --dest /Volumes/USB/JarvisBackups
python3 scripts/backup.py list
python3 scripts/backup.py verify  backups/jarvis-backup-....tar.gz   # exit 0 = signed and intact
```

**What a backup contains:** every data file in `memory/`. SQLite databases
are copied with SQLite's online-backup API, so the copy is consistent even
while JARVIS is running. It also contains the non-secret settings files
`config/providers.json`, `approval.json`, `approval_policy.json`,
`dashboard.json` and `resume.json`. A settings file that contains a field that
looks secret is skipped and listed. Finally, it holds a **preferences-only**
snapshot of `config/api_keys.json`: names, voice, toggles and audio devices,
never keys.

**What a backup never contains:** `config/api_keys.json`, any API key or
token, `config/.memory_key`, `config/certs/`, `config/whatsapp_web/`,
`config/mcp_servers.json`, `config/site_creds.enc`, OAuth token,
client-secret and credentials files, `.env` files, the short-lived Gemini
session handle, downloaded offline-voice models (`memory/models/`, which you
can download again), or program code. Keychain entries stay in the Keychain.
These rules ignore upper and lower case, like the macOS file system.

> **Important:** `memory/long_term.json` is encrypted at rest with a key held
> in the Keychain (or `config/.memory_key` when no keychain is available). A
> backup restored on the **same Mac** reads fine. On a **different Mac** you
> also need that key, otherwise long-term memory cannot be decrypted (the
> SQLite stores are unaffected).

**Signatures.** Each archive includes `MANIFEST.json` with the app version,
the data version and a SHA-256 for every file. Those hashes only detect
corruption: anyone who edits an archive can recompute them. So each backup
is also **signed**. `MANIFEST.sig` is an HMAC-SHA256 of the manifest, made
with a random key stored in your macOS Keychain (service `jarvis-assistant`,
account `api_key:backup_hmac_key`, created by your first backup). Only a
valid signature shows that the archive is one of your own, unmodified
backups. If no keychain is reachable, the backup is written **unsigned** and
`create` prints a warning. `verify` prints the signature status:

| Status | Meaning |
|---|---|
| `VALID` | signed with this Mac's key and unmodified |
| `unsigned` | no signature |
| `invalid` | edited after signing |
| `unverifiable` | made on another Mac, or the key was deleted |

**Restore** (quit JARVIS first):

```bash
python3 scripts/backup.py restore backups/jarvis-backup-....tar.gz
python3 scripts/backup.py restore backups/jarvis-backup-....tar.gz --force
python3 scripts/backup.py restore backups/jarvis-backup-....tar.gz --force --apply-preferences
python3 scripts/backup.py restore <archive> --force --include-security-state   # signed backups only
python3 scripts/backup.py restore <archive> --trust-unsigned                   # e.g. from another Mac
```

Before anything is written, restore checks the following:

- the signature. An unsigned, invalid or unverifiable archive is refused
  unless you pass `--trust-unsigned`;
- every file against the manifest hashes and sizes;
- the archive contains no absolute paths, `..` components, links or special
  files, and no file missing from the manifest;
- no two entries differ only by upper or lower case;
- nothing would be written outside `memory/` and the allowed settings files;
- the archive contains no secrets or code, and nothing for `memory/models/`;
- the backup's data version is not newer than the installed code.

**Security-relevant state is not restored by default.** These files decide
what JARVIS is *allowed* to do, so an old or edited copy could quietly weaken
a safety boundary:

- `config/approval*.json` and `config/providers.json`;
- `memory/schedules*`, `memory/roles*`, `memory/mode.json`,
  `memory/approvals*`, `memory/connectors*`, `memory/voice_offline.json`.

A normal restore skips them and lists them in a note. To bring them back,
pass `--include-security-state`. This works **only with a validly signed
backup**: `--trust-unsigned` never unlocks it. Restore then prints every one
of these files that would change (`new` or `changed`) **before** writing
anything. The list is defined in `core/release_safety.py`
(`SECURITY_STATE_GLOBS`).

Restore also protects your current data:

- It will not overwrite existing files unless you pass `--force`.
- With `--force` it **first writes a `...-pre-restore.tar.gz` safety backup**
  of your current data. If that backup fails, nothing is overwritten.
- `--apply-preferences` merges the saved preferences into
  `config/api_keys.json` and leaves every key in it untouched. It needs a
  validly signed backup, because the preferences include which plugins are
  enabled.

Restoring on a **different Mac**: the signature cannot be checked there, so
use `--trust-unsigned`. Your personal data comes back, but security-relevant
state and preferences do not. Set those up again in the app.

## 8. Upgrading

`scripts/upgrade.py` never runs `git pull`, `merge`, `push`, `fetch`,
`checkout` or `reset`. It only reads and prints.

```bash
python3 scripts/upgrade.py --check                    # dry run
python3 scripts/upgrade.py --check --ref origin/main  # after YOU ran `git fetch`
python3 scripts/upgrade.py --check --target 0.6.0
```

`--check` reports:

- whether your working tree is clean;
- the installed version and commit;
- the version at `--ref` (read with `git show`) or `--target`;
- the config validation result;
- pending data migrations.

It also writes a fresh `pre-upgrade` backup, then prints the steps for you to
run yourself:

1. Quit JARVIS.
2. `git fetch`, then review the changes with `git log --oneline HEAD..origin/main`.
3. `git merge --ff-only origin/main`, or check out a release tag.
4. `python3 setup.py` to install any new dependencies.
5. `python3 scripts/upgrade.py --migrate`. This writes a `pre-migrate` backup,
   then runs the numbered data migrations from `core/migrations.py` in order.
   Migrations are idempotent, and the data version is recorded in
   `memory/data_version.json`.
6. `python3 scripts/validate_config.py`, then `python3 main.py`.

**Rollback plan.** If the new version misbehaves:

1. Quit JARVIS.
2. `git checkout <the commit printed by --check>`, or switch back to the old folder.
3. `python3 scripts/backup.py restore backups/<the pre-upgrade backup> --force --include-security-state`.
   This brings back the data exactly as it was before the upgrade, including
   approval policy, mode and schedules. It works because the backup was
   signed on this Mac. It also makes a safety backup of the current state
   first, and prints the security-relevant files it will change.
4. If you migrated keys and need the file copy back:
   `python3 scripts/migrate_keys_to_keychain.py --restore`.

**Release tarballs** (for installs without git) are built only from committed
code:

```bash
python3 scripts/package_release.py --out ~/Desktop/releases
shasum -a 256 -c ~/Desktop/releases/jarvis-*.tar.gz.sha256
```

The script uses `git archive`, so untracked files such as keys or your
`memory/` data cannot be included. It then checks the result again and fails
if any secret file is present. A macOS `.app` bundle (py2app) is not
available yet.

## 9. Uninstall

1. In the app, turn **Launch at sign-in** off (⚙ preferences). Otherwise
   delete `~/Library/LaunchAgents/com.jarvis.assistant.plist`.
2. Remove reminders JARVIS scheduled: `~/Library/LaunchAgents/com.jarvis.reminder.*.plist`.
   Run `launchctl unload <file>` on each one first.
3. Make a final backup if you want one: `python3 scripts/backup.py create --dest ~/Desktop`.
4. Delete the Keychain entries:
   ```bash
   security delete-generic-password -s jarvis-assistant -a api_key:gemini_api_key
   security delete-generic-password -s jarvis-assistant -a api_key:anthropic_api_key
   security delete-generic-password -s jarvis-assistant -a api_key:openai_api_key
   security delete-generic-password -s jarvis-assistant -a memory_fernet_key_v1
   ```
   Saved website logins use accounts starting with `site_cred:`. Remove them in
   Keychain Access by searching for `jarvis-assistant`.
5. Delete `~/.jarvis_killswitch` if it exists, then delete the JARVIS folder.
   The folder includes `memory/`, `config/`, `logs/` and `backups/`.
6. Revoke the Gemini key at <https://aistudio.google.com/app/apikey> if you
   will not use it again.

## 10. Privacy: what stays local and what leaves the Mac

**Stored locally, in the JARVIS folder:**

| What | Where |
|---|---|
| Long-term memory (encrypted at rest when available) | `memory/long_term.json` |
| CRM, finance, projects, tasks, todos, commitments, travel, payments, habits, predictions, schedules, approvals, vectors | `memory/*.sqlite` |
| Event journal | `memory/journal/` |
| Current mode, data version, reflection state | `memory/*.json` |
| Settings (and keys on older installs) | `config/api_keys.json` (`0600`) |
| Dashboard TLS certificate and key | `config/certs/` |
| Logs and approval audit | `logs/` |
| Backups | `backups/` |

API keys live in the macOS Keychain. The personal-data files above are
listed in `.gitignore`. One exception: `memory/reflection_state.json` is
still tracked. It holds only a timestamp, and release tarballs drop it.

**Sent to Google (Gemini):**

- your voice, streamed to the Gemini Live API while a session is open;
- camera or screen images, but only when you ask JARVIS to look and while
  that view is open;
- tool results the model needs to answer (for example web pages it read for
  you);
- conversation context, including relevant memories.

Muting or closing the app stops the stream.

**Sent to Anthropic or OpenAI:** only if you stored a key for them. They are
used by the provider router for delegated goals, including the independent
check of whether a goal was really met.

**Sent elsewhere:** only by the tools you use, such as the websites JARVIS
browses for you, messages or email you approved, and Google Calendar or Gmail
if you connected them. Nothing is sent to the JARVIS author. There is no
telemetry and no account.

The phone dashboard listens on `localhost` only, unless you enable remote
access (`config/dashboard.json` → `{"remote": true}` or
`JARVIS_DASHBOARD_REMOTE=1`). Remote access always uses TLS.
