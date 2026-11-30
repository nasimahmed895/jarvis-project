"""
actions/business.py - Business Manager (Phase 4 / P4-04, P4-06).

  status / report      deterministic report from stored records (facts with
                       sources, missing data listed, no estimates)
  overdue              unified overdue view across every store
  objectives           list owner-recorded objectives
  add_objective / record_progress / set_objective_status   (LVL2 records)

Numbers come only from local stores; nothing is invented and no business or
industry is assumed. Delegating work to role agents is the `team` tool.
"""
from __future__ import annotations

from core import business as _biz


def _source() -> str:
    """Who wrote this number (review M6): a delegated task is NOT the owner."""
    try:
        from core import roles, taint
        tid = taint.current_task_id()
        if tid is not None:
            r = roles.role_for_task(tid)
            return f"agent:{r.id if r else 'task'}#{tid}"
    except Exception:
        return "unknown"
    return "owner-reported (live conversation)"


def _ensure() -> None:
    if _biz._db is None:
        _biz.connect()


def business(parameters: dict | None = None, **_kw) -> str:
    p = parameters or {}
    action = str(p.get("action") or "status").lower().strip()
    _ensure()
    if action in ("status", "report"):
        md = _biz.report_markdown(_biz.collect())
        if action == "status":
            lines = [l for l in md.splitlines() if l.startswith(("## ", "- "))]
            return "\n".join(lines[:40])
        return md
    if action == "overdue":
        items = _biz.overdue()
        if not items:
            return "Nothing overdue in todos, milestones, invoices, bills, commitments or follow-ups."
        return "\n".join(f"[{i['kind']}] {i['title']} - due {i['due']} ({i['source']})" for i in items)
    if action == "objectives":
        rows = _biz.list_objectives(p.get("status") or "active")
        if not rows:
            return "No objectives recorded."
        return "\n".join(f"#{r['id']} {r['title']} [{r['status']}]"
                         + (f" target {r['target']} {r['unit'] or ''}" if r["target"] is not None else "")
                         + (f" due {r['due']}" if r["due"] else "") for r in rows)
    if action == "add_objective":
        try:
            target = float(p["target"]) if p.get("target") not in (None, "") else None
            oid = _biz.add_objective(str(p.get("title") or ""), metric=p.get("metric"),
                                     target=target, unit=p.get("unit"), due=p.get("due"))
        except (ValueError, TypeError) as e:
            return f"Not added: {e}"
        return f"Objective #{oid} recorded."
    if action == "record_progress":
        try:
            val = float(p["value"]) if p.get("value") not in (None, "") else None
            src = _source()
            _biz.record_progress(int(p.get("id")), val, str(p.get("note") or ""), src)
        except (ValueError, TypeError) as e:
            return f"Not recorded: {e}"
        return f"Progress recorded for objective #{p.get('id')} (source: {src})."
    if action == "set_objective_status":
        try:
            ok = _biz.set_objective_status(int(p.get("id")), str(p.get("status") or ""))
        except (ValueError, TypeError) as e:
            return f"Not changed: {e}"
        return "Updated." if ok else f"No objective #{p.get('id')}."
    return ("Unknown action. Use: status | report | overdue | objectives | add_objective | "
            "record_progress | set_objective_status.")


TOOL = {
    "name": "business",
    "description": ("Business Manager over JARVIS's own records: status/report (facts with sources, "
                    "missing data listed, nothing estimated), overdue work across all stores, and "
                    "owner-recorded business objectives with progress."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["status", "report", "overdue", "objectives",
                                                  "add_objective", "record_progress",
                                                  "set_objective_status"]},
            "title": {"type": "STRING"}, "metric": {"type": "STRING"},
            "target": {"type": "NUMBER"}, "unit": {"type": "STRING"},
            "due": {"type": "STRING", "description": "YYYY-MM-DD"},
            "id": {"type": "INTEGER"}, "value": {"type": "NUMBER"},
            "note": {"type": "STRING"}, "status": {"type": "STRING"},
        },
        "required": ["action"],
    },
    "handler": business,
}
