"""Tiny hook so a mode switch can ask the live session to reconnect (the
Live API fixes the tool list at connect time). main.py registers the hook."""
from __future__ import annotations

_hook = None


def on_change(fn) -> None:
    global _hook
    _hook = fn


def changed(mode_id: str) -> None:
    if _hook is not None:
        _hook(mode_id)
