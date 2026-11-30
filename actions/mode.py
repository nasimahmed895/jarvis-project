"""
actions/mode.py - show or switch the assistant mode (Phase 4 / P4-03).
`get` / `list` are read-only; `set` changes what the live conversation may do
and therefore needs the owner's on-screen approval (LVL3). The new tool list
reaches the model after the session reconnects.
"""
from __future__ import annotations

from core import approval as _approval
from core import modes as _modes


def mode(parameters: dict | None = None, player=None, **_kw) -> str:
    p = parameters or {}
    action = str(p.get("action") or "get").lower().strip()
    if action == "get":
        m = _modes.current()
        return f"Current mode: {m.id} - {m.label}"
    if action == "list":
        return "\n".join(f"{m.id} - {m.label}" for m in _modes.MODES.values())
    if action == "set":
        target = str(p.get("mode") or "").lower().strip()
        if target not in _modes.MODES:
            return f"Unknown mode {target!r}. Modes: {', '.join(_modes.MODES)}."

        def _do() -> str:
            m = _modes.set_mode(target)
            try:
                from core import mode_events
                mode_events.changed(m.id)
            except Exception:
                pass
            return f"Mode switched to {m.id}. Tools update after the session reconnects."
        return _approval.require("mode", {"action": "set", "mode": target},
                                 title=f"Switch assistant mode to '{target}'",
                                 detail=_modes.MODES[target].label, run=_do)
    return "Unknown action. Use: get | list | set."


TOOL = {
    "name": "mode",
    "description": ("Show or switch the assistant mode (personal, business, research, "
                    "development). Each mode limits which tools are available. Switching "
                    "needs the owner's on-screen approval."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["get", "list", "set"]},
            "mode": {"type": "STRING", "enum": ["personal", "business", "research", "development"]},
        },
        "required": ["action"],
    },
    "handler": mode,
}
