"""
core/connectors - external account connectors (Phase 5 / P5-01, P5-02).

Which provider serves each capability is the owner's choice, stored in
memory/connectors.json:

    {"mail": "none" | "sandbox" | "gmail",
     "calendar": "none" | "sandbox" | "google"}

The default is "none" (not connected): JARVIS never shows sandbox data as if
it were the owner's inbox, and never reaches Google until the owner has run
scripts/connect_google.py.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Optional

from core.connectors.base import NotConnected

_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_PATH = _ROOT / "memory" / "connectors.json"
SANDBOX_PATH = _ROOT / "memory" / "connectors" / "sandbox.json"

MAIL_CHOICES = ("none", "sandbox", "gmail")
CAL_CHOICES = ("none", "sandbox", "google")

_lock = threading.Lock()
_cache: dict = {}
_tokens = None


def _raw(path: Optional[Path] = None) -> dict:
    try:
        data = json.loads((path or CONFIG_PATH).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_config(path: Optional[Path] = None) -> dict:
    data = _raw(path)
    mail = data.get("mail") if data.get("mail") in MAIL_CHOICES else "none"
    cal = data.get("calendar") if data.get("calendar") in CAL_CHOICES else "none"
    return {"mail": mail, "calendar": cal}


_wlock = threading.Lock()


def _update(changes: dict, path: Optional[Path] = None) -> None:
    """Read-merge-write under a lock, replaced atomically (a reader never sees
    a half-written file)."""
    import os
    p = path or CONFIG_PATH
    with _wlock:
        data = {**_raw(path), **changes}
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, p)
    reset()


def save_config(mail: str, calendar: str, path: Optional[Path] = None) -> None:
    if mail not in MAIL_CHOICES or calendar not in CAL_CHOICES:
        raise ValueError("unknown provider")
    # Keep the other connectors' keys (facebook ...) untouched.
    _update({"mail": mail, "calendar": calendar}, path)


# ------------------------------------------------------------------ facebook
FB_CHOICES = ("none", "sandbox", "meta")


def facebook_config(path: Optional[Path] = None) -> dict:
    """{"facebook": none|sandbox|meta, "facebook_page": id|"",
        "facebook_dry_run": bool (default True), "facebook_api_version": "v26.0",
        "facebook_max_posts_per_hour": int (default 3)}"""
    from core.connectors.meta import DEFAULT_VERSION, _VER_RE
    d = _raw(path)
    ver = str(d.get("facebook_api_version") or DEFAULT_VERSION)
    try:
        per_hour = max(0, min(int(d.get("facebook_max_posts_per_hour", 3)), 20))
    except (TypeError, ValueError):
        per_hour = 3
    return {"facebook": d.get("facebook") if d.get("facebook") in FB_CHOICES else "none",
            "facebook_page": str(d.get("facebook_page") or ""),
            # Dry run stays ON unless the owner explicitly writes false.
            "facebook_dry_run": d.get("facebook_dry_run") is not False,
            "facebook_api_version": ver if _VER_RE.fullmatch(ver) else DEFAULT_VERSION,
            "facebook_max_posts_per_hour": per_hour}


def save_facebook(path: Optional[Path] = None, **changes) -> dict:
    allowed = {"facebook", "facebook_page", "facebook_dry_run", "facebook_api_version",
               "facebook_max_posts_per_hour"}
    bad = set(changes) - allowed
    if bad:
        raise ValueError(f"unknown facebook setting(s): {sorted(bad)}")
    if "facebook" in changes and changes["facebook"] not in FB_CHOICES:
        raise ValueError("unknown provider")
    _update(changes, path)
    return facebook_config(path)


FB_SANDBOX_PATH = _ROOT / "memory" / "connectors" / "facebook_sandbox.json"
_meta_tokens = None


def meta_tokens():
    global _meta_tokens
    with _lock:
        if _meta_tokens is None:
            from core.connectors.meta import MetaTokens
            _meta_tokens = MetaTokens()
        return _meta_tokens


def facebook():
    cfg = facebook_config()
    choice = (cfg["facebook"], cfg["facebook_api_version"])
    with _lock:
        if _cache.get("facebook", (None,))[0] == choice:
            return _cache["facebook"][1]
    if choice[0] == "sandbox":
        from core.connectors.meta_sandbox import SandboxPages
        prov = SandboxPages(FB_SANDBOX_PATH)
    elif choice[0] == "meta":
        from core.connectors.meta import MetaPages
        prov = MetaPages(meta_tokens(), version=choice[1])
    else:
        raise NotConnected("Facebook is not connected. Run scripts/connect_meta.py "
                           "(or `scripts/connect_meta.py --sandbox` to try it with test Pages)")
    with _lock:
        _cache["facebook"] = (choice, prov)
    return prov


def tokens():
    global _tokens
    with _lock:
        if _tokens is None:
            from core.connectors.oauth import TokenManager
            _tokens = TokenManager()
        return _tokens


def reset() -> None:
    global _tokens, _meta_tokens
    with _lock:
        _cache.clear()
        _tokens = None
        _meta_tokens = None


def mail():
    choice = load_config()["mail"]
    with _lock:
        if _cache.get("mail", (None,))[0] == choice:
            return _cache["mail"][1]
    if choice == "sandbox":
        from core.connectors.sandbox import SandboxMail
        prov = SandboxMail(SANDBOX_PATH)
    elif choice == "gmail":
        from core.connectors.google import GmailProvider
        prov = GmailProvider(tokens())
    else:
        raise NotConnected("mail is not connected. Run scripts/connect_google.py "
                           "(or set mode 'sandbox' to try it with test data)")
    with _lock:
        _cache["mail"] = (choice, prov)
    return prov


def calendar():
    choice = load_config()["calendar"]
    with _lock:
        if _cache.get("calendar", (None,))[0] == choice:
            return _cache["calendar"][1]
    if choice == "sandbox":
        from core.connectors.sandbox import SandboxCalendar
        prov = SandboxCalendar(SANDBOX_PATH)
    elif choice == "google":
        from core.connectors.google import GoogleCalendarProvider
        prov = GoogleCalendarProvider(tokens())
    else:
        raise NotConnected("Google Calendar is not connected. Run scripts/connect_google.py "
                           "(the macOS Calendar app stays available through calendar_manager)")
    with _lock:
        _cache["calendar"] = (choice, prov)
    return prov
