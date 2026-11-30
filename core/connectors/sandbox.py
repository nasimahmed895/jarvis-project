"""
core/connectors/sandbox.py - local test providers (Phase 5).

Everything lives in one JSON file. Nothing here touches the network:
"sending" a sandbox draft only moves it to the sandbox outbox. Used by the
automated tests, and by the owner to try the tools before connecting a
real account (`connectors.json` mode "sandbox"). Every status line says
SANDBOX so sandbox data can never be mistaken for a real inbox.
"""
from __future__ import annotations

import datetime as _dt
import itertools
import json
import threading
from pathlib import Path

from core.connectors.base import (ConnectorError, Draft, Event, Message, iso,
                                  parse_time)

_lock = threading.Lock()


class _Store:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError) as e:
            raise ConnectorError(f"sandbox data unreadable: {e.__class__.__name__}") from None
        for k in ("messages", "drafts", "outbox", "events"):
            data.setdefault(k, [])
        data.setdefault("seq", 1)
        return data

    def save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    @staticmethod
    def next_id(data: dict, prefix: str) -> str:
        n = int(data.get("seq", 1))
        data["seq"] = n + 1
        return f"{prefix}{n}"


class SandboxMail:
    name = "sandbox"

    def __init__(self, path: Path):
        self._s = _Store(path)

    def status(self) -> dict:
        return {"provider": "sandbox", "connected": True, "validated": False,
                "note": "SANDBOX: local test data, nothing is sent"}

    def list_messages(self, query: str = "", limit: int = 10) -> list[Message]:
        with _lock:
            msgs = self._s.load()["messages"]
        q = (query or "").lower().strip()
        if q == "is:unread":
            msgs = [m for m in msgs if m.get("unread")]
        elif q:
            msgs = [m for m in msgs if q in (m.get("subject", "") + " " + m.get("sender", "")
                                             + " " + m.get("body", "")).lower()]
        msgs = sorted(msgs, key=lambda m: m.get("date", ""), reverse=True)
        return [Message(**{k: m.get(k, "") for k in ("id", "sender", "subject", "date")},
                        snippet=m.get("body", "")[:120], unread=bool(m.get("unread")))
                for m in msgs[:max(1, min(int(limit), 50))]]

    def get_message(self, msg_id: str) -> Message:
        with _lock:
            for m in self._s.load()["messages"]:
                if m.get("id") == msg_id:
                    return Message(id=m["id"], sender=m.get("sender", ""), subject=m.get("subject", ""),
                                   date=m.get("date", ""), body=m.get("body", ""), to=m.get("to", ""),
                                   unread=bool(m.get("unread")))
        raise ConnectorError(f"no message with id {msg_id!r}")

    def create_draft(self, to: str, subject: str, body: str, cc: str = "") -> Draft:
        with _lock:
            data = self._s.load()
            d = Draft(self._s.next_id(data, "d"), to, subject, body, cc)
            data["drafts"].append(d.__dict__)
            self._s.save(data)
        return d

    def get_draft(self, draft_id: str) -> Draft:
        with _lock:
            for d in self._s.load()["drafts"]:
                if d.get("id") == draft_id:
                    return Draft(**d)
        raise ConnectorError(f"no draft with id {draft_id!r}")

    def send_draft(self, draft_id: str) -> str:
        with _lock:
            data = self._s.load()
            for i, d in enumerate(data["drafts"]):
                if d.get("id") == draft_id:
                    data["drafts"].pop(i)
                    sent_id = self._s.next_id(data, "s")
                    data["outbox"].append({**d, "sent_id": sent_id,
                                           "at": _dt.datetime.now().isoformat(timespec="seconds")})
                    self._s.save(data)
                    return sent_id
        raise ConnectorError(f"no draft with id {draft_id!r}")


class SandboxCalendar:
    name = "sandbox"

    def __init__(self, path: Path):
        self._s = _Store(path)

    def status(self) -> dict:
        return {"provider": "sandbox", "connected": True, "validated": False,
                "note": "SANDBOX: local test calendar"}

    def list_events(self, start: str, end: str) -> list[Event]:
        a, b = parse_time(start), parse_time(end)
        with _lock:
            evs = self._s.load()["events"]
        out = [Event(**e) for e in evs
               if parse_time(e["start"]) < b and a < parse_time(e["end"])]
        return sorted(out, key=lambda e: parse_time(e.start))

    def get_event(self, event_id: str) -> Event:
        with _lock:
            for e in self._s.load()["events"]:
                if e.get("id") == event_id:
                    return Event(**e)
        raise ConnectorError(f"no event with id {event_id!r}")

    def busy(self, start: str, end: str) -> list[tuple[str, str]]:
        return [(e.start, e.end) for e in self.list_events(start, end)]

    def create_event(self, ev: Event) -> Event:
        with _lock:
            data = self._s.load()
            ev.id = self._s.next_id(data, "e")
            data["events"].append(ev.to_dict())
            self._s.save(data)
        return ev

    def update_event(self, event_id: str, changes: dict) -> Event:
        with _lock:
            data = self._s.load()
            for e in data["events"]:
                if e.get("id") == event_id:
                    e.update({k: v for k, v in changes.items() if k in Event.__dataclass_fields__
                              and k != "id"})
                    self._s.save(data)
                    return Event(**e)
        raise ConnectorError(f"no event with id {event_id!r}")


def seed(path: Path, today: _dt.date | None = None) -> None:
    """Small, clearly fake data set for trying the tools (owner-run only)."""
    today = today or _dt.date.today()
    t9 = _dt.datetime.combine(today, _dt.time(9)).astimezone()
    ids = itertools.count(1)
    data = {"seq": 100, "drafts": [], "outbox": [], "messages": [
        {"id": f"m{next(ids)}", "sender": "alice@example.com", "to": "me@example.com",
         "subject": "[SANDBOX] Project kickoff", "date": iso(t9), "unread": True,
         "body": "Can we meet this week to plan the kickoff?"},
        {"id": f"m{next(ids)}", "sender": "billing@example.com", "to": "me@example.com",
         "subject": "[SANDBOX] Invoice 1042", "date": iso(t9 - _dt.timedelta(days=1)),
         "unread": False, "body": "Invoice 1042 is attached."},
    ], "events": [
        {"id": "e1", "title": "[SANDBOX] Standup", "start": iso(t9 + _dt.timedelta(hours=1)),
         "end": iso(t9 + _dt.timedelta(hours=1, minutes=15)), "location": "", "description": "",
         "attendees": [], "calendar": "primary"},
    ]}
    _Store(path).save(data)
