"""
core/microtask.py — fast path for tiny tasks (Universal Task Engine).

Not every request deserves a planner call, a persisted multi-step plan and
the worker's repair/replan machinery. "Set volume to 30" is one tool call.
This module provides:

  classify_complexity(x)   deterministic, LLM-free "micro" vs "plan" guess.
                           Conservative: anything unsure is "plan".
  MicroExecutor            runs ONE tool call directly with a timeout and a
                           bounded, transient-only retry, honours the
                           confirmation sentinel, applies an optional verify
                           spec, and writes a finished one-step task row so
                           history / completion tracking / task_metrics see it.

Micro rows are written already-terminal (the step is never 'planned'), so the
TaskWorker never picks them up and nothing is executed twice.

Usage (inside the event loop that owns the dispatcher):

    ex = MicroExecutor(dispatch)              # dispatch(tool, args) -> result
    if classify_complexity({"tool": "volume", "args": {"level": 30}}) == "micro":
        r = await ex.run("volume", {"level": 30}, timeout_s=10,
                         verify={"kind": "result_not_empty"})
        # r.status in {"done", "failed", "awaiting_user"}; r.result / r.error
"""
from __future__ import annotations

import asyncio
import inspect
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from core.logging_setup import get_logger
from core import refusal as _refusal

_log = get_logger(__name__)

CONFIRMATION_SENTINEL = "[CONFIRMATION_PENDING]"

# ── Complexity classification ───────────────────────────────────────────────

# Keys that mean "this request already carries a multi-step structure".
_PLAN_KEYS = ("steps", "plan", "deps", "depends_on", "then", "goals",
              "subtasks", "tasks")
# Tools that are themselves planners / long-running agents: never micro.
_PLAN_ONLY_TOOLS = frozenset({
    "agent", "plan", "planner", "run_plan", "autopilot", "research",
    "deep_research", "build_project", "browser_workflow",
})

# Text markers of sequencing, multiple intents, scope or conditions.
_PLAN_TEXT = re.compile(
    r"(\bthen\b|\bafter that\b|\bafterwards?\b|\bfirst\b|\bnext\b|\bfinally\b|"
    r"\band also\b|\balso\b|\bstep\b|\bsteps\b|\bproject\b|\bplan\b|"
    r"\bresearch\b|\bbuild\b|\bcreate\b|\bwrite\b|\bimplement\b|\banalyz|"
    r"\bcompare\b|\bevery\b|\beach\b|\ball\b|\buntil\b|\bwhenever\b|"
    r"\bif\b|\bunless\b|\bschedule\b|\bautomate\b|\bworkflow\b|\bpipeline\b|"
    r"\bsummari[sz]e\b|\bfill\b|\bform\b|\bsubmit\b|\bbook\b|\bbuy\b)",
    re.I,
)
_CHAIN_PUNCT = re.compile(r"[;\n]|->|=>|&&|\d+[.)]\s")
# A single-intent command must open with one of these simple verbs.
_SIMPLE_VERBS = frozenset({
    "open", "close", "play", "pause", "resume", "stop", "skip", "mute",
    "unmute", "set", "turn", "toggle", "show", "what", "whats", "when",
    "who", "where", "how", "remind", "note", "check", "tell", "read",
    "launch", "quit", "lock", "volume", "brightness", "screenshot", "search",
    "call", "text", "switch", "increase", "decrease", "raise", "lower",
})
_MAX_MICRO_WORDS = 10
_TOOL_CALL_TEXT = re.compile(r"^\s*[a-z_][a-z0-9_]*\s*(\(.*\)|\{.*\})\s*$",
                             re.S)


def classify_complexity(request_or_call: Any) -> str:
    """Return "micro" or "plan". Pure and deterministic; never raises.

    * dict naming exactly one tool (`{"tool": "x", "args": {...}}`, args
      optional) with no dependency / multi-step keys  -> micro.
    * dict/list holding a `steps` list: one step without deps -> micro,
      anything longer or with deps -> plan.
    * str of the form `tool(...)` / `tool{...}` -> micro.
    * short single-intent natural language ("pause the music") -> micro.
    * everything else, including empty / unknown shapes -> plan.
    """
    try:
        return _classify(request_or_call)
    except Exception:
        return "plan"


