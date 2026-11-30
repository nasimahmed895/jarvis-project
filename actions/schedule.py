"""
actions/schedule.py - recurring and one-off goals that run on their own
(Phase 1 / P1.2).

A schedule fires a DELEGATED goal (core.goal_runner.scheduled_fire): criteria
-> plan -> worker -> verified report. Fired goals run UNATTENDED, so every
gated step still parks for the owner's HUD approval; nothing here bypasses
the central policy. Safety floors (core.scheduler): at most one fire every
5 minutes per schedule, at most 50 schedules. The killswitch pauses all
firing.

Actions: add | list | remove | enable | disable | history
"""
from __future__ import annotations

import datetime as _dt

from core.refusal import refused as _refused

_MAX_GOAL = 2000


def _sched():
    from core import scheduler
    return scheduler.get_scheduler()


def _fmt_ts(ts) -> str:
    try:
        return _dt.datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return "-"


def _parse_at(value: str) -> float:
    v = str(value or "").strip()
    if not v:
        raise ValueError("`at` is required for a one-off schedule (ISO 8601, e.g. 2026-12-01T08:00)")
    dt = _dt.datetime.fromisoformat(v)
    return dt.timestamp()


def schedule(parameters: dict, player=None, **_kw) -> str:
    p = parameters or {}
    action = str(p.get("action") or "list").lower().strip()
    sc = _sched()
    if sc is None:
        return _refused("the scheduler is not running yet (it starts with the first "
                        "live session); nothing was scheduled")

    if action == "list":
        rows = sc.list()
        if not rows:
            return "No schedules."
        lines = []
        for r in rows:
            when = r["cron_expr"] or (f"every {float(r['interval_s'])/60:.0f} min"
                                      if r["interval_s"] else f"once at {_fmt_ts(r['run_at'])}")
            state = "on" if r["enabled"] else "off"
            lines.append(f"#{r['id']} [{state}] {r['name'] or '-'} — {when} — next "
                         f"{_fmt_ts(r['next_run_at'])} — goal: {r['goal'][:80]}")
        return "\n".join(lines)

    if action == "history":
        sid = p.get("id")
        rows = sc.history(int(sid) if sid not in (None, "") else None,
                          limit=min(int(p.get("limit") or 20), 100))
        if not rows:
            return "No fires recorded."
        return "\n".join(f"{_fmt_ts(r['created_at'])} schedule #{r['schedule_id']}: "
                         f"{r['status']} {r['ref'] or ''} {r['detail'] or ''}".rstrip()
                         for r in rows)

    if action in ("remove", "enable", "disable"):
        try:
            sid = int(p.get("id"))
        except (TypeError, ValueError):
            return "Parameter `id` (schedule number) is required."
        if sc.get(sid) is None:
            return f"No schedule #{sid}."
        if action == "remove":
            sc.remove(sid)
            return f"Schedule #{sid} removed."
        sc.set_enabled(sid, action == "enable")
        return f"Schedule #{sid} {'enabled' if action == 'enable' else 'disabled'}."

    if action == "add":
        goal = " ".join(str(p.get("goal") or "").split())
        if not goal:
            return "Parameter `goal` is required: what should happen each time."
        if len(goal) > _MAX_GOAL:
            return f"Goal is too long ({len(goal)} > {_MAX_GOAL} characters)."
        name = str(p.get("name") or goal[:40])
        meta = {}
        try:   # review H1: remember that this schedule was made in a tainted context
            from core import taint
            src = taint.active(taint.current_task_id()) or taint.active()
            if src:
                meta["tainted_by"] = src
        except Exception:
            pass
        name = name[:60]
        crit = p.get("criteria")
        if isinstance(crit, list) and crit:
            meta["criteria"] = [str(c) if not isinstance(c, dict) else c for c in crit][:6]
        try:
            if p.get("cron"):
                sid = sc.add_cron(name, str(p["cron"]), goal, meta=meta)
            elif p.get("every_minutes") not in (None, ""):
                sid = sc.add_interval(name, float(p["every_minutes"]) * 60.0, goal, meta=meta)
            elif p.get("at"):
                sid = sc.add_once(name, _parse_at(p["at"]), goal, meta=meta)
            else:
                return "Give one of `cron`, `every_minutes` or `at`."
        except ValueError as e:
            return f"Not scheduled: {e}"
        row = sc.get(sid)
        return (f"Scheduled #{sid} '{name}': next run {_fmt_ts(row['next_run_at'])}. "
                f"Each run is a delegated goal with a verified report; any step that "
                f"needs approval will wait for the owner on the HUD.")

    return "Unknown action. Use: add | list | remove | enable | disable | history."


TOOL = {
    "name": "schedule",
    "description": (
        "Schedule a goal to run automatically later or repeatedly (cron, every N "
        "minutes, or once at a time). Each run is a delegated goal with a verified "
        "report; steps needing approval wait for the owner. Minimum cadence 5 minutes. "
        "Use action=list/history to show schedules and their past runs."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "enum": ["add", "list", "remove", "enable", "disable", "history"]},
            "goal": {"type": "STRING", "description": "What should be achieved each run"},
            "name": {"type": "STRING"},
            "cron": {"type": "STRING",
                     "description": "5-field cron, numbers only, e.g. '0 8 * * 1-5'"},
            "every_minutes": {"type": "NUMBER", "description": ">= 5"},
            "at": {"type": "STRING", "description": "ISO 8601 local time for a one-off run"},
            "criteria": {"type": "ARRAY", "items": {"type": "STRING"},
                         "description": "Optional checkable acceptance criteria"},
            "id": {"type": "INTEGER"},
            "limit": {"type": "INTEGER"},
        },
        "required": ["action"],
    },
    "handler": schedule,
}
