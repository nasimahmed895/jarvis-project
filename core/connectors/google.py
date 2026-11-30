"""
core/connectors/google.py - Gmail and Google Calendar over the official REST
APIs (Phase 5). No Google SDK: plain HTTPS through a requests-like session,
so the tests can replay recorded responses without any network.

NOT VALIDATED against a real account. Status always reports
`validated: False`; see JARVIS_VALIDATION_REGISTER.md (V5-xx).
"""
from __future__ import annotations

import base64
from email.message import EmailMessage
from typing import Any, Optional

from core.connectors.base import ConnectorError, Draft, Event, Message, parse_time
from core.connectors.oauth import HTTP_TIMEOUT_S, SCOPES, TokenManager

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
CAL = "https://www.googleapis.com/calendar/v3"


class _Api:
    def __init__(self, tokens: TokenManager, http: Any = None):
        self.tokens = tokens
        self._http = http

    def _session(self):
        if self._http is None:
            import requests
            self._http = requests.Session()
        return self._http

    def need(self, capability: str) -> None:
        if not self.tokens.has(capability):
            raise ConnectorError(f"permission not granted: {capability} "
                                 f"({SCOPES[capability].rsplit('/', 1)[-1]}); "
                                 f"reconnect with that capability")

    def call(self, method: str, url: str, *, params: Optional[dict] = None,
             json_body: Optional[dict] = None) -> dict:
        headers = {"Authorization": f"Bearer {self.tokens.access_token()}"}
        try:
            r = self._session().request(method, url, params=params, json=json_body,
                                        headers=headers, timeout=HTTP_TIMEOUT_S)
        except Exception as e:
            raise ConnectorError(f"network error: {e.__class__.__name__}") from None
        if r.status_code == 401:
            raise ConnectorError("Google rejected the access token; reconnect")
        if r.status_code == 404:
            raise ConnectorError("not found")
        if r.status_code >= 400:
            try:
                msg = str(r.json().get("error", {}).get("message", ""))[:100]
            except Exception:
                msg = ""
            raise ConnectorError(f"Google API error {r.status_code} {msg}".strip())
        try:
            return r.json() if r.content else {}
        except Exception:
            raise ConnectorError("Google API returned non-JSON") from None


def _hdr(payload: dict, name: str) -> str:
    for h in payload.get("headers") or []:
        if str(h.get("name", "")).lower() == name.lower():
            return str(h.get("value", ""))
    return ""


def _b64d(s: str) -> str:
    try:
        return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode("utf-8", "replace")
    except Exception:
        return ""


def _text_body(payload: dict) -> str:
    """First text/plain part (depth-first); HTML-only mail returns ''."""
    if payload.get("mimeType", "").startswith("text/plain"):
        return _b64d((payload.get("body") or {}).get("data", ""))
    for p in payload.get("parts") or []:
        t = _text_body(p)
        if t:
            return t
    return ""


class GmailProvider:
    name = "gmail"

    def __init__(self, tokens: TokenManager, http: Any = None):
        self.api = _Api(tokens, http)

    def status(self) -> dict:
        g = self.api.tokens.granted()
        return {"provider": "gmail", "connected": bool(self.api.tokens.stored()),
                "validated": False,
                "read": SCOPES["mail.read"] in g, "drafts": SCOPES["mail.draft"] in g}

    def list_messages(self, query: str = "", limit: int = 10) -> list[Message]:
        self.api.need("mail.read")
        res = self.api.call("GET", f"{GMAIL}/messages",
                            params={"q": query or "in:inbox", "maxResults": max(1, min(int(limit), 50))})
        out = []
        for ref in res.get("messages") or []:
            m = self.api.call("GET", f"{GMAIL}/messages/{_seg(ref['id'])}", params={
                "format": "metadata", "metadataHeaders": ["From", "To", "Subject", "Date"]})
            p = m.get("payload") or {}
            out.append(Message(id=m.get("id", ""), thread_id=m.get("threadId", ""),
                               sender=_hdr(p, "From"), to=_hdr(p, "To"), subject=_hdr(p, "Subject"),
                               date=_hdr(p, "Date"), snippet=m.get("snippet", ""),
                               unread="UNREAD" in (m.get("labelIds") or [])))
        return out

    def get_message(self, msg_id: str) -> Message:
        self.api.need("mail.read")
        m = self.api.call("GET", f"{GMAIL}/messages/{_seg(msg_id)}", params={"format": "full"})
        p = m.get("payload") or {}
        return Message(id=m.get("id", ""), thread_id=m.get("threadId", ""), sender=_hdr(p, "From"),
                       to=_hdr(p, "To"), subject=_hdr(p, "Subject"), date=_hdr(p, "Date"),
                       snippet=m.get("snippet", ""), body=_text_body(p),
                       unread="UNREAD" in (m.get("labelIds") or []))

    def create_draft(self, to: str, subject: str, body: str, cc: str = "") -> Draft:
        self.api.need("mail.draft")
        em = EmailMessage()
        em["To"] = to
        if cc:
            em["Cc"] = cc
        em["Subject"] = subject
        em.set_content(body)
        raw = base64.urlsafe_b64encode(em.as_bytes()).decode()
        res = self.api.call("POST", f"{GMAIL}/drafts", json_body={"message": {"raw": raw}})
        return Draft(id=res.get("id", ""), to=to, subject=subject, body=body, cc=cc)

    def get_draft(self, draft_id: str) -> Draft:
        """The draft as Gmail would send it (format=raw), parsed locally. The
        fingerprint covers the whole raw message (review M1)."""
        self.api.need("mail.draft")
        res = self.api.call("GET", f"{GMAIL}/drafts/{_seg(draft_id)}", params={"format": "raw"})
        raw_b64 = str((res.get("message") or {}).get("raw") or "")
        try:
            raw = base64.urlsafe_b64decode(raw_b64 + "=" * (-len(raw_b64) % 4))
        except Exception:
            raise ConnectorError("draft could not be decoded") from None
        return parse_raw_draft(res.get("id", draft_id), raw)

    def send_draft(self, draft_id: str) -> str:
        self.api.need("mail.draft")
        res = self.api.call("POST", f"{GMAIL}/drafts/send", json_body={"id": draft_id})
        return str(res.get("id", ""))