def _classify(x: Any) -> str:
    if isinstance(x, dict):
        return _classify_dict(x)
    if isinstance(x, (list, tuple)):
        return "micro" if len(x) == 1 and _classify(x[0]) == "micro" else "plan"
    if isinstance(x, str):
        return _classify_text(x)
    return "plan"


def _has_deps(d: dict) -> bool:
    return bool(d.get("deps") or d.get("depends_on"))


def _classify_dict(d: dict) -> str:
    steps = d.get("steps")
    if steps is None:
        steps = d.get("plan")
    if isinstance(steps, (list, tuple)):
        if len(steps) == 1 and isinstance(steps[0], dict):
            only = steps[0]
            if not _has_deps(only) and not any(
                    only.get(k) for k in ("steps", "plan", "then")):
                return _classify_dict(only)
        return "plan"
    if any(d.get(k) for k in _PLAN_KEYS):
        return "plan"
    tool = d.get("tool")
    if not isinstance(tool, str) or not tool.strip():
        return "plan"
    if tool.strip().lower() in _PLAN_ONLY_TOOLS:
        return "plan"
    args = d.get("args", {})
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return "plan"
    return "micro"


def _classify_text(text: str) -> str:
    t = text.strip()
    if not t or len(t) > 200:
        return "plan"
    if _TOOL_CALL_TEXT.match(t):
        name = re.match(r"[a-z_][a-z0-9_]*", t, re.I).group(0).lower()
        return "plan" if name in _PLAN_ONLY_TOOLS else "micro"
    if _CHAIN_PUNCT.search(t) or _PLAN_TEXT.search(t):
        return "plan"
    words = re.findall(r"[A-Za-z0-9_']+", t.lower())
    if not words or len(words) > _MAX_MICRO_WORDS:
        return "plan"
    if words[0] not in _SIMPLE_VERBS:
        return "plan"
    # "x and y" with a second verb-like clause is two intents.
    if " and " in f" {t.lower()} " and any(
            w in _SIMPLE_VERBS for w in words[1:]):
        return "plan"
    return "micro"


# ── Retry policy ────────────────────────────────────────────────────────────

class ToolTimeout(Exception):
    """A TimeoutError raised BY the tool (as opposed to our own deadline,
    which also surfaces as TimeoutError on Python >= 3.11). Transient."""


_TRANSIENT_TYPES = (TimeoutError, asyncio.TimeoutError, ToolTimeout,
                    ConnectionError, InterruptedError, BlockingIOError)
_PERMANENT_TYPES = (ValueError, TypeError, KeyError, IndexError,
                    AttributeError, PermissionError, FileNotFoundError,
                    NotADirectoryError, IsADirectoryError,
                    NotImplementedError, AssertionError)
_TRANSIENT_TEXT = re.compile(
    r"(timed? ?out|temporar|try again|rate.?limit|too many requests|"
    r"\b429\b|\b50[234]\b|connection (reset|refused|aborted)|"
    r"unavailable|busy|overloaded|\bEAGAIN\b)", re.I)
_PERMANENT_TEXT = re.compile(
    r"(invalid|not allowed|permission|denied|forbidden|unauthori[sz]ed|"
    r"not found|unknown tool|unsupported|confirm|missing (required )?arg)",
    re.I)


def is_transient_error(exc: BaseException) -> bool:
    """True when retrying the same call might plausibly succeed."""
    if isinstance(exc, _PERMANENT_TYPES):
        return False
    msg = str(exc)
    if _PERMANENT_TEXT.search(msg):
        return False
    if isinstance(exc, _TRANSIENT_TYPES):
        return True
    return bool(_TRANSIENT_TEXT.search(msg))


# ── Executor ────────────────────────────────────────────────────────────────

@dataclass
class MicroResult:
    status: str                      # done | failed | awaiting_user
    result: Any = None
    error: str | None = None
    attempts: int = 0
    duration_ms: int = 0
    task_id: int | None = None       # row id when recorded, else None
    extra: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == "done"


_MAX_RETRIES = 5
_MAX_TIMEOUT_S = 600.0
_DEFAULT_TIMEOUT_S = 30.0
_BACKOFF_BASE_S = 0.25
_BACKOFF_CAP_S = 2.0


