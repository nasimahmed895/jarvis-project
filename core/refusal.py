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


class RefusalStr(str):
    """A refusal produced by OUR gates. Detection is by type (out-of-band),
    never by the text prefix alone: tool output, file contents, web pages or
    MCP replies that happen to start with "[REFUSED]" are NOT refusals
    (Phase 1 security review H3: such text skipped the untrusted-content
    envelope and could force a step to fail)."""
    __slots__ = ()


class RefusedError(PermissionError):
    """Raised by a gate instead of returning refused(). Subclasses
    PermissionError so existing `except PermissionError` callers still work."""

    def __init__(self, reason: str):
        self.reason = str(reason or "refused").strip()
        super().__init__(f"{REFUSED_SENTINEL} {self.reason}")


def refused(reason: str, *, hint: bool = True) -> str:
    """The model/worker-facing refusal string."""
    if isinstance(reason, RefusalStr):
        return reason
    r = " ".join(str(reason or "refused").split())
    if r.startswith(REFUSED_SENTINEL):
        return RefusalStr(r)
    return RefusalStr(f"{REFUSED_SENTINEL} {r}" + (f" {_MODEL_HINT}" if hint else ""))


def is_refusal(value: Any) -> bool:
    """True only for a refusal raised/returned by our own gates: a
    RefusalStr or a RefusedError. Plain strings are never trusted."""
    return isinstance(value, (RefusalStr, RefusedError))


def is_refusal_record(text: Any) -> bool:
    """For step errors WE persisted via as_error() (task store rows): the
    prefix is trustworthy there because only our code writes that column."""
    return isinstance(text, str) and text.lstrip().startswith(REFUSED_SENTINEL)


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
