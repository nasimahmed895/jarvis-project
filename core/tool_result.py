"""
core/tool_result.py - one honest result contract for tools (Phase 2 / P2-04).

Tools return strings to the model. A string that SAYS "could not ..." is still
just a string to the agent worker: with no verifier it became a DONE step.
This module gives tools (and the dispatchers) three typed outcomes that every
executor understands without parsing prose:

    refused(...)   core.refusal.RefusalStr  - a gate said no (never retried)
    failed(...)    FailureStr               - the tool tried and it did not work
                                              (repair / replan may try again)
    plain str                               - a result; verifiers still apply

It also owns two execution policies shared by the live and worker paths:

    timeout_for(tool)            per-tool wall-clock budget
    has_side_effects(tool, args) whether re-running after a crash could
                                 repeat a real-world action (no auto-retry)
"""
from __future__ import annotations

from typing import Any, Optional

FAILED_PREFIX = "[FAILED]"


class FailureStr(str):
    """A tool's own failure, typed out-of-band (like RefusalStr)."""
    __slots__ = ()


def failed(reason: str) -> FailureStr:
    r = " ".join(str(reason or "failed").split())
    if r.startswith(FAILED_PREFIX):
        return FailureStr(r)
    return FailureStr(f"{FAILED_PREFIX} {r}")


def is_failure(value: Any) -> bool:
    return isinstance(value, FailureStr)


# ---------------------------------------------------------------- timeouts
DEFAULT_TIMEOUT_S = 120.0
_LONG = 600.0
TIMEOUTS = {
    "dev_agent": _LONG, "code_helper": _LONG, "research": 300.0, "market_research": 300.0,
    "game_updater": _LONG, "file_processor": 300.0, "youtube_video": 300.0,
    "browser_flow": 300.0, "ai_site": 300.0, "download": _LONG, "pdf_generate": 180.0,
    "wait_for": _LONG, "send_message": 180.0,
    # Instant/local lookups: a stall here is a bug, never legitimate work, and
    # the user is sitting in silence waiting for the answer.
    "semantic_recall": 15.0, "recall_memory": 10.0, "system_status": 15.0,
}


def timeout_for(tool: str) -> float:
    if tool.startswith("mcp__"):
        return 180.0
    return float(TIMEOUTS.get(tool, DEFAULT_TIMEOUT_S))


def timed_out(tool: str, seconds: float) -> FailureStr:
    return failed(f"'{tool}' did not finish within {seconds:.0f}s. Its work may still "
                  f"be running in the background, so the outcome is UNKNOWN - do not "
                  f"report it as done.")


# ------------------------------------------------------ side effects / retry
def has_side_effects(tool: str, args: Optional[dict] = None) -> bool:
    """True when re-running the call after a crash could repeat a real-world
    action (a second message, a second payment, a second file move...).
    Read-only (LVL1) calls are safe to retry; everything else is not."""
    try:
        from core import approval, taint
        c = approval.classify(tool, args or {})
        # Navigation and reload act on the web even though they are LVL1 for
        # approval purposes (a GET can act; reload may re-submit) - review M1.
        if c.key in taint.NAVIGATION_KEYS or c.key in ("browser_control.reload",
                                                       "browser_control.back",
                                                       "browser_control.forward"):
            return True
        return c.level >= 2
    except Exception:
        return True


# ------------------------------------------------ untyped failure detection
import re as _re

_FAIL_RE = _re.compile(
    r"(^\s*(error|failed|failure|cannot|can't|could not|unable to|invalid|refused|no content supplied)\b)"
    r"|(\b(is|are) required\b)|(\bnot found\b)|(\bnot installed\b)|(\bpermission denied\b)"
    r"|(\bno web results\b)|(\bwas not created\b)", _re.I)


def looks_failed(result: Any) -> bool:
    """Heuristic for tools that report failure as plain text. Used by the
    worker ONLY for steps that declare no verifier, so a short error sentence
    can no longer be recorded as a successful step. Long outputs are never
    judged: a document that merely mentions "not found" is not a failure."""
    if not isinstance(result, str):
        return False
    head = result.strip()
    if not head or len(head) > 300:
        return False
    return bool(_FAIL_RE.search(head))
