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


def load_config(path: Optional[Path] = None) -> dict:
    try:
        data = json.loads((path or CONFIG_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    mail = data.get("mail") if data.get("mail") in MAIL_CHOICES else "none"
    cal = data.get("calendar") if data.get("calendar") in CAL_CHOICES else "none"
    return {"mail": mail, "calendar": cal}


def save_config(mail: str, calendar: str, path: Optional[Path] = None) -> None:
    if mail not in MAIL_CHOICES or calendar not in CAL_CHOICES:
        raise ValueError("unknown provider")
    p = path or CONFIG_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"mail": mail, "calendar": calendar}, indent=1), encoding="utf-8")
    reset()


def tokens():
    global _tokens
    with _lock:
        if _tokens is None:
            from core.connectors.oauth import TokenManager
            _tokens = TokenManager()
        return _tokens


def reset() -> None:
    global _tokens
    with _lock:
        _cache.clear()
        _tokens = None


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
