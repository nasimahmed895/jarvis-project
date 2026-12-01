# Facebook Architecture (Phase 0 audit + Phase 1 slice)

## Audit of existing Facebook-related code (before this branch, HEAD 48ac171)

| Where | What it does | Finding |
|---|---|---|
| `actions/social_media.py` | `draft` / `hashtags` via `core.gemini.text`; `publish` returns a sentence telling the model to drive the browser | `publish` is LVL2 with an auto-approvable category (`social_post`) and runs without a prompt when no HUD is bound; it does not itself post anything — the actual post is a later `browser_control` click. No API path, no evidence of publication. |
| `actions/send_message.py::_send_messenger` | Types into messenger.com in the browser | Self-gated (LVL3). Reports delivery as unverified — honest, kept. |
| `actions/_mac_chrome.py` | Chrome automation incl. contenteditable composers (Facebook) | Visible, owner's session; no stealth. Kept. |
| `core/policy.py` standing approvals | One approved in-page click on a host is remembered 8 h for click/type/scroll on that host | **Gap:** on facebook.com, approving "Create post" lets a later "Post" click run without asking (pinned as intended by `tests/unit/test_standing_approvals.py::test_browser_interactions_share_one_approval_per_real_site`). Existing `config/approval_standing.json` holds facebook.com entries. Owner decision — see Security Design. |
| `config/approval_standing.json` | Remembered approvals incl. `browser_control.go_to@www.facebook.com` | Not modified. |
| — | Meta Graph API, OAuth, Page tokens | Did not exist. |

No duplicate or broken Facebook modules were found; there was simply no
official-API integration.

## New design (follows the existing Gmail connector pattern)

```
voice / text / goal worker
        │  tool call  facebook {action: ...}
        ▼
core/policy.authorize ── LVL1 allow · LVL2 allow · LVL3 delegate (SELF_GATED)
        ▼
actions/facebook.py ────────────── approval.require (HUD, args-bound) for publish/resolve
   │            │
   │            └── core/facebook/store.py  (SQLite: drafts, publish ledger;
   │                                         atomic claim, dup window, hourly cap,
   │                                         unknown-outcome lock, crash recovery)
   ▼
core/connectors.facebook()  ── "none" | "sandbox" | "meta"  (memory/connectors.json)
   ├── meta_sandbox.SandboxPages   local JSON, never the network
   └── meta.MetaPages ── meta.GraphClient (graph.facebook.com/{ver}; header auth;
                         appsecret_proof; GET retry/backoff; POST never retried;
                         cursor pagination; token-safe errors)
                    └── meta.MetaTokens (Keychain only: app, user token, Page tokens)
scripts/connect_meta.py  owner-run OAuth / revoke / sandbox / dry-run toggle
```

### Why these choices

- **Reuse, not a parallel stack:** same provider-selection file, same
  Keychain helper, same `approval.require` + `core/confirm` HUD gate, same
  taint and journal. No new agent engine, no new dashboard.
- **One grouped tool** (`facebook`, 14 verbs) instead of many tools: keeps the
  model's tool list short and every verb in one classification table.
- **Draft-bound publishing:** the model can never publish free text; it can
  only ask to publish a stored draft, and the content hash shown on the HUD
  must still match at run time.
- **Never retry writes:** an ambiguous failure becomes `unknown`, locks the
  draft, notifies the owner, and needs an owner-approved `resolve`.
- **Dry-run on by default** for the real provider; only the owner-run script
  (or editing the protected `memory/connectors.json`) turns it off.

## Files

New: `core/connectors/meta.py`, `core/connectors/meta_sandbox.py`,
`core/facebook/__init__.py`, `core/facebook/store.py`, `actions/facebook.py`,
`scripts/connect_meta.py`, `tests/unit/test_facebook.py`, `docs/FACEBOOK_*.md`.

Modified: `core/connectors/__init__.py` (facebook provider + settings;
`save_config` now preserves other keys), `core/connectors/oauth.py`
(`catch_redirect(port=)`, default unchanged), `core/approval.py`,
`core/policy.py`, `core/taint.py`, `tests/unit/test_central_policy.py`,
`docs/JARVIS_TOOL_REGISTRY.md` (regenerated).

State: `memory/facebook.sqlite` (drafts + ledger), `memory/connectors/facebook_sandbox.json`
(sandbox only). Both under `memory/`, which file tools cannot write.

## Not built yet (by phase)

- P2 browser navigation helpers ("Facebook open koro") — existing `open_app` /
  `browser_control` already cover open/navigate; voice phrasing to be tested.
- P3 photo/video posts, scheduled publishing, content calendar, HUD preview card.
- P4 Messenger Page inbox (needs webhook endpoint + `pages_messaging` review).
- P5–P7 marketing planner, leads, campaign engine on the existing goal engine.
- Dashboard panel (FastAPI dashboard extension).
