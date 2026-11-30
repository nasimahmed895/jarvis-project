# JARVIS Phase 3 Security Audit

Scope: `dev/phase-2..dev/phase-3`. The review was independent and read-only (the reviewer got the code, not my conclusions). All findings are fixed in `343833c` and pinned by `tests/unit/test_phase3_security_review.py`.

## Controls added in Phase 3

| Area | Control |
|---|---|
| Secrets | Keys are stored in the macOS Keychain and verified by read-back. The config file is 0600 and is atomically written via `mkstemp`, `fchmod` and `fsync`. Pre-Phase-3 0644 files are tightened at startup. A migration script copies and verifies first; plaintext is removed only on explicit owner choice, and there is a rollback. One resolver handles every key lookup: env → Keychain → file. |
| Dashboard | WebSocket auth by first message (no token in URLs). Downloads use single-use, 60 s tickets bound to the file and to the issuing session. Pre-auth sockets are capped. |
| Privacy | `vectors.sqlite` is 0600. The automatic multi-vendor router is used only for keys the owner deliberately stored, and startup names the vendors. Reflection lessons are tagged as unverified. |
| Supply chain | Runtime `pip install` modules were moved out of the import path. CI runs with `contents: read` and pinned tools. |
| Tests | No test can read the real keychain or the real config file. Both are isolated suite-wide. |

## Review findings and disposition

| ID | Sev | Finding | Status |
|---|---|---|---|
| M1 | Medium | Backfill copied decrypted memory into a 0644 SQLite file; failed embeddings left permanent text-only rows | Fixed: 0600; no text-only backfill rows; `has()` requires a vector |
| M2 | Medium | The automatic router could send prompts to a vendor whose key was only exported in the shell | Fixed: Keychain-stored keys only; startup notice |
| M3 | Medium | Existing 0644 config; `config_manager` wrote with the umask | Fixed: hardened at startup; secure writer |
| L1 | Low | `.tmp` reuse and symlink follow in the secure write | Fixed: `mkstemp` (`O_EXCL`); gitignored |
| L2 | Low | Tickets survived revocation and were not bound to a session; unbounded | Fixed |
| L3 | Low | Unbounded pre-auth sockets | Fixed: cap 8, 2 s window |
| L4 | Low | The killswitch was checked only once per maintenance pass | Fixed: checked per item; background work fails closed |
| L5 | Low | Hourly reflection could persist injected text as "lessons" | Mitigated: lessons tagged `[unverified auto-lesson]`. Full taint propagation into memory is a Phase 4 item |
| L6 | Low | Inconsistent key lookup; 9 tools broke with a Keychain-only key | Fixed: one resolver |
| L7 | Low | CI: no permissions block, unpinned tools, tag-pinned actions | Fixed: permissions and tool pins. **SHA-pinning the actions is still open** (needs verified SHAs; release stage) |

## Incident during this work (reported, not hidden)
While fixing L6, the new resolver read the owner's real `config/api_keys.json` inside a unit test that was not yet isolated. A failing assertion printed that real Gemini key into the test output, which is part of this session's transcript. Remedies:
1. A suite-wide fixture now gives every test an empty temporary config path, and the resolver takes an explicit path. This cannot recur.
2. **Owner action recommended: rotate the Gemini API key.** It is also still in a plaintext 0644 file in this worktree; JARVIS will tighten it to 0600 at the next start, and `scripts/migrate_keys_to_keychain.py --remove-plaintext` moves it into the Keychain.

## Open risks
- Memory text in `vectors.sqlite` is owner-only (0600) but not encrypted (`long_term.json` is). Encrypting the vector text would also require decrypt-on-search; this is scheduled with the Phase 4 memory work.
- CI actions are tag-pinned, not SHA-pinned.
- The dashboard AES-CBC app-layer cipher is still present. It adds nothing over TLS, and removing it is a Phase 5 release-engineering item, together with the client.
