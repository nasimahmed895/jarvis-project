"""
actions/google_calendar.py - Google Calendar through the provider layer
(Phase 5 / P5-02).

  status            provider and granted permissions
  list              events in a window              (LVL1, output is UNTRUSTED)
  free_slots        proposals for a meeting time     (LVL1, computes only)
  create / update   change the real calendar         (LVL3, owner on the HUD)

Invitations are never emailed by JARVIS (sendUpdates=none). The HUD shows
the exact event (and, for update, the current values next to the change).
"""
from __future__ import annotations

import datetime as _dt

from core import approval as _approval
from core import connectors as _conn
from core.connectors.base import (ConnectorError, Event, check_addresses, check_header,
                                  iso, parse_time, propose_slots)
from core.tool_result import failed


def _window(p: dict, default_days: int = 7) -> tuple[str, str]:
    start = parse_time(str(p.get("start"))) if p.get("start") else _dt.datetime.now().astimezone()
    try:
        days = max(1, min(int(p.get("days") or default_days), 31))
    except (TypeError, ValueError):
        days = default_days
    end = parse_time(str(p.get("end"))) if p.get("end") else start + _dt.timedelta(days=days)
    return iso(start), iso(end)


def _fmt(e: Event) -> str:
    loc = f" @ {e.location[:60]}" if e.location else ""
    return f"[{e.id}] {e.start} - {e.end}  {e.title[:80]}{loc}"


def google_calendar(parameters: dict | None = None, **_kw) -> str:
    p = parameters or {}
    action = str(p.get("action") or "list").lower().strip()
    try:
        if action == "status":
            try:
                st = _conn.calendar().status()
            except ConnectorError as e:
                return f"Calendar: not connected. {e}"
            return "Calendar: " + ", ".join(f"{k}={v}" for k, v in st.items())
        prov = _conn.calendar()
        if action == "list":
            a, b = _window(p)
            evs = prov.list_events(a, b)
            return "\n".join(_fmt(e) for e in evs[:50]) if evs else f"No events between {a} and {b}."
        if action == "free_slots":
            a, b = _window(p, 5)
            dur = int(p.get("duration_min") or 30)
            slots = propose_slots(prov.busy(a, b), a, b, dur)
            if not slots:
                return "No free slot in working hours (09:00-17:00, weekdays) in that window."
            return ("Proposed times (nothing was booked):\n"
                    + "\n".join(f"  {s} - {e}" for s, e in slots))
        if action == "create":
            title = check_header(str(p.get("title") or ""), "title")
            if not title:
                return "An event needs a title."
            start = parse_time(str(p.get("start") or ""))
            end = (parse_time(str(p["end"])) if p.get("end")
                   else start + _dt.timedelta(minutes=int(p.get("duration_min") or 60)))
            if end <= start:
                return "The end must be after the start."
            attendees = [a for a in check_addresses(str(p.get("attendees") or ""),
                                                    required=False).split(", ") if a]
            ev = Event(id="", title=title, start=iso(start), end=iso(end),
                       location=check_header(str(p.get("location") or ""), "location"),
                       description=str(p.get("description") or "")[:4000], attendees=attendees)
            detail = (f"Provider: {prov.name}\n{ev.title}\n{ev.start} - {ev.end}"
                      + (f"\nWhere: {ev.location}" if ev.location else "")
                      + (f"\nAttendees (not emailed): {', '.join(attendees)}" if attendees else ""))
            return _approval.require("google_calendar", {**p, "action": "create"},
                                     title="Add calendar event", detail=detail,
                                     run=lambda: "Created: " + _fmt(prov.create_event(ev)))
        if action == "update":
            eid = str(p.get("id") or "").strip()
            if not eid:
                return "update needs the event id from 'list'."
            cur = prov.get_event(eid)
            changes: dict = {}
            if p.get("title"):
                changes["title"] = check_header(str(p["title"]), "title")
            for k in ("start", "end"):
                if p.get(k):
                    changes[k] = iso(parse_time(str(p[k])))
            if p.get("location") is not None and p.get("location") != "":
                changes["location"] = check_header(str(p["location"]), "location")
            if not changes:
                return "Nothing to change (title, start, end or location)."
            s = parse_time(changes.get("start", cur.start))
            e = parse_time(changes.get("end", cur.end))
            if e <= s:
                return "The end must be after the start."
            detail = (f"Provider: {prov.name}\nEvent: {cur.title} ({cur.start} - {cur.end})\n"
                      + "\n".join(f"{k}: {getattr(cur, k)!s} -> {v}" for k, v in changes.items()))
            return _approval.require("google_calendar", {**p, "action": "update"},
                                     title="Change calendar event", detail=detail,
                                     run=lambda: "Updated: " + _fmt(prov.update_event(eid, changes)))
        return "Unknown action. Use: status | list | free_slots | create | update."
    except ValueError as e:
        return f"Not done: {e}"
    except ConnectorError as e:
        return failed(f"Calendar error: {e}")


TOOL = {
    "name": "google_calendar",
    "description": (
        "The owner's Google Calendar through the official API (or the local sandbox). "
        "'list' shows events (start=..., days=...), 'free_slots' proposes meeting times "
        "without booking anything, 'create'/'update' change the calendar after the owner "
        "approves on screen. Times: YYYY-MM-DD HH:MM local, resolve 'tomorrow' first. "
        "Invitations are never emailed. For the macOS Calendar app use calendar_manager."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["status", "list", "free_slots", "create", "update"]},
            "id": {"type": "STRING", "description": "Event id (update)."},
            "title": {"type": "STRING"},
            "start": {"type": "STRING", "description": "YYYY-MM-DD HH:MM (local) or ISO 8601."},
            "end": {"type": "STRING"},
            "days": {"type": "INTEGER", "description": "Window length for list/free_slots."},
            "duration_min": {"type": "INTEGER", "description": "Meeting length (free_slots/create)."},
            "location": {"type": "STRING"},
            "description": {"type": "STRING"},
            "attendees": {"type": "STRING", "description": "Comma-separated addresses (not emailed)."},
        },
        "required": ["action"],
    },
    "handler": google_calendar,
}
