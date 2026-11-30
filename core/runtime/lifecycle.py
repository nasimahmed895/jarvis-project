"""
core/runtime/lifecycle.py - startup / shutdown helpers of the live assistant
(extracted from main.py in Phase 3 / P3-03; behaviour unchanged).
"""
from __future__ import annotations

import json
import os

from core import startup_status
from core.logging_setup import get_logger


class MissingAPIKeyError(RuntimeError):
    """No Gemini key anywhere JARVIS looks. The message says where to put one
    and never contains a key."""


def get_live_api_key(config_path) -> str:
    """The Gemini key for the Live session, from the same sources as every
    side call: GEMINI_API_KEY env var, then the OS keychain, then
    config/api_keys.json (path anchored to this file, not the CWD).

    Before Phase 0 this read only the JSON file; a missing file or key raised
    a bare FileNotFoundError/KeyError that the run loop retried every 3 s
    forever with nothing on screen, and a key stored only in the keychain was
    ignored. No placeholder is ever substituted."""
    env = os.environ.get("GEMINI_API_KEY", "").strip()
    if env:
        return env
    # P3-01: the setup screen now writes the Keychain (and deletes a stale
    # keychain copy when it has to fall back to the file), so the keychain
    # is current; the 0600 file is the fallback / legacy location.
    try:
        from core import secrets as _sec
        key = (_sec.keychain_get("gemini_api_key") or "").strip()
    except Exception:
        key = ""
    if key:
        return key
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            key = str(json.load(f).get("gemini_api_key") or "").strip()
    except Exception:
        key = ""
    if key:
        return key
    raise MissingAPIKeyError(
        "No Gemini API key found. Enter it in the setup screen, or set the "
        f"GEMINI_API_KEY environment variable, or add \"gemini_api_key\" to {config_path}.")


def shutdown_subsystems(jarvis) -> None:
    """Best-effort, bounded cleanup when the window closes. Before Phase 0 the
    process simply ended: MCP child processes could be orphaned and the goal
    sweep / push-to-talk threads were never stopped. Each step is isolated so
    one failure cannot skip the rest, and failures are logged, not hidden."""
    log = get_logger("jarvis.shutdown")
    steps = []
    if jarvis is not None:
        steps.append(("push_to_talk", lambda: jarvis._ptt.stop() if getattr(jarvis, "_ptt", None) else None))
        steps.append(("mcp", lambda: jarvis._mcp.shutdown() if getattr(jarvis, "_mcp", None) else None))
    try:
        from core.goal_runner import shutdown as _gr_shutdown
        steps.append(("goal_runner", lambda: _gr_shutdown(3.0)))
        from core.notify import stop_drain_thread as _stop_notify
        steps.append(("notifications", lambda: _stop_notify(2.0)))
        from core.scheduler import get_scheduler as _get_sched
        steps.append(("scheduler", lambda: _get_sched() and _get_sched().stop_background(3.0)))
    except Exception as e:
        log.error("shutdown: goal_runner import failed: %s", type(e).__name__)
    for name, fn in steps:
        try:
            fn()
            log.info("shutdown: %s stopped", name)
        except Exception as e:
            log.error("shutdown: %s failed: %s", name, startup_status.describe_exception(e))
