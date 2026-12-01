# Facebook Master Feature Registry

Status date: 2026-12-01 · Branch: `dev/facebook-p0`

## IMPORTANT: the 260-feature list has not been supplied yet

The owner's brief says the 19-module, 260-feature registry "will be appended";
the brief that arrived contained only the placeholder ("Paste the complete
19-module, 260-feature list here"). **No original feature IDs or names exist in
this repository yet, and none have been invented.**

When the list arrives, each feature gets one row in the table at the bottom with
the columns below, mapped to the platform environments (A–I) and to the
capability IDs (`CAP-xx`) already built. `CAP-xx` ids are internal engineering
ids, NOT the owner's feature ids; they will never replace them.

## Columns (per feature)

| Column | Meaning |
|---|---|
| ID / Name / Module | Owner's original values, unchanged |
| Business purpose | Why the owner wants it |
| Implementation | `EXISTING_VERIFIED` · `EXISTING_UNVERIFIED` · `PARTIALLY_IMPLEMENTED` · `PLANNED` · `IMPLEMENTED_TESTED` · `BLOCKED` · `DEFERRED` |
| Availability | `AVAILABLE_OFFICIAL_API` · `AVAILABLE_LOCAL_UI` · `PARTIALLY_SUPPORTED` · `NEEDS_META_APP_REVIEW` · `MANUAL_OWNER_ACTION` · `UNSUPPORTED_OFFICIAL_API` · `POLICY_RESTRICTED` · `NEEDS_FURTHER_RESEARCH` |
| Integration | Graph endpoint / local module |
| Meta permissions | Exact permission names |
| Dependencies | Other features / CAP ids |
| Risk | L0 local · L1 read · L2 external visible · L3 sensitive/irreversible |
| Tests | Test file::name, or "none" |
| Limitations / notes | Platform limits, open questions |

`IMPLEMENTED_TESTED` means code + automated tests exist. It does **not** mean
validated against a real Meta app: every row also needs the live check listed
in `docs/JARVIS_VALIDATION_REGISTER.md` (V-FB-xx) before it is "done".

## Platform environment matrix (A–I)

Research date 2026-12-01, sources in `FACEBOOK_META_API_REQUIREMENTS.md`.

| Env | What | Official API for a self-built app? | Default availability |
|---|---|---|---|
| A | Personal profile (post, friends, feed) | No publishing/friends API (publish_actions removed 2018) | `UNSUPPORTED_OFFICIAL_API` → `AVAILABLE_LOCAL_UI` (visible browser, owner-driven) or `MANUAL_OWNER_ACTION` |
| B | Facebook Pages | Yes — Pages API (Graph) | `AVAILABLE_OFFICIAL_API`, publishing/insights `NEEDS_META_APP_REVIEW` for non-test users |
| C | Groups | Groups API deprecated by Meta (2024) | `UNSUPPORTED_OFFICIAL_API` (re-verify) |
| D | Messenger, personal conversations | No API | `UNSUPPORTED_OFFICIAL_API`; existing browser path is `AVAILABLE_LOCAL_UI`, unverified delivery |
| E | Messenger, Page inbox | Yes — Messenger Platform (`pages_messaging`, 24 h window) | `NEEDS_META_APP_REVIEW` |
| F | Marketplace | No public API for personal listings | `UNSUPPORTED_OFFICIAL_API` |
| G | Events | Limited / changing | `NEEDS_FURTHER_RESEARCH` |
| H | Public content of other Pages | Page Public Content Access feature, review-gated | `NEEDS_META_APP_REVIEW` |
| I | Business / marketing data | Page Insights (metrics being deprecated 2025–26), Marketing API | `PARTIALLY_SUPPORTED` |

## Capabilities built so far (CAP ids)

| CAP | Capability | Env | Implementation | Availability | Permissions | Risk | Tests |
|---|---|---|---|---|---|---|---|
| CAP-01 | Connect owner's Meta app (OAuth, Keychain) | B | `IMPLEMENTED_TESTED` (helpers) / script unvalidated | `AVAILABLE_OFFICIAL_API` | per capability | L3 owner-run | `test_facebook.py::test_code_exchange_*`, `test_auth_url_*` |
| CAP-02 | Disconnect / revoke | B | `IMPLEMENTED_TESTED` | `AVAILABLE_OFFICIAL_API` | — | L3 owner-run | `test_revoke_forgets_locally_*` |
| CAP-03 | List Pages + owner's tasks | B | `IMPLEMENTED_TESTED` | `AVAILABLE_OFFICIAL_API` | pages_show_list | L1 | `test_refresh_pages_*` |
| CAP-04 | Page info | B | `IMPLEMENTED_TESTED` | `AVAILABLE_OFFICIAL_API` | pages_read_engagement | L1 | `test_client_puts_token_*` |
| CAP-05 | Read recent Page posts | B | `IMPLEMENTED_TESTED` | `AVAILABLE_OFFICIAL_API` | pages_read_engagement | L1 | `test_pagination_*` |
| CAP-06 | Local post drafts (create/edit/delete) | local | `IMPLEMENTED_TESTED` | n/a | none | L0 | `test_store_*`, `test_select_page_*` |
| CAP-07 | AI-written post (any language incl. Bangla) | local | `PARTIALLY_IMPLEMENTED` (reuses `social_media` drafter; no live LLM test) | n/a | none | L0 | — |
| CAP-08 | Publish text/link post (HUD-approved, draft-bound, single-use, verified) | B | `IMPLEMENTED_TESTED` | `NEEDS_META_APP_REVIEW` (works for app admins/testers in dev mode) | pages_manage_posts + CREATE_CONTENT task | L2/L3 | `test_publish_*`, `test_meta_publish_live_path_*` |
| CAP-09 | Dry-run publishing (default on) | B | `IMPLEMENTED_TESTED` | n/a | — | L0 | `test_meta_provider_dry_run_*` |
| CAP-10 | Duplicate / rate / unknown-outcome protection | B | `IMPLEMENTED_TESTED` | n/a | — | — | `test_identical_text_*`, `test_hourly_cap`, `test_unknown_outcome_*` |
| CAP-11 | Page insights (read) | I | `PARTIALLY_IMPLEMENTED` (metric names need live check) | `PARTIALLY_SUPPORTED` | read_insights, pages_read_engagement | L1 | `test_permission_checked_locally_*` |
| CAP-12 | Webhook signature verification | B/E | `PARTIALLY_IMPLEMENTED` (function only, no endpoint) | `AVAILABLE_OFFICIAL_API` | — | — | `test_webhook_signature` |
| CAP-13 | Opt-out of remembered browser approvals per site | A/D | `IMPLEMENTED_TESTED` (off by default) | n/a | — | — | `test_owner_can_exclude_sites_*` |
| CAP-14 | Existing: browser-driven post drafting (`social_media`) | A/B | `EXISTING_UNVERIFIED` | `AVAILABLE_LOCAL_UI` | — | L2 | `tests/test_new_actions.py` |
| CAP-15 | Existing: Messenger send via browser (`send_message`) | D | `EXISTING_UNVERIFIED` (delivery not verifiable) | `AVAILABLE_LOCAL_UI` | — | L3 | existing |

## Owner feature table

_Empty until the 260-feature list is supplied._

| ID | Name | Module | Purpose | Impl | Availability | Integration | Permissions | Deps | Risk | Tests | Limitations |
|---|---|---|---|---|---|---|---|---|---|---|---|