class MicroExecutor:
    """Run a single tool call without planner / agent involvement.

    `dispatch(tool, args)` may be sync or async (sync callables run in a
    worker thread so the loop is never blocked; note a timed-out sync call
    cannot be killed, only abandoned). `store` is any object exposing
    `record_completed(...)` (default: `core.tasks`, used only if its database
    is connected); pass `store=False` to disable history recording.
    `sleep` is injectable for tests.
    """

    def __init__(self, dispatch: Callable[..., Any], store: Any = None, *,
                 sleep: Callable[[float], Any] | None = None,
                 worker_name: str = "micro"):
        if not callable(dispatch):
            raise TypeError("dispatch must be callable")
        self._dispatch = dispatch
        self._store = store
        self._sleep = sleep or asyncio.sleep
        self._worker_name = worker_name

    # -- public -------------------------------------------------------------

    async def run(self, tool: str, args: dict | None = None, *,
                  timeout_s: float | None = _DEFAULT_TIMEOUT_S,
                  retries: int = 1, verify: dict | None = None,
                  priority: int = 5) -> MicroResult:
        """Execute one call. Never raises for tool/validation failures
        (asyncio.CancelledError still propagates). `retries` is the number
        of EXTRA attempts allowed, used only for transient errors."""
        t0 = time.monotonic()
        bad = self._validate(tool, args, timeout_s, retries, verify, priority)
        if bad:
            return self._finish(t0, "failed", error=bad, attempts=0,
                                tool=str(tool), args={}, record=False)
        args = dict(args or {})
        retries = min(int(retries), _MAX_RETRIES)
        timeout = self._clamp_timeout(timeout_s)

        if _killswitch_active():
            return self._finish(t0, "failed", error="killswitch active",
                                attempts=0, tool=tool, args=args,
                                priority=priority, verify=verify)

        attempts = 0
        last_err = ""
        while True:
            attempts += 1
            pre_url = await self._pre_url(verify)
            try:
                result = await self._call(tool, args, timeout)
            except asyncio.CancelledError:
                raise
            except asyncio.TimeoutError:
                last_err = f"timeout after {timeout:g}s"
                if attempts <= retries:
                    await self._backoff(attempts)
                    continue
                return self._finish(t0, "failed", error=last_err,
                                    attempts=attempts, tool=tool, args=args,
                                    priority=priority, verify=verify)
            except Exception as e:
                last_err = f"{type(e).__name__}: {str(e)[:200]}"
                if _refusal.is_refusal(e):
                    # A gate said no: never retried, never "transient".
                    return self._finish(t0, "failed", error=_refusal.as_error(e),
                                        attempts=attempts, tool=tool, args=args,
                                        priority=priority, verify=verify)
                if CONFIRMATION_SENTINEL in str(e):
                    return self._finish(t0, "awaiting_user", result=str(e)[:4000],
                                        attempts=attempts, tool=tool,
                                        args=args, priority=priority,
                                        verify=verify)
                if attempts <= retries and is_transient_error(e):
                    await self._backoff(attempts)
                    continue
                return self._finish(t0, "failed", error=last_err,
                                    attempts=attempts, tool=tool, args=args,
                                    priority=priority, verify=verify)

            # A confirmation gate is a pause, never a success — and never
            # retried or verified.
            if CONFIRMATION_SENTINEL in str(result)[:200]:
                return self._finish(t0, "awaiting_user", result=result,
                                    attempts=attempts, tool=tool, args=args,
                                    priority=priority, verify=verify)

            from core.tool_result import is_failure as _is_failure
            if _is_failure(result):
                return self._finish(t0, "failed", result=result, error=str(result)[:300],
                                    attempts=attempts, tool=tool, args=args,
                                    priority=priority, verify=verify)
            if _refusal.is_refusal(result):
                return self._finish(t0, "failed", result=result,
                                    error=_refusal.as_error(result),
                                    attempts=attempts, tool=tool, args=args,
                                    priority=priority, verify=verify)

            ok, why = await self._check(verify, result, tool, args, pre_url)
            if not ok:
                return self._finish(t0, "failed", result=result, error=why,
                                    attempts=attempts, tool=tool, args=args,
                                    priority=priority, verify=verify)
            return self._finish(t0, "done", result=result, attempts=attempts,
                                tool=tool, args=args, priority=priority,
                                verify=verify)

    def run_sync(self, *a: Any, **kw: Any) -> MicroResult:
        """Blocking convenience wrapper; must not be called from a running
        event loop."""
        return asyncio.run(self.run(*a, **kw))

    # -- internals ----------------------------------------------------------

    @staticmethod
    def _validate(tool, args, timeout_s, retries, verify, priority) -> str | None:
        if not isinstance(tool, str) or not tool.strip():
            return "invalid tool name"
        if args is not None and not isinstance(args, dict):
            return "args must be a dict"
        if timeout_s is not None:
            if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)):
                return "timeout_s must be a number"
            if not timeout_s > 0:
                return "timeout_s must be > 0"
        if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
            return "retries must be a non-negative int"
        if verify is not None and not isinstance(verify, dict):
            return "verify must be a dict"
        if (isinstance(priority, bool) or not isinstance(priority, int)
                or not 0 <= priority <= 9):
            return "priority must be an int 0..9"
        return None

    @staticmethod
    def _clamp_timeout(timeout_s: float | None) -> float:
        if timeout_s is None:
            return _DEFAULT_TIMEOUT_S
        return min(float(timeout_s), _MAX_TIMEOUT_S)

    async def _call(self, tool: str, args: dict, timeout: float) -> Any:
        async def _go() -> Any:
            try:
                if inspect.iscoroutinefunction(self._dispatch):
                    return await self._dispatch(tool, args)
                out = await asyncio.to_thread(self._dispatch, tool, args)
                if inspect.isawaitable(out):
                    out = await out
                return out
            except TimeoutError as e:   # tool's own timeout, not our deadline
                raise ToolTimeout(f"TimeoutError: {str(e)[:150]}") from e
        return await asyncio.wait_for(_go(), timeout=timeout)

    async def _backoff(self, attempt: int) -> None:
        delay = min(_BACKOFF_CAP_S, _BACKOFF_BASE_S * (2 ** (attempt - 1)))
        r = self._sleep(delay)
        if inspect.isawaitable(r):
            await r

    @staticmethod
    async def _pre_url(verify: dict | None) -> str | None:
        if not verify or str(verify.get("kind", "")).lower() != "url_changed":
            return None
        try:
            from core.worker import _browser_url  # lazy: heavy import
            return await asyncio.to_thread(_browser_url)
        except Exception:
            return None

    @staticmethod
    async def _check(verify: dict | None, result: Any, tool: str, args: dict,
                     pre_url: str | None) -> tuple[bool, str]:
        if not verify:
            return True, ""
        try:
            from core.worker import _verify  # lazy; reuse, don't copy
            ok, why = await asyncio.to_thread(
                _verify, verify, result, tool, args, pre_url)
        except Exception as e:
            return False, f"verify error: {type(e).__name__}: {str(e)[:150]}"
        return bool(ok), str(why or "verification failed")

    def _finish(self, t0: float, status: str, *, result: Any = None,
                error: str | None = None, attempts: int, tool: str,
                args: dict, priority: int = 5, verify: dict | None = None,
                record: bool = True) -> MicroResult:
        dur_s = max(0.0, time.monotonic() - t0)
        res = MicroResult(status=status, result=result, error=error,
                          attempts=attempts, duration_ms=int(dur_s * 1000))
        if record:
            res.task_id = self._record(res, dur_s, tool, args, priority, verify)
        return res

    def _record(self, res: MicroResult, dur_s: float, tool: str, args: dict,
                priority: int, verify: dict | None) -> int | None:
        store = self._store
        if store is False:
            return None
        if store is None:
            from core import tasks as store  # noqa: PLC0415
            if getattr(store, "_DB", None) is None:
                return None            # task DB not connected: skip silently
        try:
            goal = f"{tool} {_short_args(args)}".strip()[:200]
            return store.record_completed(
                goal, tool, args, status=res.status,
                result=None if res.result is None else str(res.result)[:4000],
                error=res.error, attempts=res.attempts, duration_s=dur_s,
                priority=priority, kind="micro", verify=verify,
                worker=self._worker_name,
            )
        except Exception as e:         # history must never break the call
            _log.warning("micro_record_failed", extra={"error": str(e)[:200]})
            return None


def _short_args(args: dict) -> str:
    try:
        parts = [f"{k}={str(v)[:40]!r}" for k, v in list(args.items())[:4]]
    except Exception:
        return ""
    return " ".join(parts)


def _killswitch_active() -> bool:
    try:
        from core import killswitch
        return bool(killswitch.is_active())
    except Exception:
        return False
