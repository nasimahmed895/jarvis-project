"""
actions/team.py - delegate work to role-scoped agents (Phase 4 / P4-05).

  delegate     one goal run under a role (verified like any goal)
  tree_create  a parent goal split into role-scoped nodes with dependencies
  tree_status / list / tree_cancel

Only the OWNER's conversation can use this tool: it is never available inside
a role and never in unattended (delegated / scheduled) work, so delegated
work cannot create more delegation.
"""
from __future__ import annotations

import json

from core import goal_tree as _gt
from core import roles as _roles


def _fmt_tree(st: dict) -> str:
    if not st:
        return "No such tree."
    lines = [f"Tree #{st['id']} '{st['title']}': {st['status'].upper()} ({st['progress']})"]
    for n in st["nodes"]:
        dep = f" after {', '.join(n['deps'])}" if n["deps"] else ""
        run = f" goal #{n['run_id']}" if n["run_id"] else ""
        note = f" - {n['note']}" if n["note"] else ""
        lines.append(f"  [{n['status']}] {n['key']} ({n['role']}){dep}{run}{note}")
    return "\n".join(lines)


_RECENT: list = []
MAX_DELEGATIONS_PER_HOUR = 10


def _rate_ok() -> bool:
    import time as _t
    now = _t.time()
    _RECENT[:] = [x for x in _RECENT if now - x < 3600]
    if len(_RECENT) >= MAX_DELEGATIONS_PER_HOUR:
        return False
    _RECENT.append(now)
    return True


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def team(parameters: dict | None = None, **_kw) -> str:
    p = parameters or {}
    action = str(p.get("action") or "list").lower().strip()
    if action in ("delegate", "tree_create", "tree_template") and not _rate_ok():
        return (f"Not started: at most {MAX_DELEGATIONS_PER_HOUR} delegations per hour "
                f"(review L4). Try again later.")
    if action == "delegate":
        role = str(p.get("role") or "")
        if _roles.get(role) is None:
            return f"Unknown role {role!r}. Roles: {', '.join(r.id for r in _roles.list_roles())}."
        from core import goal_runner
        runner = goal_runner.get_runner()
        if runner is None:
            return "The goal engine is not running yet; nothing was delegated."
        run = runner.delegate(str(p.get("goal") or ""), p.get("criteria") or None, role=role)
        return (f"Goal #{run.id} delegated to role '{role}': {run.status}. It is NOT done until "
                f"its verified report says COMPLETED.")
    if action == "tree_create":
        nodes = p.get("nodes")
        if isinstance(nodes, str):
            try:
                nodes = json.loads(nodes)
            except ValueError:
                return "nodes must be a JSON list."
        try:
            tid = _gt.create_tree(str(p.get("title") or "goal tree"), nodes)
        except ValueError as e:
            return f"Not created: {e}"
        _gt.advance(tid)
        return _fmt_tree(_gt.status(tid)) + "\nNothing is complete until each node's report says COMPLETED."
    if action == "tree_template":
        try:
            nodes = _gt.template(str(p.get("template") or ""), str(p.get("goal") or ""))
            tid = _gt.create_tree(f"{p.get('template')}: {p.get('goal')}", nodes)
        except ValueError as e:
            return f"Not created: {e}"
        _gt.advance(tid)
        return _fmt_tree(_gt.status(tid)) + "\nNothing is complete until each node's report says COMPLETED."
    if action == "tree_status":
        tid = _int(p.get("id"))
        return _fmt_tree(_gt.status(tid)) if tid else "Give the tree id."
    if action == "tree_cancel":
        tid = _int(p.get("id"))
        return _fmt_tree(_gt.cancel(tid)) if tid else "Give the tree id."
    if action == "list":
        trees = _gt.list_trees()
        return "\n".join(f"#{t['id']} [{t['status']}] {t['title']}" for t in trees) or "No goal trees."
    return "Unknown action. Use: delegate | tree_create | tree_status | tree_cancel | list."


TOOL = {
    "name": "team",
    "description": ("Delegate business work to role-scoped agents: 'delegate' runs one goal under "
                    "a role; 'tree_create' splits a goal into nodes (key, role, goal, deps, criteria) "
                    "run in dependency order. Every node is verified; report only COMPLETED as done."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "enum": ["delegate", "tree_create", "tree_template", "tree_status",
                                "tree_cancel", "list"]},
            "template": {"type": "STRING", "enum": ["research_report", "business_review"]},
            "role": {"type": "STRING"},
            "goal": {"type": "STRING"},
            "criteria": {"type": "ARRAY", "items": {"type": "STRING"}},
            "title": {"type": "STRING"},
            "nodes": {"type": "STRING", "description": "JSON list of {key, role, goal, deps, criteria}"},
            "id": {"type": "INTEGER"},
        },
        "required": ["action"],
    },
    "handler": team,
}
