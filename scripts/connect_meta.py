#!/usr/bin/env python3
"""
Connect (or disconnect) the owner's Facebook Pages - Facebook Phase 1.

OWNER-RUN ONLY. JARVIS never runs this by itself. See docs/FACEBOOK_SETUP_GUIDE.md.

  1. At developers.facebook.com create YOUR OWN app (Business type), add the
     "Facebook Login" product and register the redirect URI this script
     prints (http://127.0.0.1:<port>/) under Valid OAuth Redirect URIs.
  2. python3 scripts/connect_meta.py --app-id 1234567890 --read --publish
     (the app secret is asked for on the terminal, never as an argument;
      --insights adds read_insights). Your browser opens Facebook's consent
     page; choose the Pages to grant; return here.
  3. JARVIS starts in DRY-RUN for publishing. Turn real publishing on only
     after testing on a test Page:  --live   (back to safe:  --dry-run)

  --status        show what is connected (no secrets printed)
  --revoke        de-authorize the app at Meta and delete tokens from the Keychain
  --sandbox       use local test Pages instead of a Meta app
  --page ID       choose the default Page

App credentials and tokens are stored in the macOS Keychain only.
"""
from __future__ import annotations

import argparse
import getpass
import secrets
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import connectors  # noqa: E402
from core.connectors import meta, oauth  # noqa: E402
from core.connectors.base import ConnectorError  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--app-id")
    ap.add_argument("--read", action="store_true", help="pages_show_list, pages_read_engagement")
    ap.add_argument("--publish", action="store_true", help="+ pages_manage_posts")
    ap.add_argument("--insights", action="store_true", help="+ read_insights")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--revoke", action="store_true")
    ap.add_argument("--sandbox", action="store_true")
    ap.add_argument("--page")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--live", action="store_true", help="turn dry-run OFF (real publishing)")
    g.add_argument("--dry-run", action="store_true", help="turn dry-run ON")
    a = ap.parse_args(argv)

    if a.live or a.dry_run:
        connectors.save_facebook(facebook_dry_run=not a.live)
        print("Publishing is now", "LIVE (approved posts reach Facebook)." if a.live
              else "DRY-RUN (nothing is sent).")
        return 0
    if a.status:
        cfg = connectors.facebook_config()
        print({k: v for k, v in cfg.items()})
        try:
            print(connectors.facebook().status())
        except ConnectorError as e:
            print("not connected:", e)
        return 0
    if a.revoke:
        try:
            ok = meta.MetaPages(connectors.meta_tokens()).revoke()
        except ConnectorError:
            ok = False
        connectors.meta_tokens().forget(include_app=True)
        connectors.save_facebook(facebook="none", facebook_page="")
        print("Revoked at Meta." if ok else "Removed locally; Meta could not confirm "
              "(also remove the app at Facebook Settings > Business integrations).")
        print("Tokens and the stored app id/secret were deleted from the Keychain.")
        return 0
    if a.sandbox:
        from core.connectors import meta_sandbox
        if not connectors.FB_SANDBOX_PATH.exists():
            meta_sandbox.seed(connectors.FB_SANDBOX_PATH)
        connectors.save_facebook(facebook="sandbox")
        print(f"Facebook sandbox enabled ({connectors.FB_SANDBOX_PATH}). Nothing reaches Facebook.")
        return 0
    if a.page:
        page = connectors.facebook().get_page(a.page)
        connectors.save_facebook(facebook_page=page.id)
        print(f"Default Page: {page.name} ({page.id})")
        return 0

    caps = (["pages.read"] if a.read else []) + (["pages.publish"] if a.publish else []) + \
           (["pages.insights"] if a.insights else [])
    if not caps or not a.app_id:
        ap.error("give --app-id and at least one of --read / --publish / --insights")
    secret = getpass.getpass("Meta app secret (input hidden): ").strip()
    if not secret:
        ap.error("the app secret is required for the token exchange")
    tokens = connectors.meta_tokens()
    if tokens.save_app(a.app_id, secret) != "keychain":
        print("The macOS Keychain is not available; refusing to store account access in a file.")
        return 1
    ver = connectors.facebook_config()["facebook_api_version"]
    client = meta.GraphClient(ver)
    perms = meta.permissions_for(caps)
    state = secrets.token_urlsafe(24)

    def _open(redirect: str) -> None:
        print(f"Redirect URI (must be registered in your Meta app): {redirect}")
        url = meta.build_auth_url(a.app_id, redirect, state, perms, ver)
        if not webbrowser.open(url):
            print("Open this URL yourself:\n" + url)

    try:
        res = oauth.catch_redirect(state, on_ready=_open, port=a.port)
    except OSError:
        print(f"Port {a.port} is busy. Use --port N and register http://127.0.0.1:N/ "
              f"in your Meta app.")
        return 1
    if "code" not in res:
        print("Not connected:", res.get("error"))
        return 1
    try:
        short = meta.exchange_code(client, a.app_id, secret, res["code"], res["redirect_uri"])
        user, exp = meta.long_lived(client, a.app_id, secret, short)
        granted = meta.granted_permissions(client, user)
        if tokens.save_user(user, exp, granted) != "keychain":
            tokens.forget()
            print("The macOS Keychain refused the token; refusing to keep account access "
                  "anywhere else. Not connected.")
            return 1
        pages = meta.MetaPages(tokens, version=ver).refresh_pages()
        connectors.save_facebook(facebook="meta")
    except ConnectorError as e:
        print("Not connected:", e)
        return 1
    print("Connected. Granted:", ", ".join(granted) or "none")
    missing = sorted(set(perms) - set(granted))
    if missing:
        print("NOT granted (those actions will be refused):", ", ".join(missing))
    print("Pages:", "; ".join(f"{p.name} ({p.id}) tasks={','.join(p.tasks)}" for p in pages)
          or "none - grant at least one Page")
    print("Publishing is in DRY-RUN until you run: python3 scripts/connect_meta.py --live")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
