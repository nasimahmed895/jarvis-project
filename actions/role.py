"""
actions/role.py - inspect and (owner-approved) manage agent roles (Phase 4 / P4-01).

  list / describe   read-only (LVL1)
  create / delete   LVL3: the owner approves on the HUD. A model can propose a
                    role, it can never grant one to itself.
"""
from __future__ import annotations

import json

from core import approval as _approval
from core import roles as _roles


def _fmt(r) -> str:
    return (f"{r.id} - {r.name} ({'built-in' if r.builtin else 'custom'}; max level {r.max_level}; "
            f"max steps {r.max_steps})\n  {r.responsibilities}\n  tools: "
            + ", ".join(sorted(r.allowed_tools)))


def role(parameters: dict | None = None, **_kw) -> str:
    p = parameters or {}
    action = str(p.get("action") or "list").lower().strip()
    if action == "list":
        return "\n".join(_fmt(r) for r in _roles.list_roles())
    if action == "describe":
        r = _roles.get(str(p.get("id") or ""))
        return _fmt(r) if r else f"No role {p.get('id')!r}."
    if action == "create":
        spec = p.get("spec")
        if isinstance(spec, str):
            try:
                spec = json.loads(spec)
            except ValueError:
                return "spec must be a JSON object."
        if not isinstance(spec, dict):
            return "Give spec: {id, name, responsibilities, allowed_tools, max_level}."
        try:
            r = _roles.validate_spec(spec)
        except ValueError as e:
            return f"Invalid role: {e}"
        return _approval.require(
            "role", {"action": "create", "id": r.id},
            title=f"Create agent role '{r.id}'",
            detail=f"{r.responsibilities}\nTools: {', '.join(sorted(r.allowed_tools))}\n"
                   f"Max level: {r.max_level}; max steps: {r.max_steps}",
            run=lambda: f"Role '{_roles.save_custom(spec).id}' created.")
    if action == "delete":
        rid = str(p.get("id") or "")
        if rid in _roles.BUILTIN:
            return "Built-in roles cannot be deleted."
        return _approval.require(
            "role", {"action": "delete", "id": rid},
            title=f"Delete agent role '{rid}'", detail="Running tasks keep failing closed.",
            run=lambda: (f"Role '{rid}' deleted." if _roles.delete_custom(rid)
                         else f"No custom role '{rid}'."))
    return "Unknown action. Use: list | describe | create | delete."


TOOL = {
    "name": "role",
    "description": ("List or describe the agent roles used for delegated business work "
                    "(each role limits which tools a delegated task may use). Creating or "
                    "deleting a role requires the owner's on-screen approval."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["list", "describe", "create", "delete"]},
            "id": {"type": "STRING"},
            "spec": {"type": "STRING", "description": "JSON role spec for create"},
        },
        "required": ["action"],
    },
    "handler": role,
}
