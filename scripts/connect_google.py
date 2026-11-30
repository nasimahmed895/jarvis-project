#!/usr/bin/env python3
"""
Connect (or disconnect) the owner's Google account - Phase 5 connectors.

OWNER-RUN ONLY. JARVIS never runs this by itself.

  1. In Google Cloud Console, create an OAuth client of type "Desktop app"
     in YOUR project, enable the Gmail API and/or Google Calendar API, and
     download the client JSON.
  2. python3 scripts/connect_google.py --client ~/Downloads/client_secret.json \
         --mail read --calendar read
     (add `--mail drafts` and/or `--calendar write` only if you want JARVIS
     to create drafts / events; every send and every calendar change still
     needs your approval on the HUD.)
  3. Your browser opens Google's consent page; approve; return here.

  --status       show what is connected (no secrets printed)
  --revoke       revoke the token at Google and delete it from the Keychain
  --sandbox      use local test data instead of a Google account

The client JSON and the refresh token are stored in the macOS Keychain only.
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import connectors  # noqa: E402
from core import secrets as kc  # noqa: E402
from core.connectors import oauth  # noqa: E402


def _caps(mail: str, cal: str) -> list[str]:
    caps = []
    if mail in ("read", "drafts"):
        caps.append("mail.read")
    if mail == "drafts":
        caps.append("mail.draft")
    if cal in ("read", "write"):
        caps.append("calendar.read")
    if cal == "write":
        caps.append("calendar.write")
    return caps


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--client", type=Path, help="OAuth client JSON (Desktop app)")
    ap.add_argument("--mail", choices=["off", "read", "drafts"], default="off")
    ap.add_argument("--calendar", choices=["off", "read", "write"], default="off")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--revoke", action="store_true")
    ap.add_argument("--sandbox", action="store_true")
    a = ap.parse_args(argv)

    tm = oauth.TokenManager()
    if a.status:
        cfg = connectors.load_config()
        print(f"mail provider: {cfg['mail']}   calendar provider: {cfg['calendar']}")
        granted = sorted(s.rsplit('/', 1)[-1] for s in tm.granted())
        print("granted Google permissions:", ", ".join(granted) or "none")
        return 0
    if a.revoke:
        ok = tm.revoke()
        connectors.save_config("none", "none")
        print("Revoked at Google." if ok else "Removed locally; Google could not confirm "
              "(also remove access at https://myaccount.google.com/permissions).")
        return 0
    if a.sandbox:
        from core.connectors import sandbox
        if not connectors.SANDBOX_PATH.exists():
            sandbox.seed(connectors.SANDBOX_PATH)
        connectors.save_config("sandbox", "sandbox")
        print(f"Sandbox enabled ({connectors.SANDBOX_PATH}). Nothing is sent anywhere.")
        return 0

    caps = _caps(a.mail, a.calendar)
    if not caps or not a.client:
        ap.error("give --client and at least one of --mail / --calendar")
    raw = json.loads(a.client.read_text(encoding="utf-8"))
    c = raw.get("installed") or raw
    if not c.get("client_id"):
        ap.error("that file is not a Desktop-app OAuth client JSON")
    if kc.store_secret(oauth.CLIENT_KEY, json.dumps(
            {"client_id": c["client_id"], "client_secret": c.get("client_secret", "")})) != "keychain":
        print("The macOS Keychain is not available; refusing to store account access in a file.")
        return 1

    scopes = oauth.scopes_for(caps)
    verifier, challenge = oauth.pkce_pair()
    state = secrets.token_urlsafe(24)

    def _open(redirect: str) -> None:
        url = oauth.build_auth_url(c["client_id"], scopes, redirect, state, challenge)
        print("Opening Google's consent page in your browser...")
        if not webbrowser.open(url):
            print("Open this URL yourself:\n" + url)

    res = oauth.catch_redirect(state, on_ready=_open)
    if "code" not in res:
        print("Not connected:", res.get("error"))
        return 1
    granted = tm.exchange(res["code"], verifier, res["redirect_uri"])
    missing = sorted(set(scopes) - set(granted))
    connectors.save_config("gmail" if a.mail != "off" else connectors.load_config()["mail"],
                           "google" if a.calendar != "off" else connectors.load_config()["calendar"])
    print("Connected. Granted:", ", ".join(s.rsplit('/', 1)[-1] for s in granted))
    if missing:
        print("NOT granted (those actions will be refused):",
              ", ".join(s.rsplit('/', 1)[-1] for s in missing))
    if tm.stored() and not kc.keychain_get(oauth.TOKEN_KEY):
        print("Note: the Keychain refused the token; the connection lasts for this process only.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
