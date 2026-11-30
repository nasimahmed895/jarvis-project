"""
core/startup_status.py - honest subsystem initialisation status (Phase 0 / C5).

Before this module, a subsystem that failed to start (dashboard, goal runner,
MCP, push-to-talk, ...) printed one console line and the HUD still said
"JARVIS online." Partial initialisation looked exactly like success.

Every subsystem start now records one of:
    ok        - started
    degraded  - started with a reduced feature set (detail says what)
    failed    - did not start; the app continues without it
    critical  - the app cannot work without it

Details are sanitised (secrets redacted, length-capped) before they are
stored, logged or shown, so an exception message that happens to carry a key
or a token never reaches the HUD or the log file.
"""
from __future__ import annotations

import threading
import time
from typing import Optional

from core.logging_setup import get_logger

_log = get_logger("jarvis.startup")

OK, DEGRADED, FAILED, CRITICAL = "ok", "degraded", "failed", "critical"
_LEVELS = (OK, DEGRADED, FAILED, CRITICAL)
_MAX_DETAIL = 240

_lock = threading.Lock()
_status: dict[str, dict] = {}


def _sanitize(detail: object) -> str:
    text = " ".join(str(detail if detail is not None else "").split())
    try:
        from core.providers.redact import redact
        text = redact(text)
    except Exception:
        pass
    return text if len(text) <= _MAX_DETAIL else text[: _MAX_DETAIL - 3] + "..."


def describe_exception(exc: BaseException) -> str:
    return _sanitize(f"{type(exc).__name__}: {exc}")


def record(subsystem: str, state: str, detail: object = "") -> dict:
    """Record a subsystem's start result. Returns the stored entry."""
    if state not in _LEVELS:
        raise ValueError(f"unknown state {state!r}")
    entry = {"subsystem": str(subsystem), "state": state,
             "detail": _sanitize(detail), "at": time.time()}
    with _lock:
        _status[entry["subsystem"]] = entry
    msg = "startup %s: %s%s" % (entry["subsystem"], state,
                                f" - {entry['detail']}" if entry["detail"] else "")
    if state == OK:
        _log.info(msg)
    elif state == DEGRADED:
        _log.warning(msg)
    else:
        _log.error(msg)
    return dict(entry)


def record_exception(subsystem: str, exc: BaseException, *, critical: bool = False) -> dict:
    return record(subsystem, CRITICAL if critical else FAILED, describe_exception(exc))


def snapshot() -> dict:
    with _lock:
        return {k: dict(v) for k, v in _status.items()}


def problems() -> list:
    """Entries that are not ok, most severe first."""
    order = {CRITICAL: 0, FAILED: 1, DEGRADED: 2}
    with _lock:
        bad = [dict(v) for v in _status.values() if v["state"] != OK]
    return sorted(bad, key=lambda e: (order[e["state"]], e["subsystem"]))


def summary_line() -> Optional[str]:
    """One HUD line naming every subsystem that is not ok; None when all ok.
    Never says 'online' for a partial start."""
    bad = problems()
    if not bad:
        return None
    parts = [f"{e['subsystem']} ({e['state']})" for e in bad]
    return f"SYS: Started with {len(bad)} subsystem problem(s): " + ", ".join(parts)


def reset() -> None:
    with _lock:
        _status.clear()