def parse_raw_draft(draft_id: str, raw: bytes) -> Draft:
    import email
    import hashlib
    from email import policy as _policy
    msg = email.message_from_bytes(raw, policy=_policy.default)
    texts, problems = [], []
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        if part.get_content_disposition() == "attachment" or part.get_filename():
            problems.append(f"attachment {str(part.get_filename() or ctype)[:60]}")
        elif ctype == "text/plain":
            texts.append(part.get_content())
        else:
            problems.append(f"{ctype} part")
    if len(texts) != 1:
        problems.append("no single plain-text body")
    h = lambda n: " ".join(str(msg.get(n, "")).split())          # noqa: E731
    return Draft(id=draft_id, to=h("To"), cc=h("Cc"), bcc=h("Bcc"), reply_to=h("Reply-To"),
                 subject=h("Subject"), body=texts[0] if len(texts) == 1 else "",
                 unsendable=", ".join(sorted(set(problems))),
                 raw_sha=hashlib.sha256(raw).hexdigest())


def _seg(v: str) -> str:
    """An id used as a URL path segment: Google ids are [A-Za-z0-9_-]."""
    v = str(v or "")
    if not v or not all(c.isalnum() or c in "_-" for c in v) or len(v) > 200:
        raise ConnectorError("invalid id")
    return v


def _ev(item: dict) -> Event:
    s, e = item.get("start") or {}, item.get("end") or {}
    return Event(id=item.get("id", ""), title=item.get("summary", "(no title)"),
                 start=s.get("dateTime") or s.get("date", ""), end=e.get("dateTime") or e.get("date", ""),
                 location=item.get("location", ""), description=item.get("description", ""),
                 attendees=[a.get("email", "") for a in item.get("attendees") or []])


def _body(ev_or_changes: dict) -> dict:
    out: dict = {}
    if "title" in ev_or_changes:
        out["summary"] = ev_or_changes["title"]
    for k in ("location", "description"):
        if k in ev_or_changes:
            out[k] = ev_or_changes[k]
    for k in ("start", "end"):
        if k in ev_or_changes:
            out[k] = {"dateTime": parse_time(ev_or_changes[k]).isoformat()}
    if "attendees" in ev_or_changes:
        out["attendees"] = [{"email": a} for a in ev_or_changes["attendees"]]
    return out


class GoogleCalendarProvider:
    name = "google"

    def __init__(self, tokens: TokenManager, http: Any = None, calendar_id: str = "primary"):
        self.api = _Api(tokens, http)
        self.cal = calendar_id

    def status(self) -> dict:
        g = self.api.tokens.granted()
        return {"provider": "google", "connected": bool(self.api.tokens.stored()),
                "validated": False,
                "read": SCOPES["calendar.read"] in g, "write": SCOPES["calendar.write"] in g}

    def list_events(self, start: str, end: str) -> list[Event]:
        self.api.need("calendar.read")
        res = self.api.call("GET", f"{CAL}/calendars/{self.cal}/events", params={
            "timeMin": parse_time(start).isoformat(), "timeMax": parse_time(end).isoformat(),
            "singleEvents": "true", "orderBy": "startTime", "maxResults": 100})
        return [_ev(i) for i in res.get("items") or []]

    def get_event(self, event_id: str) -> Event:
        self.api.need("calendar.read")
        return _ev(self.api.call("GET", f"{CAL}/calendars/{self.cal}/events/{_seg(event_id)}"))

    def busy(self, start: str, end: str) -> list[tuple[str, str]]:
        self.api.need("calendar.read")
        res = self.api.call("POST", f"{CAL}/freeBusy", json_body={
            "timeMin": parse_time(start).isoformat(), "timeMax": parse_time(end).isoformat(),
            "items": [{"id": self.cal}]})
        blocks = ((res.get("calendars") or {}).get(self.cal) or {}).get("busy") or []
        return [(b["start"], b["end"]) for b in blocks]

    def create_event(self, ev: Event) -> Event:
        self.api.need("calendar.write")
        # sendUpdates=none: JARVIS never emails invitations on the owner's behalf
        return _ev(self.api.call("POST", f"{CAL}/calendars/{self.cal}/events",
                                 params={"sendUpdates": "none"}, json_body=_body(ev.to_dict())))

    def update_event(self, event_id: str, changes: dict) -> Event:
        self.api.need("calendar.write")
        return _ev(self.api.call("PATCH", f"{CAL}/calendars/{self.cal}/events/{_seg(event_id)}",
                                 params={"sendUpdates": "none"}, json_body=_body(changes)))
