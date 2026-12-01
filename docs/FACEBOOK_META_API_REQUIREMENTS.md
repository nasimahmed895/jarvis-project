# Facebook / Meta API Requirements

Checked against developers.facebook.com on 2026-12-01. Meta changes these
often; re-check before each live validation.

## API version

- Latest version documented on the Graph API versioning page: **v26.0**
  (released 2026-07-29). One Marketing API changelog page names v27.0
  (2026-11-04); not confirmed elsewhere at time of writing.
- JARVIS default: `v26.0`. Configurable per owner in `memory/connectors.json`
  → `"facebook_api_version"` (must match `vNN.N`).
- v20.0 removed 2026-09-24; v21.0 removed 2027-01-21.

## Pages (environment B) — implemented

| Operation | Endpoint | Token | Permissions / task |
|---|---|---|---|
| List Pages + Page tokens | `GET /me/accounts?fields=id,name,category,tasks,access_token` | long-lived user | pages_show_list |
| Page info | `GET /{page-id}?fields=…` | Page | pages_read_engagement |
| Recent posts | `GET /{page-id}/posts` | Page | pages_read_engagement |
| Single post (verification) | `GET /{post-id}` | Page | pages_read_engagement |
| Publish text/link | `POST /{page-id}/feed` (`message`, `link`) → `{id}` | Page | pages_manage_posts, pages_read_engagement, pages_show_list; role task CREATE_CONTENT |
| Insights | `GET /{page-id}/insights?metric=…&period=…` | Page | read_insights, pages_read_engagement |
| De-authorize | `DELETE /me/permissions` | user | — |

Notes:
- One newer Meta guide spells the read permission differently
  (`pages_manage_read_engagement`) and adds `pages_manage_metadata`. To be
  settled at live validation (V-FB-03).
- `scheduled_publish_time` + `published=false` exist on `/feed` for scheduled
  posts — Phase 3, not built.
- Page Insights: Meta deprecated `page_impressions*` and page-fans metrics
  (blog 2025-08-15; docs say more metrics go by 2026-06-15). Replacements
  named: `page_media_view`, `page_total_media_view_unique`, and `views`. The
  tool defaults to `page_media_view`; Meta's own error is returned verbatim if
  a metric is invalid.

## OAuth (Facebook Login, manual flow)

- Dialog: `https://www.facebook.com/{ver}/dialog/oauth` with `client_id`,
  `redirect_uri`, `state`, `response_type=code`, `scope`.
- Code → user token: `GET /{ver}/oauth/access_token` (client_id, client_secret,
  redirect_uri, code).
- Long-lived user token (~60 days): `grant_type=fb_exchange_token`. Page tokens
  obtained from a long-lived user token via `/me/accounts`.
- Meta also documents OIDC code flow with PKCE (marked "in testing"); not used.
- The redirect URI must be registered in the owner's app. Whether
  `http://127.0.0.1:<port>/` is accepted is **unverified** (V-FB-01).
- `appsecret_proof` (HMAC-SHA256 of token with app secret) is sent on every
  token-bearing call.

## Messenger Page inbox (environment E) — not built (Phase 4)

- Send API needs `pages_messaging` and a Page token with the MESSAGE task;
  app review required for non-test users.
- Standard messaging window: 24 h after the user's last message (up to 7 days
  for click-to-Messenger ad entry).
- `HUMAN_AGENT` tag: human replies up to 7 days, separate app review; NOT for
  automated messages.
- Personal Messenger (D): no API.

## Not available through an official API

Personal profile posting / friend requests (A), Groups (C), Marketplace
listings (F). See `FACEBOOK_KNOWN_LIMITATIONS.md`.

## Sources

- https://developers.facebook.com/docs/graph-api/changelog/versions/
- https://developers.facebook.com/docs/graph-api/changelog/version26.0
- https://developers.facebook.com/documentation/ads-commerce/marketing-api/marketing-api-changelog
- https://developers.facebook.com/docs/graph-api/reference/page/feed/
- https://developers.facebook.com/docs/pages-api/getting-started/
- https://developers.facebook.com/blog/post/2025/08/15/page-insights-api-updates/
- https://developers.facebook.com/documentation/pages-api/platforminsights/page/deprecated-metrics
- https://developers.facebook.com/docs/graph-api/changelog/version25.0
- https://developers.facebook.com/documentation/business-messaging/messenger-platform/policy/
- https://developers.facebook.com/docs/messenger-platform/send-messages/message-tags/
- https://developers.facebook.com/documentation/facebook-login/guides/advanced/manual-flow
- https://developers.facebook.com/documentation/facebook-login/guides/advanced/oidc-token.md
- https://developers.facebook.com/docs/facebook-login/access-tokens/refreshing/
