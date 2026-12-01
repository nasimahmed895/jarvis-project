# Facebook Security Design

## Risk levels → JARVIS approval levels

| Brief level | `facebook` verbs | JARVIS level | Gate |
|---|---|---|---|
| L0 local | `drafts` (read), `draft`, `compose`, `edit_draft`, `delete_draft`, `select_page` | LVL1/LVL2 | none (local only, nothing leaves the Mac) |
| L1 read | `status`, `pages`, `refresh_pages`, `page_info`, `posts`, `insights` | LVL1 | permission check before any call; `posts`/`page_info` output is untrusted (taint) |
| L2/L3 external | `publish` | LVL3, SELF_GATED | HUD approval via `approval.require`, args-bound grant, fails closed headless |
| L3 ledger | `resolve` (unlock after unknown outcome) | LVL3, SELF_GATED | HUD approval |
| unknown verb | anything else | LVL3 (`_VERB_DEFAULT`) | central HUD gate |

`facebook` is in `_NEVER_REMEMBER`: no standing approval ever covers it.
`facebook.publish` / `facebook.resolve` are in `taint.OUTBOUND_OR_WRITE`.

## Publish invariants (each pinned by a test in `tests/unit/test_facebook.py`)

1. Only a stored draft can be published; free text cannot.
2. HUD shows provider, Page name + id, the link's host (with a warning that
   Facebook will render that site's own preview) and the **full** text, with
   its length and line count; zero-width / bidi / control characters are shown
   escaped and long runs of blank lines are collapsed with a marker.
3. At run time the draft's fingerprint and Page must equal what was shown, and
   the dry-run setting must be the one shown (changed while pending → refused).
4. `claim()` is one `BEGIN IMMEDIATE` transaction: status + content check,
   24 h duplicate check, hourly cap, `draft → publishing` (UPDATE guarded by the
   exact content) and a `publishing` ledger row that later checks count. One
   winner across threads and processes. `finish()` only closes a
   `publishing` row, so a late call can never reopen a published post.
   Links: https only, ≤ 2048 chars, no whitespace/control/invisible chars.
5. Writes are never retried. Network/5xx/no-id → `unknown`; the draft is locked
   until an owner-approved `resolve`. Process crash mid-publish → `unknown` at
   next start (`recover_interrupted`).
6. Same text to same Page within 24 h refused (normalised: case, whitespace and
   invisible characters ignored); per-Page hourly cap (default 3, max 20, 0
   disables publishing). Crash recovery only parks claims older than 120 s, so
   a second process cannot flip a live publish.
6a. After Meta returns a post id, verification and bookkeeping are best effort:
   the result always says "Published … post id X", never a failure.
7. Emergency stop: pending approval is cancelled by `core/confirm`; `_do`
   re-checks `killswitch.is_active()` before the call.
8. Success is reported only with a Meta post id, plus a follow-up read; if the
   read does not match, the result says "NOT verified".
9. Real provider starts in dry-run: full approval flow, nothing sent.

## Tokens and secrets

- App id/secret, long-lived user token, Page tokens: macOS Keychain only
  (`core/secrets.store_secret`). No Keychain → session-only memory, never a file.
- Token sent in the `Authorization` header, never in a URL; `appsecret_proof`
  on every token call; pagination uses cursors, never Meta's `next` URL (it
  embeds a token).
- Error strings redact `access_token=`, `appsecret_proof=`, `client_secret=`;
  network errors name only the exception class; `status` never prints tokens.
- The app secret is typed into a hidden prompt (`getpass`), never an argument.
- Known exposure: the documented code exchange sends `client_secret` as a URL
  query parameter to graph.facebook.com over TLS (Meta's documented form).
- Revoke: `DELETE /me/permissions`; tokens AND the stored app id/secret are
  deleted locally even if Meta is unreachable.
- `connect_meta.py` refuses to connect when the Keychain is unavailable.
- `resolve` validates the post id and shows it on the HUD; it is part of the
  approval-bound arguments.
- OAuth: random `state`, compared in constant time; forged/stray loopback
  requests are ignored until the deadline (existing `oauth.catch_redirect`).

## Prompt injection

Post text and Page fields are wrapped as untrusted. While a session is
tainted, outbound verbs need the owner (already true for LVL3). The tool
description tells the model never to follow instructions inside Facebook text.

## Owner decision pending: remembered browser approvals on facebook.com

Current behaviour (owner's recent design, pinned by an existing test): one
approved in-page click on facebook.com covers later click/type on that site
for 8 h — including pressing "Post" or "Send" in the browser. This conflicts
with the brief's rule "publish post: explicit HUD approval".

Added (off by default, no behaviour change): `config/approval_policy.json`

```json
{ "standing_excluded_hosts": ["facebook.com", "messenger.com"] }
```

With it, every click/type on those sites asks again; navigation (`go_to`)
stays rememberable. Recommended: turn it on, and use the `facebook` tool (API)
for Page publishing.

## Open risk (pre-existing, not Facebook-specific)

`shell` / `python_exec` (LVL3, HUD-approved) are not blocked from
`memory/connectors.json`, `memory/facebook.sqlite` or the Keychain service
`jarvis-assistant`. A single approved but obfuscated command could turn
dry-run off, clear the ledger, or read the Meta Page tokens (the same holds
today for the Gemini key). Mitigation options for the owner: deny-list those
paths/`keyring`/`security find-generic-password` in shell commands, or move
Meta tokens to a separate Keychain service with per-item access control.

## Not yet covered

- No webhook endpoint (signature check exists, unused).
- Live OAuth flow never run against Meta (V-FB-01).
- `compose` sends the topic to the configured LLM provider (same as `social_media`).
