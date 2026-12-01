"""
core/connectors/meta.py - Facebook Pages over the official Meta Graph API
(Facebook Phase 1 / FB-P1).

Scope of this module (deliberately small):
  * GraphClient   one HTTPS client for graph.facebook.com: configurable API
                  version, bounded timeout, retry with backoff for READS only,
                  cursor pagination, Meta error mapping that never echoes a token.
  * MetaTokens    the owner's own Meta app credentials, long-lived user token
                  and Page tokens, kept in the macOS Keychain only (core/secrets).
                  No plaintext fallback: without a Keychain the connection
                  lasts for the session only.
  * MetaPages     Page discovery, Page info, recent posts, text/link publishing
                  and Page insights. Every call checks the permission Meta
                  actually GRANTED before it touches the network.
  * verify_webhook_signature  X-Hub-Signature-256 check (foundation only; no
                  webhook endpoint is exposed by JARVIS yet).

What is NOT here: personal-profile posting, Groups, Marketplace, personal
Messenger. Meta offers no supported API for those (see
docs/FACEBOOK_META_API_REQUIREMENTS.md).

NOT VALIDATED against a real Meta app. status() always reports
`validated: False` until the owner runs the live checks in
docs/JARVIS_VALIDATION_REGISTER.md (V-FB-xx). Facts used here were checked
against developers.facebook.com on 2026-12-01: latest documented Graph API
version v26.0 (released 2026-07-29); POST /{page-id}/feed needs a Page token
with the CREATE_CONTENT task plus pages_manage_posts, pages_read_engagement
and pages_show_list.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Optional

from core.connectors.base import ConnectorError

GRAPH_HOST = "https://graph.facebook.com"
DEFAULT_VERSION = "v26.0"
HTTP_TIMEOUT_S = 20
MAX_READ_RETRIES = 3
MAX_PAGES = 10                    # pagination bound (pages of results, not FB Pages)

# Least-privilege permission sets, requested per capability.
PERMISSIONS = {
    "pages.read": ("pages_show_list", "pages_read_engagement"),
    "pages.publish": ("pages_manage_posts",),
    "pages.insights": ("read_insights",),
}
_IMPLIES = {"pages.publish": "pages.read", "pages.insights": "pages.read"}

APP_KEY = "meta_app"              # Keychain item names (core/secrets)
USER_KEY = "meta_user_token"
PAGES_KEY = "meta_page_tokens"

# Meta error codes (https://developers.facebook.com/docs/graph-api/guides/error-handling)
_RATE_CODES = {4, 17, 32, 613, 80001}
_TOKEN_CODES = {190, 102}
_PERM_CODES = {10} | set(range(200, 300))
_TRANSIENT_CODES = {1, 2}

_SEG_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_VER_RE = re.compile(r"^v\d{1,3}\.\d$")
_TOKEN_LEAK_RE = re.compile(
    r"(access_token|appsecret_proof|client_secret|fb_exchange_token|input_token|code)=[^&\s]+",
    re.I)
_BEARER_RE = re.compile(r"(Bearer\s+|\bEAA)[A-Za-z0-9._-]{8,}")


def permissions_for(capabilities: list[str]) -> list[str]:
    caps = set()
    for c in capabilities:
        if c not in PERMISSIONS:
            raise ValueError(f"unknown capability {c!r}; known: {sorted(PERMISSIONS)}")
        caps.add(c)
        if c in _IMPLIES:
            caps.add(_IMPLIES[c])
    return sorted({p for c in caps for p in PERMISSIONS[c]})


def seg(value: str, what: str = "id") -> str:
    """A Graph path segment: Page ids, post ids ('123_456'), edge names."""
    v = str(value or "").strip()
    if not _SEG_RE.match(v):
        raise ValueError(f"invalid {what}")
    return v


def _redact(text: str) -> str:
    return _BEARER_RE.sub(r"\1***", _TOKEN_LEAK_RE.sub(r"\1=***", str(text or "")))


def appsecret_proof(token: str, app_secret: str) -> str:
    return hmac.new(app_secret.encode(), token.encode(), hashlib.sha256).hexdigest()


def verify_webhook_signature(app_secret: str, body: bytes, header: str) -> bool:
    """X-Hub-Signature-256: 'sha256=<hex hmac of the raw body with the app secret>'."""
    if not app_secret or not header or not header.startswith("sha256="):
        return False
    want = hmac.new(app_secret.encode(), body or b"", hashlib.sha256).hexdigest()
    try:
        return hmac.compare_digest(want.encode(), header[7:].strip().lower().encode("ascii"))
    except (UnicodeEncodeError, TypeError):
        return False


# ------------------------------------------------------------------ errors
class GraphError(ConnectorError):
    """A Graph call failed. `definite` is True when Meta answered with an error
    object for a request it did not carry out (safe to report as 'not done');
    False when the outcome is UNKNOWN (network failure, timeout, 5xx), which
    for a write means the post MAY exist."""

    def __init__(self, message: str, *, code: int = 0, status: int = 0,
                 definite: bool = True, kind: str = "api"):
        super().__init__(message)
        self.code, self.status, self.definite, self.kind = code, status, definite, kind


class TokenInvalid(GraphError):
    pass


class RateLimited(GraphError):
    pass


class PermissionMissing(GraphError):
    pass


# ------------------------------------------------------------------ models
@dataclass
class Page:
    id: str
    name: str
    category: str = ""
    tasks: list = field(default_factory=list)

    def can(self, task: str) -> bool:
        return task in (self.tasks or [])


@dataclass
class Post:
    id: str
    message: str = ""
    created_time: str = ""
    permalink_url: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


# ------------------------------------------------------------------ client
class GraphClient:
    """`http` is a requests-like session (request(method, url, params=, data=,
    headers=, timeout=)). The token goes in the Authorization header, never in
    a URL, so it cannot end up in a proxy or error log."""

    def __init__(self, version: str = DEFAULT_VERSION, http: Any = None,
                 sleep: Callable[[float], None] = time.sleep,
                 app_secret: "Optional[str] | Callable[[], Optional[str]]" = None):
        if not _VER_RE.fullmatch(version or ""):
            raise ValueError("Graph API version must look like v26.0")
        self.version = version
        self._http = http
        self._sleep = sleep
        self._app_secret = app_secret

    def _session(self):
        if self._http is None:
            import requests
            self._http = requests.Session()
        return self._http

    def url(self, path: str) -> str:
        parts = [p for p in str(path).strip("/").split("/") if p]
        if not parts:
            raise ValueError("empty Graph path")
        return f"{GRAPH_HOST}/{self.version}/" + "/".join(seg(p, "path") for p in parts)

    def _raise_for(self, r) -> None:
        try:
            body = r.json()
        except Exception:
            body = {}
        err = body.get("error") if isinstance(body, dict) else None
        if not isinstance(err, dict):
            # No Meta error object: outcome unknown for 5xx, plain failure otherwise.
            raise GraphError(f"Meta API HTTP {r.status_code}", status=r.status_code,
                             definite=r.status_code < 500, kind="http")
        try:
            code = int(err.get("code") or 0)
        except (TypeError, ValueError):
            code = 0
        msg = _redact(str(err.get("message") or ""))[:160]
        if code in _TOKEN_CODES or r.status_code == 401:
            raise TokenInvalid(f"Meta rejected the access token (code {code}); it may be "
                               f"expired or revoked - reconnect with scripts/connect_meta.py",
                               code=code, status=r.status_code, kind="token")
        if code in _RATE_CODES:
            raise RateLimited(f"Meta rate limit reached (code {code}); try again later",
                              code=code, status=r.status_code, kind="rate")
        if code in _PERM_CODES:
            raise PermissionMissing(f"Meta refused: missing permission (code {code}) {msg}".strip(),
                                    code=code, status=r.status_code, kind="permission")
        raise GraphError(f"Meta API error {r.status_code}/{code} {msg}".strip(), code=code,
                         status=r.status_code,
                         definite=r.status_code < 500 and code not in _TRANSIENT_CODES)

    def call(self, method: str, path: str, token: str, *, params: Optional[dict] = None,
             data: Optional[dict] = None) -> dict:
        method = method.upper()
        url = self.url(path)
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        params = dict(params or {})
        secret = self._app_secret() if callable(self._app_secret) else self._app_secret
        if secret and token:
            params["appsecret_proof"] = appsecret_proof(token, secret)
        # Only reads are retried: a repeated POST could publish twice.
        attempts = MAX_READ_RETRIES if method == "GET" else 1
        last: Optional[GraphError] = None
        for i in range(attempts):
            try:
                r = self._session().request(method, url, params=params, data=data,
                                            headers=headers, timeout=HTTP_TIMEOUT_S)
            except Exception as e:
                last = GraphError(f"network error talking to Meta: {e.__class__.__name__}",
                                  definite=False, kind="network")
            else:
                if r.status_code < 400:
                    try:
                        body = r.json() if getattr(r, "content", b"x") else {}
                    except Exception:
                        raise GraphError("Meta API returned non-JSON",
                                         definite=False, kind="http") from None
                    return body if isinstance(body, dict) else {"data": body}
                try:
                    self._raise_for(r)
                except (TokenInvalid, PermissionMissing):
                    raise
                except RateLimited as e:
                    last = e
                except GraphError as e:
                    if e.definite:
                        raise
                    last = e
            if i + 1 < attempts:
                self._sleep(min(8.0, 0.5 * (2 ** i)))
        assert last is not None
        raise last

    def paginate(self, path: str, token: str, *, params: Optional[dict] = None,
                 limit: int = 25) -> list[dict]:
        """Follow cursors (never the `next` URL, which embeds a token)."""
        out: list[dict] = []
        p = dict(params or {})
        p.setdefault("limit", min(100, max(1, limit)))
        for _ in range(MAX_PAGES):
            body = self.call("GET", path, token, params=p)
            out.extend(x for x in (body.get("data") or []) if isinstance(x, dict))
            after = ((body.get("paging") or {}).get("cursors") or {}).get("after")
            if len(out) >= limit or not after or not (body.get("paging") or {}).get("next"):
                break
            p["after"] = after
        return out[:limit]


# ------------------------------------------------------------------ OAuth
# Facebook Login, manually built flow (owner-run scripts/connect_meta.py only).
# The owner's OWN Meta app; the redirect URI must be registered in that app.
def build_auth_url(app_id: str, redirect_uri: str, state: str, permissions: list[str],
                   version: str = DEFAULT_VERSION) -> str:
    import urllib.parse
    q = {"client_id": app_id, "redirect_uri": redirect_uri, "state": state,
         "response_type": "code", "scope": ",".join(permissions)}
    return f"https://www.facebook.com/{version}/dialog/oauth?" + urllib.parse.urlencode(q)


def exchange_code(client: "GraphClient", app_id: str, app_secret: str, code: str,
                  redirect_uri: str) -> str:
    body = client.call("GET", "oauth/access_token", "", params={
        "client_id": app_id, "client_secret": app_secret, "redirect_uri": redirect_uri,
        "code": code})
    tok = str(body.get("access_token") or "")
    if not tok:
        raise ConnectorError("Meta returned no access token")
    return tok


def long_lived(client: "GraphClient", app_id: str, app_secret: str,
               short_token: str) -> tuple[str, float]:
    """Exchange a short-lived user token for a long-lived one (~60 days)."""
    body = client.call("GET", "oauth/access_token", "", params={
        "grant_type": "fb_exchange_token", "client_id": app_id,
        "client_secret": app_secret, "fb_exchange_token": short_token})
    tok = str(body.get("access_token") or "")
    if not tok:
        raise ConnectorError("Meta returned no long-lived token")
    try:
        exp = time.time() + int(body.get("expires_in") or 0) if body.get("expires_in") else 0.0
    except (TypeError, ValueError):
        exp = 0.0
    return tok, exp


def granted_permissions(client: "GraphClient", user_token: str) -> list[str]:
    rows = client.paginate("me/permissions", user_token, limit=100)
    return sorted(str(r.get("permission")) for r in rows if r.get("status") == "granted")


# ------------------------------------------------------------------ tokens
class MetaTokens:
    """Keychain-backed Meta credentials. `keychain` defaults to core.secrets."""

    def __init__(self, keychain: Any = None):
        self._kc = keychain
        self._session: dict[str, dict] = {}
        self._lock = threading.Lock()

    def _secrets(self):
        if self._kc is not None:
            return self._kc
        from core import secrets
        return secrets

    def _get(self, key: str) -> Optional[dict]:
        with self._lock:
            if key in self._session:
                return self._session[key]
        raw = self._secrets().keychain_get(key)
        if not raw:
            return None
        try:
            v = json.loads(raw)
            return v if isinstance(v, dict) else None
        except ValueError:
            return None

    def _put(self, key: str, value: dict) -> str:
        where = self._secrets().store_secret(key, json.dumps(value))
        with self._lock:
            if where != "keychain":
                # never fall back to a plaintext file for an account token
                self._secrets().keychain_delete(key)
                self._session[key] = value
                return "session"
            self._session.pop(key, None)
        return "keychain"

    def _del(self, key: str) -> None:
        self._secrets().keychain_delete(key)
        with self._lock:
            self._session.pop(key, None)

    # app credentials (the owner's OWN Meta app)
    def app(self) -> dict:
        a = self._get(APP_KEY) or {}
        if not a.get("app_id"):
            raise ConnectorError("no Meta app stored; run scripts/connect_meta.py")
        return {"app_id": str(a["app_id"]), "app_secret": str(a.get("app_secret") or "")}

    def save_app(self, app_id: str, app_secret: str) -> str:
        if not re.fullmatch(r"\d{5,25}", str(app_id or "")):
            raise ValueError("Meta app id must be digits")
        return self._put(APP_KEY, {"app_id": str(app_id), "app_secret": str(app_secret or "")})

    # user token
    def user(self) -> Optional[dict]:
        return self._get(USER_KEY)

    def save_user(self, token: str, expires_at: float, granted: list[str]) -> str:
        return self._put(USER_KEY, {"token": token, "expires_at": float(expires_at or 0),
                                    "granted": sorted(set(granted)), "at": int(time.time())})

    def granted(self) -> set:
        return set((self.user() or {}).get("granted") or [])

    def has(self, capability: str) -> bool:
        return all(p in self.granted() for p in PERMISSIONS[capability])

    def user_expired(self, now: Optional[float] = None) -> bool:
        u = self.user() or {}
        exp = float(u.get("expires_at") or 0)
        return bool(exp) and (now or time.time()) >= exp

    # page tokens
    def pages(self) -> dict:
        return (self._get(PAGES_KEY) or {}).get("pages") or {}

    def save_pages(self, pages: dict) -> str:
        return self._put(PAGES_KEY, {"pages": pages, "at": int(time.time())})

    def page_token(self, page_id: str) -> str:
        rec = self.pages().get(str(page_id))
        if not rec or not rec.get("token"):
            raise ConnectorError(f"no access to Page {page_id}; run refresh_pages or reconnect")
        return str(rec["token"])

    def forget(self, include_app: bool = False) -> None:
        for k in (USER_KEY, PAGES_KEY) + ((APP_KEY,) if include_app else ()):
            self._del(k)

    def connected(self) -> bool:
        return bool((self.user() or {}).get("token"))


# ------------------------------------------------------------------ provider
class MetaPages:
    name = "meta"

    def __init__(self, tokens: MetaTokens, client: Optional[GraphClient] = None,
                 version: str = DEFAULT_VERSION):
        self.tokens = tokens
        if client is None:
            def _secret() -> Optional[str]:
                # Read at call time, so a secret rotated by connect_meta.py in
                # another process is picked up without a restart.
                try:
                    return tokens.app().get("app_secret") or None
                except ConnectorError:
                    return None
            client = GraphClient(version, app_secret=_secret)
        self.client = client

    def need(self, capability: str) -> None:
        if not self.tokens.connected():
            raise ConnectorError("Facebook is not connected; run scripts/connect_meta.py")
        if self.tokens.user_expired():
            raise TokenInvalid("the Meta user token has expired; reconnect with "
                               "scripts/connect_meta.py", kind="token")
        missing = [p for p in PERMISSIONS[capability] if p not in self.tokens.granted()]
        if missing:
            raise PermissionMissing(f"permission not granted: {', '.join(missing)} "
                                    f"(capability {capability}); reconnect with it",
                                    kind="permission")

    def status(self) -> dict:
        u = self.tokens.user() or {}
        exp = float(u.get("expires_at") or 0)
        return {"provider": "meta", "connected": self.tokens.connected(), "validated": False,
                "api_version": self.client.version,
                "granted": ",".join(sorted(self.tokens.granted())) or "none",
                "user_token_expires": (time.strftime("%Y-%m-%d", time.localtime(exp))
                                       if exp else "unknown"),
                "pages": len(self.tokens.pages())}

    def list_pages(self) -> list[Page]:
        return [Page(id=pid, name=str(r.get("name", "")), category=str(r.get("category", "")),
                     tasks=list(r.get("tasks") or []))
                for pid, r in sorted(self.tokens.pages().items())]

    def get_page(self, page_id: str) -> Page:
        for p in self.list_pages():
            if p.id == str(page_id):
                return p
        raise ConnectorError(f"Page {page_id} is not among the connected Pages")

    def refresh_pages(self) -> list[Page]:
        """GET /me/accounts with the user token: Pages the owner granted, their
        tasks and Page tokens. Stored in the Keychain; tokens never returned."""
        self.need("pages.read")
        u = self.tokens.user() or {}
        rows = self.client.paginate("me/accounts", str(u.get("token", "")),
                                    params={"fields": "id,name,category,tasks,access_token"},
                                    limit=100)
        pages = {}
        for r in rows:
            try:
                pid = seg(str(r.get("id", "")), "page id")
            except ValueError:
                continue
            pages[pid] = {"name": str(r.get("name", ""))[:120],
                          "category": str(r.get("category", ""))[:80],
                          "tasks": [str(t) for t in (r.get("tasks") or [])][:20],
                          "token": str(r.get("access_token", ""))}
        self.tokens.save_pages(pages)
        return self.list_pages()

    def page_info(self, page_id: str) -> dict:
        self.need("pages.read")
        pid = seg(page_id, "page id")
        return self.client.call("GET", pid, self.tokens.page_token(pid),
                                params={"fields": "id,name,category,link,about,followers_count"})

    def list_posts(self, page_id: str, limit: int = 10) -> list[Post]:
        self.need("pages.read")
        pid = seg(page_id, "page id")
        rows = self.client.paginate(f"{pid}/posts", self.tokens.page_token(pid),
                                    params={"fields": "id,message,created_time,permalink_url"},
                                    limit=max(1, min(int(limit), 50)))
        return [Post(id=str(r.get("id", "")), message=str(r.get("message", "")),
                     created_time=str(r.get("created_time", "")),
                     permalink_url=str(r.get("permalink_url", ""))) for r in rows]

    def get_post(self, page_id: str, post_id: str) -> Post:
        self.need("pages.read")
        pid = seg(page_id, "page id")
        r = self.client.call("GET", seg(post_id, "post id"), self.tokens.page_token(pid),
                             params={"fields": "id,message,created_time,permalink_url"})
        return Post(id=str(r.get("id", "")), message=str(r.get("message", "")),
                    created_time=str(r.get("created_time", "")),
                    permalink_url=str(r.get("permalink_url", "")))

    def publish(self, page_id: str, message: str, link: str = "") -> str:
        """POST /{page-id}/feed. Never retried (a retry could post twice);
        a GraphError with definite=False means the post MAY exist."""
        self.need("pages.publish")
        pid = seg(page_id, "page id")
        page = self.get_page(pid)
        if not page.can("CREATE_CONTENT"):
            raise PermissionMissing(f"your role on Page '{page.name}' does not include "
                                    f"CREATE_CONTENT", kind="permission")
        data = {"message": message}
        if link:
            data["link"] = link
        body = self.client.call("POST", f"{pid}/feed", self.tokens.page_token(pid), data=data)
        post_id = str(body.get("id") or "")
        if not post_id:
            raise GraphError("Meta returned no post id; the outcome is UNKNOWN",
                             definite=False, kind="http")
        return post_id

    def insights(self, page_id: str, metrics: list[str], period: str = "day") -> list[dict]:
        self.need("pages.insights")
        pid = seg(page_id, "page id")
        ms = [seg(m, "metric") for m in metrics][:10]
        if period not in ("day", "week", "days_28"):
            raise ValueError("period must be day | week | days_28")
        body = self.client.call("GET", f"{pid}/insights", self.tokens.page_token(pid),
                                params={"metric": ",".join(ms), "period": period})
        out = []
        for row in body.get("data") or []:
            vals = row.get("values") or []
            out.append({"metric": str(row.get("name", "")), "period": str(row.get("period", "")),
                        "values": [{"value": v.get("value"), "end_time": v.get("end_time", "")}
                                   for v in vals[-7:] if isinstance(v, dict)]})
        return out

    def revoke(self) -> bool:
        """DELETE /me/permissions (de-authorize the app), then forget locally.
        Local removal happens even if Meta is unreachable."""
        ok = True
        u = self.tokens.user() or {}
        if u.get("token"):
            try:
                self.client.call("DELETE", "me/permissions", str(u["token"]))
            except ConnectorError:
                ok = False
        self.tokens.forget()
        return ok
