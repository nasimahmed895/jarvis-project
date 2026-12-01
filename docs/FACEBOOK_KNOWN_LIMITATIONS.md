# Facebook Known Limitations

| # | Limitation | Why | Alternative |
|---|---|---|---|
| L1 | No posting / friend requests / feed on the personal profile | Meta has no API for it (publish_actions removed 2018) | Visible browser with owner present (`browser_control`), or manual |
| L2 | No Groups | Groups API deprecated by Meta (2024) — re-verify | Manual / visible browser |
| L3 | No personal Messenger automation | No API | Existing browser send (delivery unverified) |
| L4 | No Marketplace | No public API for personal listings | Manual |
| L5 | Page Messenger not built | Needs webhook endpoint reachable from Meta + `pages_messaging` App Review; 24 h window | Phase 4 |
| L6 | Photo/video posts, scheduling, calendar not built | Phase 3 | Text/link posts only now |
| L7 | Insights metric names uncertain | Meta deprecating Page Insights metrics 2025–26; conflicting dates/names | Pass `metrics=` explicitly; Meta's error is shown |
| L8 | Whole slice NOT validated against a real Meta app | No owner app/test Page in this session | `docs/JARVIS_VALIDATION_REGISTER.md` V-FB-01…07 |
| L9 | Loopback redirect acceptance unknown | Meta may require registered https URIs | Report at V-FB-01; fallback: owner-hosted redirect |
| L10 | Post text verification is prefix match on whitespace-normalised text | Meta may append link previews/normalise text | Result says "NOT verified" on mismatch |
| L11 | No conditional create at Meta | Graph API has none | Local claim is atomic and content-guarded; edits are refused while publishing |
| L15 | shell/python_exec can reach Keychain + state files after one HUD approval | Pre-existing design of those tools | See Security Design "Open risk" |
| L16 | Link preview content is chosen by the linked site, after approval | Meta renders OG tags | HUD shows the host and warns |
| L12 | Non-test users need App Review + Business Verification | Meta policy | Owner action |
| L13 | 260-feature registry not supplied | Brief contained placeholder only | Owner to paste list |
| L14 | Remembered browser approvals still cover facebook.com by default | Owner's existing design; changing it is owner's call | `standing_excluded_hosts` |
