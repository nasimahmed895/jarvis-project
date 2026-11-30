"""
core/refusal.py - one typed refusal for every gate (Phase 1 / P1.1).

THE PROBLEM
    Gates refused in a dozen different sentences ("shell refused: ...",
    "I cannot confirm ... so I have not done it.", "Not done: ...",
    "Access denied: ...") and the agent worker treats ANY returned string as a
    result. With no verifier on the step, a refusal was recorded as a DONE
    step, and goal verification could then pass. Since Phase 0 the central
    policy raised PermissionError instead, but the worker answered that with
    its LLM argument-repair loop and the replanner, i.e. it tried to reach
    the refused action another way.

THE CONTRACT
    * A gate that does not perform an action because policy, a human, or the
      missing interface says no returns `refused(reason)` (a string starting
      with REFUSED_SENTINEL, readable by the model) or raises RefusedError.
    * Every executor (worker step, micro-task, approved re-run) treats a
      refusal as a FAILED step: no verifier, no repair, no retry, no replan,
      dependents cancelled. A refused step's error keeps the sentinel, so the
      goal runner can see it and never reports the goal as COMPLETED.
    * A model's own content refusal (provider safety stop) is a
      providers.types.ContentRefusedError; the router never falls back to
      another provider for it.
"""
from __future__ import annotations

from typing import Any

REFUSED_SENTINEL = "[REFUSED]"

_MODEL_HINT = "Tell the user plainly it was not done; do not try another way."


class RefusedError(PermissionError):
    """Raised by a gate instead of returning refused(). Subclasses
    PermissionError so existing `except PermissionError` callers still work."""

    def __init__(self, reason: str):
        self.reason = str(reason or "refused").strip()
        super().__init__(f"{REFUSED_SENTINEL} {self.reason}")


def refused(reason: str, *, hint: bool = True) -> str:
    """The model/worker-facing refusal string."""
    r = " ".join(str(reason or "refused").split())
    if r.startswith(REFUSED_SENTINEL):
        return r
    return f"{REFUSED_SENTINEL} {r}" + (f" {_MODEL_HINT}" if hint else "")


def is_refusal(value: Any) -> bool:
    """True for a refusal string or a RefusedError (or one wrapped in a
    worker error text)."""
    if isinstance(value, RefusedError):
        return True
    if isinstance(value, BaseException):
        return str(value).lstrip().startswith(REFUSED_SENTINEL)
    if isinstance(value, str):
        return value.lstrip().startswith(REFUSED_SENTINEL)
    return False


def reason_of(value: Any) -> str:
    """The reason text after the sentinel (for errors, notes, reports)."""
    if isinstance(value, RefusedError):
        return value.reason
    s = str(value or "").strip()
    if s.startswith(REFUSED_SENTINEL):
        s = s[len(REFUSED_SENTINEL):].strip()
    if s.endswith(_MODEL_HINT):
        s = s[: -len(_MODEL_HINT)].strip()
    return s or "refused"


def as_error(value: Any) -> str:
    """Normalised step error for a refusal: always starts with the sentinel."""
    return f"{REFUSED_SENTINEL} {reason_of(value)[:300]}"
