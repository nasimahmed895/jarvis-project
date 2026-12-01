"""
core/connectors/oauth.py - Google OAuth for an installed desktop app (Phase 5).

Flow (RFC 8252 + RFC 7636): the owner's OWN OAuth client ("Desktop app" type,
created in their Google Cloud project) -> system browser -> consent ->
redirect to a one-shot loopback listener on 127.0.0.1 -> code exchanged with
a PKCE verifier. Nothing is embedded in JARVIS: no shared client id, no
shared secret.

Storage: the refresh token and the client JSON live in the macOS Keychain
only (core/secrets). If the Keychain is unavailable the token is NOT written
to a file; the owner is told and the connection lasts for the session only.
Access tokens are kept in memory and never logged.

Scopes are requested per capability, smallest first:
    mail read       gmail.readonly
    mail drafts     gmail.compose      (drafts + sending a draft)
    calendar read   calendar.readonly
    calendar write  calendar.events
The scopes Google actually GRANTED are recorded; a capability whose scope
was not granted is refused locally before any API call.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import secrets as _rnd
import threading
import time
import urllib.parse
from typing import Any, Callable, Optional

from core.connectors.base import ConnectorError

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"

SCOPES = {
    "mail.read": "https://www.googleapis.com/auth/gmail.readonly",
    "mail.draft": "https://www.googleapis.com/auth/gmail.compose",
    "calendar.read": "https://www.googleapis.com/auth/calendar.readonly",
    "calendar.write": "https://www.googleapis.com/auth/calendar.events",
}
# A write scope also covers reading that capability's own objects only
# partially, so read is always requested alongside it.
_IMPLIES = {"mail.draft": "mail.read", "calendar.write": "calendar.read"}

TOKEN_KEY = "google_oauth_token"          # Keychain item names (core/secrets)
CLIENT_KEY = "google_oauth_client"
HTTP_TIMEOUT_S = 20


def scopes_for(capabilities: list[str]) -> list[str]:
    caps = set()
    for c in capabilities:
        if c not in SCOPES:
            raise ValueError(f"unknown capability {c!r}; known: {sorted(SCOPES)}")
        caps.add(c)
        if c in _IMPLIES:
            caps.add(_IMPLIES[c])
    return sorted(SCOPES[c] for c in caps)


def pkce_pair() -> tuple[str, str]:
    verifier = _rnd.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def build_auth_url(client_id: str, scopes: list[str], redirect_uri: str,
                   state: str, challenge: str) -> str:
    q = {"client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code",
         "scope": " ".join(scopes), "state": state, "code_challenge": challenge,
         "code_challenge_method": "S256", "access_type": "offline",
         "include_granted_scopes": "false", "prompt": "consent"}
    return AUTH_URL + "?" + urllib.parse.urlencode(q)


# ------------------------------------------------------------ loopback catch
class _Catcher(http.server.BaseHTTPRequestHandler):
    result: dict = {}
    expected_state = ""
    rejected = 0

    def do_GET(self):                               # noqa: N802 (stdlib name)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        state = (q.get("state") or [""])[0]
        if not _rnd.compare_digest(state.encode("utf-8", "replace"),
                                   type(self).expected_state.encode("utf-8")):
            # review L4: a stray or forged local request does not end the
            # flow; keep waiting for Google's redirect until the deadline.
            type(self).rejected += 1
            self.send_response(400)
            self.end_headers()
            return
        elif "error" in q:
            type(self).result = {"error": q["error"][0][:80]}
        else:
            type(self).result = {"code": (q.get("code") or [""])[0]}
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"JARVIS: you can close this tab and return to the terminal.")

    def log_message(self, *a):                      # never log the code
        pass


def catch_redirect(state: str, timeout_s: int = 300,
                   on_ready: Optional[Callable[[str], None]] = None, port: int = 0) -> dict:
    """One-shot loopback listener on 127.0.0.1 (random port unless `port` is
    given: Meta needs the exact redirect URI registered in the app). Calls
    on_ready(redirect_uri) once listening; returns {"code"} or {"error"}."""
    handler = type("Catcher", (_Catcher,), {"result": {}, "expected_state": state, "rejected": 0})
    srv = http.server.HTTPServer(("127.0.0.1", int(port)), handler)
    srv.timeout = 1
    redirect = f"http://127.0.0.1:{srv.server_address[1]}/"
    try:
        if on_ready:
            on_ready(redirect)
        deadline = time.monotonic() + timeout_s
        while not handler.result and time.monotonic() < deadline:
            srv.handle_request()
    finally:
        srv.server_close()
    return {**(handler.result or {"error": "timed out waiting for the browser"
                                  + (f" ({handler.rejected} forged or stray request(s) ignored)"
                                     if handler.rejected else "")}),
            "redirect_uri": redirect}


# ---------------------------------------------------------------- token store
class TokenManager:
    """Holds the refresh token (Keychain) and a short-lived access token
    (memory). `http` is a requests-like session (post(url, data=, timeout=))."""

    def __init__(self, http: Any = None, keychain: Any = None):
        self._http = http
        self._kc = keychain
        self._access: Optional[str] = None
        self._expiry = 0.0
        self._session_only: Optional[dict] = None   # when the Keychain is unavailable
        self._lock = threading.Lock()

    # Keychain access is indirected so tests can use an in-memory keychain.
    def _secrets(self):
        if self._kc is not None:
            return self._kc
        from core import secrets
        return secrets

    def _session(self):
        if self._http is None:
            import requests
            self._http = requests.Session()
        return self._http

    def client(self) -> dict:
        raw = self._secrets().keychain_get(CLIENT_KEY)
        if not raw:
            raise ConnectorError("no OAuth client stored; run scripts/connect_google.py")
        try:
            c = json.loads(raw)
            return {"client_id": c["client_id"], "client_secret": c.get("client_secret", "")}
        except (ValueError, KeyError):
            raise ConnectorError("stored OAuth client is malformed; reconnect") from None

    def stored(self) -> Optional[dict]:
        if self._session_only:
            return self._session_only
        raw = self._secrets().keychain_get(TOKEN_KEY)
        if not raw:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            return None

    def granted(self) -> set:
        tok = self.stored() or {}
        return set(tok.get("scopes") or [])

    def has(self, capability: str) -> bool:
        return SCOPES[capability] in self.granted()

    def save(self, refresh_token: str, scopes: list[str]) -> str:
        rec = {"refresh_token": refresh_token, "scopes": sorted(scopes), "at": int(time.time())}
        where = self._secrets().store_secret(TOKEN_KEY, json.dumps(rec))
        if where != "keychain":
            # never fall back to a plaintext file for an account token
            self._secrets().keychain_delete(TOKEN_KEY)
            self._session_only = rec
            return "session"
        self._session_only = None
        return "keychain"

    def _post(self, url: str, data: dict):
        """POST with the token-safe error contract (review L8): network
        failures become ConnectorError naming only the exception type."""
        try:
            return self._session().post(url, data=data, timeout=HTTP_TIMEOUT_S)
        except Exception as e:
            raise ConnectorError(f"network error talking to Google: {e.__class__.__name__}") from None

    def exchange(self, code: str, verifier: str, redirect_uri: str) -> list[str]:
        c = self.client()
        r = self._post(TOKEN_URL, {
            "code": code, "client_id": c["client_id"], "client_secret": c["client_secret"],
            "redirect_uri": redirect_uri, "grant_type": "authorization_code",
            "code_verifier": verifier})
        body = _json(r)
        if r.status_code != 200 or "refresh_token" not in body:
            raise ConnectorError(f"token exchange failed ({r.status_code}: "
                                 f"{str(body.get('error', 'no refresh token'))[:60]})")
        scopes = str(body.get("scope", "")).split()
        with self._lock:
            self._access = body.get("access_token")
            self._expiry = time.time() + int(body.get("expires_in", 0)) - 60
        self.save(body["refresh_token"], scopes)
        return scopes

    def access_token(self) -> str:
        with self._lock:
            if self._access and time.time() < self._expiry:
                return self._access
        tok = self.stored()
        if not tok:
            raise ConnectorError("Google is not connected; run scripts/connect_google.py")
        c = self.client()
        r = self._post(TOKEN_URL, {
            "client_id": c["client_id"], "client_secret": c["client_secret"],
            "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"})
        body = _json(r)
        if r.status_code != 200 or "access_token" not in body:
            err = str(body.get("error", r.status_code))[:60]
            if err == "invalid_grant":
                raise ConnectorError("Google access was revoked or expired; reconnect "
                                     "with scripts/connect_google.py")
            raise ConnectorError(f"token refresh failed ({err})")
        with self._lock:
            self._access = body["access_token"]
            self._expiry = time.time() + int(body.get("expires_in", 0)) - 60
            return self._access

    def revoke(self) -> bool:
        """Revoke at Google (token in the POST body, never in a URL) and
        forget locally. Local removal happens even if Google is unreachable."""
        tok = self.stored()
        ok = True
        if tok:
            try:
                r = self._session().post(REVOKE_URL, data={"token": tok["refresh_token"]},
                                         timeout=HTTP_TIMEOUT_S)
                ok = r.status_code == 200
            except Exception:
                ok = False
        self._secrets().keychain_delete(TOKEN_KEY)
        self._session_only = None
        with self._lock:
            self._access, self._expiry = None, 0.0
        return ok


def _json(r) -> dict:
    try:
        b = r.json()
        return b if isinstance(b, dict) else {}
    except Exception:
        return {}
