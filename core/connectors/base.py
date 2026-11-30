"""
core/connectors/base.py - provider-neutral mail and calendar model (Phase 5).

Tools (actions/gmail.py, actions/google_calendar.py) talk only to these
interfaces. A provider is either:

  * SandboxMail / SandboxCalendar - local JSON test data, never the network;
  * GmailProvider / GoogleCalendarProvider - official Google REST APIs with
    the owner's own OAuth token (core/connectors/oauth.py).

`status()` always says which one is active. A Google provider reports
`validated: False` until the owner has run the live checks in the validation
register; code never marks a connector validated by itself.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Protocol


class ConnectorError(Exception):
    """A provider call failed (network, auth, quota, bad id). The message is
    safe to show: it never contains a token."""


class NotConnected(ConnectorError):
    """No provider is configured for this capability."""


@dataclass
class Message:
    id: str
    sender: str
    subject: str
    date: str
    snippet: str = ""
    body: str = ""
    to: str = ""
    unread: bool = False
    thread_id: str = ""


@dataclass
class Draft:
    id: str
    to: str
    subject: str
    body: str
    cc: str = ""
    bcc: str = ""
    reply_to: str = ""
    # Non-empty when the draft holds something the HUD cannot show faithfully
    # (attachments, HTML, several text parts): such a draft is never sent by
    # JARVIS (review M1).
    unsendable: str = ""
    # sha256 of the provider's FULL raw message when available (Gmail).
    raw_sha: str = ""

    def fingerprint(self) -> str:
        """Hash of exactly what would be sent; the HUD approval is bound to it.
        For Gmail this is the hash of the complete raw RFC 822 message, so
        any header, part or attachment change is detected."""
        if self.raw_sha:
            return self.raw_sha
        h = hashlib.sha256()
        for part in (self.to, self.cc, self.bcc, self.reply_to, self.subject, self.body):
            h.update(part.encode("utf-8"))
            h.update(b"\x00")
        return h.hexdigest()


@dataclass
class Event:
    id: str
    title: str
    start: str                       # ISO 8601 with offset
    end: str
    location: str = ""
    description: str = ""
    attendees: list = field(default_factory=list)
    calendar: str = "primary"

    def to_dict(self) -> dict:
        return asdict(self)


class MailProvider(Protocol):
    name: str

    def status(self) -> dict: ...
    def list_messages(self, query: str = "", limit: int = 10) -> list[Message]: ...
    def get_message(self, msg_id: str) -> Message: ...
    def create_draft(self, to: str, subject: str, body: str, cc: str = "") -> Draft: ...
    def get_draft(self, draft_id: str) -> Draft: ...
    def send_draft(self, draft_id: str) -> str: ...


class CalendarProvider(Protocol):
    name: str

    def status(self) -> dict: ...
    def list_events(self, start: str, end: str) -> list[Event]: ...
    def get_event(self, event_id: str) -> Event: ...
    def busy(self, start: str, end: str) -> list[tuple[str, str]]: ...
    def create_event(self, ev: Event) -> Event: ...
    def update_event(self, event_id: str, changes: dict) -> Event: ...


# ------------------------------------------------------------------ validation
_ADDR_RE = re.compile(r"^[^@\s<>,;\"']+@[^@\s<>,;\"']+\.[^@\s<>,;\"']+$")


def check_addresses(value: str, *, required: bool = True) -> str:
    """Comma-separated plain addresses only. Rejects header injection (CR/LF),
    display-name tricks and anything that is not an address."""
    value = (value or "").strip()
    if not value:
        if required:
            raise ValueError("a recipient address is required")
        return ""
    if "\r" in value or "\n" in value:
        raise ValueError("addresses cannot contain line breaks")
    parts = [p.strip() for p in value.split(",") if p.strip()]
    if not parts or len(parts) > 20:
        raise ValueError("between 1 and 20 addresses")
    for p in parts:
        if not _ADDR_RE.match(p):
            raise ValueError(f"not a plain email address: {p[:60]!r}")
    return ", ".join(parts)


def check_header(value: str, name: str, limit: int = 250) -> str:
    value = (value or "").strip()
    if "\r" in value or "\n" in value:
        raise ValueError(f"{name} cannot contain line breaks")
    if len(value) > limit:
        raise ValueError(f"{name} is longer than {limit} characters")
    return value


def parse_time(value: str) -> _dt.datetime:
    """ISO 8601 or 'YYYY-MM-DD HH:MM' (local time). Always timezone-aware."""
    v = (value or "").strip()
    if not v:
        raise ValueError("a time is required")
    try:
        t = _dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"not a time: {v[:40]!r} (use YYYY-MM-DD HH:MM)") from None
    if t.tzinfo is None:
        t = t.astimezone()                     # local timezone
    return t


def iso(t: _dt.datetime) -> str:
    return t.isoformat(timespec="minutes")


# ------------------------------------------------------- scheduling proposals
def propose_slots(busy: list[tuple[str, str]], window_start: str, window_end: str,
                  duration_min: int = 30, *, day_start: int = 9, day_end: int = 17,
                  step_min: int = 30, limit: int = 5) -> list[tuple[str, str]]:
    """Free slots of `duration_min` inside working hours, avoiding every busy
    interval. Pure computation: proposing never writes anything."""
    if not 5 <= int(duration_min) <= 8 * 60:
        raise ValueError("duration must be 5-480 minutes")
    ws, we = parse_time(window_start), parse_time(window_end)
    if we <= ws:
        raise ValueError("the window end must be after its start")
    if (we - ws).days > 31:
        raise ValueError("the window can be at most 31 days")
    blocks = sorted((parse_time(a), parse_time(b)) for a, b in busy)
    dur = _dt.timedelta(minutes=int(duration_min))
    step = _dt.timedelta(minutes=step_min)
    # first step boundary at or after the window start
    t = ws.replace(second=0, microsecond=0)
    if t.minute % step_min:
        t += _dt.timedelta(minutes=step_min - t.minute % step_min)
    out: list[tuple[str, str]] = []
    while t + dur <= we and len(out) < limit:
        local = t.astimezone()
        end = t + dur
        in_hours = (local.weekday() < 5 and local.hour >= day_start
                    and (end.astimezone().hour < day_end
                         or (end.astimezone().hour == day_end and end.astimezone().minute == 0))
                    and end.astimezone().date() == local.date())
        if in_hours and not any(a < end and t < b for a, b in blocks):
            out.append((iso(t), iso(end)))
        t += step
    return out
