"""
core/modes.py - assistant modes with explicit tool boundaries (Phase 4 / P4-03).

  personal     everything (the default; unchanged behaviour)
  business     business records, projects, reports, research, communication
  research     read-only research and reading tools
  development  coding, files, browser and research

A mode is a tool allowlist plus a short context label. It narrows the live
conversation's tools (central policy DENY + the tool list sent to the model),
it never widens anything, and switching it is an owner action (LVL3, HUD).
Native session tools that keep the conversation itself working (memory,
system status, undo, agent status) are allowed in every mode.
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

_ROOT = Path(__file__).resolve().parent.parent
STATE_PATH = _ROOT / "memory" / "mode.json"

ALWAYS = frozenset({"save_memory", "recall_memory", "semantic_recall", "system_status", "undo",
                    "agent", "mode", "role", "goal", "team", "shutdown_jarvis", "close_camera"})


@dataclass(frozen=True)
class Mode:
    id: str
    label: str
    tools: Optional[frozenset]        # None = every tool

    def allows(self, tool: str) -> bool:
        if tool in ALWAYS or self.tools is None:
            return True
        if tool.startswith("mcp__"):
            return "mcp" in self.tools
        return tool in self.tools


MODES = {m.id: m for m in [
    Mode("personal", "Personal assistant: everyday tasks, all tools", None),
    Mode("business", "Business assistant: records, projects, reports, research, communication",
         frozenset({"business", "project", "todo", "commitments", "crm", "finance", "invoice",
                    "report_gen", "pdf_generate", "calendar_manager", "email_manager",
                    "gmail", "google_calendar",
                    "send_message", "contacts_manager", "meeting_prep", "web_search", "research",
                    "grounded", "market_research", "file_processor", "reminder", "schedule",
                    "productivity_report", "customer_support", "forecast", "decide"})),
    Mode("research", "Research assistant: reading and research only",
         frozenset({"web_search", "research", "grounded", "market_research", "youtube_video",
                    "file_processor", "report_gen", "pdf_generate", "context_recall",
                    "vision_analyze", "screen_processor"})),
    Mode("development", "Development assistant: code, files, browser, research",
         frozenset({"code_helper", "dev_agent", "file_controller", "file_processor", "shell",
                    "python_exec", "browser_control", "web_search", "research", "grounded",
                    "download", "pdf_generate", "report_gen", "screen_processor"})),
]}

_lock = threading.Lock()


def current() -> Mode:
    try:
        mid = json.loads(STATE_PATH.read_text(encoding="utf-8")).get("mode", "personal")
    except Exception:
        mid = "personal"
    return MODES.get(mid, MODES["personal"])


def set_mode(mode_id: str) -> Mode:
    """Owner action only (the mode tool's `set` is LVL3)."""
    if mode_id not in MODES:
        raise ValueError(f"unknown mode {mode_id!r}; use one of {sorted(MODES)}")
    with _lock:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps({"mode": mode_id}), encoding="utf-8")
    return MODES[mode_id]


def filter_declarations(decls: list, mode: Optional[Mode] = None) -> list:
    m = mode or current()
    return [d for d in decls
            if m.allows(d.get("name") if isinstance(d, dict) else getattr(d, "name", ""))]


def _on_task_created(task_id: int) -> None:
    """Stamp every new task with the owner's CURRENT mode (review M1): work
    delegated from a restricted mode stays restricted when it runs."""
    try:
        from core import tasks
        tasks.set_mode(int(task_id), current().id)
    except Exception:
        pass


try:
    from core import tasks as _tasks_mod
    _tasks_mod.add_create_hook(_on_task_created)
except Exception:                               # pragma: no cover
    pass
