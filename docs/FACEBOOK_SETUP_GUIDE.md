# Facebook Setup Guide (owner)

JARVIS never connects to Facebook by itself. Every step here is yours.

## 0. Try it without Facebook (sandbox)

```bash
python3 scripts/connect_meta.py --sandbox
```

Two fake Pages (`[SANDBOX] Demo Shop`, `[SANDBOX] Read-only Page`). Then ask
JARVIS: "Facebook pages dekhao", "Demo Shop-er jonno ekta post draft koro",
"draft 1 publish koro" → approve on the HUD. Nothing reaches Facebook.

## 1. Create your own Meta app

1. https://developers.facebook.com → My Apps → Create App → type **Business**.
2. Add product **Facebook Login** → Settings → *Valid OAuth Redirect URIs*:
   `http://127.0.0.1:8765/` (or the port you pass with `--port`).
   If Meta rejects a loopback URI, report it — this is unverified (V-FB-01).
3. Keep the app in **Development mode**. In dev mode only app admins/
   developers/testers can grant permissions — use a **test Page** you own.
4. Note the App ID; App Secret is in Settings → Basic.

## 2. Connect

```bash
python3 scripts/connect_meta.py --app-id <APP_ID> --read            # read only
python3 scripts/connect_meta.py --app-id <APP_ID> --read --publish  # + posting
python3 scripts/connect_meta.py --app-id <APP_ID> --read --insights # + insights
```

The secret is asked for on a hidden prompt. Your browser opens Facebook's
consent page: choose only the test Page. The script prints granted
permissions and Pages. Tokens go to the macOS Keychain.

```bash
python3 scripts/connect_meta.py --page <PAGE_ID>   # default Page
python3 scripts/connect_meta.py --status
```

## 3. Publishing stays DRY-RUN until you switch it

```bash
python3 scripts/connect_meta.py --live      # approved posts really publish
python3 scripts/connect_meta.py --dry-run   # back to safe
```

Optional limits in `memory/connectors.json`:
`"facebook_max_posts_per_hour": 3` (0 = no publishing), `"facebook_api_version": "v26.0"`.

## 4. Optional: stop remembered browser approvals on Facebook

`config/approval_policy.json`:

```json
{ "standing_excluded_hosts": ["facebook.com", "messenger.com"] }
```

## 5. Disconnect

```bash
python3 scripts/connect_meta.py --revoke
```

## App Review (only for Pages/users beyond your app's roles)

Publishing (`pages_manage_posts`), reading (`pages_read_engagement`),
insights (`read_insights`) and later Messenger (`pages_messaging`) need Meta App
Review + Business Verification before anyone who is not an app admin/tester
can use them. Not needed for your own test Page in development mode.
