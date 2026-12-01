# Facebook Implementation Roadmap

| Phase | Scope | Status (2026-12-01) |
|---|---|---|
| P0 | Audit, feasibility matrix, security gaps, registry skeleton | DONE except per-feature registry rows (list not supplied) |
| P1 | Meta connector: OAuth, Keychain tokens, Page discovery, permissions, client, errors, rate/dup limits, dry-run, sandbox | CODE + TESTS DONE; live validation PENDING (V-FB-01…07) |
| P1+ | Text/link publish with HUD approval, verification, audit | CODE + TESTS DONE (pulled forward as the first safe vertical slice); live PENDING |
| P2 | Voice/browser navigation ("Facebook open koro") | Existing `open_app`/`browser_control`; needs voice-phrase tests |
| P3 | Photo posts (`/{page}/photos`), video, scheduled posts (`scheduled_publish_time`), content calendar, HUD preview card, post edit/delete (LVL3) | NEXT |
| P4 | Page Messenger: webhook endpoint (signature check exists), conversation read, reply suggestions, 24 h window enforcement, approval per reply | BLOCKED on owner: public webhook URL + App Review |
| P5 | Content/marketing intelligence on existing LLM router; metrics vs estimates labelled | PLANNED |
| P6 | Opt-in leads/customers on existing `crm` module | PLANNED |
| P7 | Campaign engine on existing goal engine / scheduler (no new engine) | PLANNED |
| P8 | Remaining registry items | Needs the 260-feature list |
| P9 | Production validation on test Page / real Mac | PENDING owner |

## Next exact tasks (P3)

1. `facebook.publish_photo`: local image path → `POST /{page-id}/photos` (multipart), same draft/claim/ledger; file must be under an owner-allowed folder; HUD shows the image path + size.
2. Scheduled publish: draft gets `publish_at`; HUD approves content **and** time; `POST /feed` with `published=false&scheduled_publish_time`; ledger tracks scheduled id; cancel = LVL3.
3. Content calendar: local table of planned drafts per date; read-only HUD/dashboard view.
4. Dashboard: `/api/facebook/status|drafts` read-only routes on the existing FastAPI app (auth already enforced).
5. Live validation V-FB-01…07 on the owner's test Page.
