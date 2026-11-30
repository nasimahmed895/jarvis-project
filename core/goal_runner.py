"""
GoalRunner - the connection between delegated goals and verified outcomes.

Cycle 2 built the parts (criteria, planner, worker, goal store, independent
verification). This module wires them into one honest lifecycle:

    delegate(goal)
        derive acceptance criteria (or take the owner's)  -> goals
        plan the work and pre-flight it                   -> planner + goals
        commit the plan as a task, record the run         -> tasks + goal_store
    ... TaskWorker executes the task (gated steps park as awaiting_user) ...
    on_task_terminal(task_id, status)          (worker terminal listener)
        collect observations from the real step records
        verify EVERY criterion with evidence              -> verification
        persist, render the report, notify with the report's own verdict

"A click is not success; a generated file is not a completed task": a run is
"completed" only when every required criterion is verified with non-empty
evidence (goals.can_complete is the single rule). A task that merely finished,
or a tool that merely said "ok", proves nothing.

Honesty rules enforced here
  * Criteria are never invented. No usable criteria -> status "blocked" and
    the report says exactly what the owner must supply; nothing is planned.
  * A missing tool blocks the run BEFORE any step executes.
  * A failed / cancelled / denied task is still verified (a criterion may
    hold), but cannot become "completed" without verified criteria.
  * The notification text is derived from verification.effective_status, so it
    can never claim more than the report.
  * Idempotent and resume-safe: a finished run is never re-verified, and
    reconcile() finishes runs whose task ended while the app was down.

Blocking: plan / verification calls hit an LLM. Use delegate_async from an
event loop. The worker listener (on_task_terminal) is invoked off the loop by
TaskWorker, so slow judges never stall task execution.
"""
from __future__ import annotations

import asyncio
import functools
import json
import re
import threading
import time
from typing import Any, Callable, Iterable, Optional

from core import goals as _goals
from core import planner as _planner
from core import tasks as _tasks
from core import verification as _verification
from core import refusal as _refusal
from core.goal_store import DEFAULT_PATH, OPEN_STATUSES, GoalRun, GoalStore
from core.logging_setup import get_logger

_log = get_logger(__name__)

TERMINAL_TASK_STATUSES = ("done", "failed", "cancelled")
MAX_GOAL_CHARS = 2000
# Tools a goal's plan must never use: the goal tool itself (a plan that
# delegates a goal that plans a goal ...).
EXCLUDED_TOOLS = frozenset({"goal", "schedule"})   # review H1: plans never manage schedules

# Observation budget handed to verification (the judge keeps the last 6000).
OBSERVATION_TOTAL_CHARS = 5500
OBSERVATION_MIN_STEP_CHARS = 300

OWNER_SELF_VERIFY_NOTE = ("owner allowed self-verification of judged criteria "
                          "(single provider)")
OWNER_NEEDS_CRITERIA = (
    "Owner must supply 2-6 concrete, checkable acceptance criteria for this goal, "
    "e.g. a file path that must exist, text a result must contain, or a named "
    "recipient. Vague statements ('it works', 'task is done') are rejected.")

_UNKNOWN_TOOL = re.compile(r"unknown tool (['\"])(.*?)\1")

try:                                    # secrets must never reach a judge or a report
    from core.providers.redact import redact as _redact
except Exception:                       # pragma: no cover - redaction is best effort
    def _redact(text: object, extra_secrets: tuple = ()) -> str:
        return str(text)


def _is_content_refusal(exc: BaseException) -> bool:
    try:
        from core.providers.types import ContentRefusedError
    except Exception:
        return False
    seen, e = 0, exc
    while e is not None and seen < 5:
        if isinstance(e, ContentRefusedError):
            return True
        e, seen = (e.__cause__ or e.__context__), seen + 1
    return False


def _decl_name(d: Any) -> str:
    try:
        n = d.get("name") if isinstance(d, dict) else getattr(d, "name", None)
    except Exception:
        n = None
    return str(n) if n else ""


def _clip(text: Any, n: int) -> str:
    s = " ".join(str(text if text is not None else "").split())
    return s if len(s) <= n else s[: max(0, n - 3)] + "..."


class GoalRunner:
    """See module docstring. All collaborators are injectable for tests."""

    def __init__(self, store: Optional[GoalStore] = None, *,
                 planner: Any = None,
                 declarations_provider: Optional[Callable[[], Iterable[Any]]] = None,
                 router_provider: Optional[Callable[[], Any]] = None,
                 notify: Optional[Callable[[str], None]] = None,
                 observations_fn: Optional[Callable[[int], str]] = None,
                 executor_provider_fn: Optional[Callable[[], Optional[str]]] = None) -> None:
        self._store = store
        self._store_lock = threading.Lock()
        self._planner = planner if planner is not None else _planner
        self._declarations = declarations_provider
        self._router_provider = router_provider
        self._notify = notify
        self._observations_fn = observations_fn
        self._executor_fn = executor_provider_fn
        self._lock = threading.RLock()          # delegate link/executing vs terminal claim
        self._finishing: set[int] = set()       # run ids being verified right now
        # Background reconcile lifecycle (Phase 0 / C6). Exactly one sweep
        # thread per runner; a request that arrives while one is running is
        # folded into a single follow-up pass, never a second thread.
        self._rec_lock = threading.Lock()
        self._rec_thread: Optional[threading.Thread] = None
        self._rec_again = False
        self._rec_stop = threading.Event()
        self._rec_starts = 0                    # threads actually started (observability/tests)
        self._close_listeners: list = []        # fn(run) after a run is closed (P4-05)
        self._rec_errors: list = []

    def add_close_listener(self, fn: Callable[[GoalRun], None]) -> None:
        """Called with the final run after verification closes it (goal
        trees advance on this event)."""
        if fn not in self._close_listeners:
            self._close_listeners.append(fn)

    def _fire_closed(self, run: GoalRun) -> None:
        for fn in list(self._close_listeners):
            try:
                fn(run)
            except Exception as exc:
                _log.error("goal close listener failed: %s", type(exc).__name__)

    def update_collaborators(self, **kwargs: Any) -> None:
        """Refresh the injectable providers of a live runner (reconnect path).
        Only the given keys change; the store, locks and in-flight claims stay."""
        mapping = {"declarations_provider": "_declarations",
                   "router_provider": "_router_provider",
                   "notify": "_notify",
                   "observations_fn": "_observations_fn",
                   "executor_provider_fn": "_executor_fn",
                   "planner": "_planner"}
        unknown = set(kwargs) - set(mapping)
        if unknown:
            raise TypeError(f"unknown collaborator(s): {sorted(unknown)}")
        for k, v in kwargs.items():
            if k == "planner" and v is None:
                continue
            setattr(self, mapping[k], v)

    # ------------------------------------------------------------------ store
    @property
    def store(self) -> GoalStore:
        with self._store_lock:
            if self._store is None:
                self._store = GoalStore()       # DEFAULT_PATH (gitignored), opened lazily
            return self._store

    # --------------------------------------------------------------- delegate
    def delegate(self, goal: str, criteria: Optional[list] = None, *,
                 owner_confirms_single_provider: bool = False,
                 executor_provider: Optional[str] = None,
                 role: Optional[str] = None) -> GoalRun:
        """Plan and start a goal. Returns the stored run (status "executing",
        "blocked" or "failed"). Raises ValueError only for an unusable goal
        string. Never executes anything unless criteria AND feasibility pass."""
        goal = self._clean_goal(goal)
        if role:
            from core import roles as _roles_chk
            if _roles_chk.get(role) is None:      # before any model call
                spec = _goals.manual_spec(goal, [])
                spec.blockers.append(f"unknown role {role!r}")
                return self._record_closed(spec, "blocked", executor_provider)
        if criteria:
            spec = _goals.manual_spec(goal, self._coerce_criteria(criteria))
        else:
            spec = _goals.derive_criteria(goal)
        if spec.criteria_source == "manual_required":
            spec.blockers.append(OWNER_NEEDS_CRITERIA)
            return self._record_closed(spec, "blocked", executor_provider)

        try:
            decls = [d for d in list(self._declarations() if self._declarations else [])
                     if _decl_name(d) and _decl_name(d) not in EXCLUDED_TOOLS]
        except Exception as exc:
            decls = []
            spec.blockers.append(f"tool catalogue unavailable ({type(exc).__name__})")
        role_obj = None
        if role:
            from core import roles as _roles
            role_obj = _roles.get(role)
            if role_obj is None:
                spec.blockers.append(f"unknown role {role!r}")
                return self._record_closed(spec, "blocked", executor_provider)
            # P4-02: the planner only sees the role's tools.
            decls = _roles.filter_declarations(role_obj, decls)
        if not decls:
            if not spec.blockers:
                spec.blockers.append("no tools are available to plan with")
            return self._record_closed(spec, "blocked", executor_provider)
        names = {_decl_name(d) for d in decls}

        try:
            steps = self._planner.plan_goal(goal, decls, log=_log.info)
        except Exception as exc:
            if _is_content_refusal(exc):
                # The model declined to plan this. Never retried elsewhere.
                spec.blockers.append("the AI model refused to plan this goal; "
                                     "nothing was executed")
                return self._record_closed(spec, "blocked", executor_provider)
            text = str(exc) or type(exc).__name__
            m = _UNKNOWN_TOOL.search(text)
            if m:
                tool = m.group(2)
                spec.feasibility = _goals.Feasibility(
                    feasible=False, missing_tools=[tool],
                    blockers=[f"the plan needs tool {tool!r}, which is not available"])
                spec.blockers.extend(spec.feasibility.blockers)
                return self._record_closed(spec, "blocked", executor_provider)
            spec.blockers.append(f"planning failed: {_clip(text, 300)}")
            return self._record_closed(spec, "failed", executor_provider)

        # "speak" is a worker built-in (honest no-op), not a catalogued tool.
        feas = _goals.assess_feasibility(spec, names | {"speak"}, steps=steps)
        if not feas.feasible:
            return self._record_closed(spec, "blocked", executor_provider)
        if role_obj is not None and len(steps or []) > role_obj.max_steps:
            spec.blockers.append(f"plan has {len(steps)} steps; role '{role_obj.id}' "
                                 f"allows at most {role_obj.max_steps}")
            return self._record_closed(spec, "blocked", executor_provider)

        provider = executor_provider or self._executor_provider()
        with self._lock:
            run = self.store.create(spec, executor_provider=provider)
            try:
                from core import roles as _roles
                with _roles.assign_on_create(role_obj.id if role_obj else None):
                    task_id = self._planner.commit_plan(goal, steps)
            except Exception as exc:
                self.store.set_blockers(run.id, list(run.blockers) + [
                    f"could not start the task: {_clip(exc, 300)}"])
                return self.store.set_status(run.id, "failed")
            if role_obj is not None:
                from core import tasks as _tasks_v
                if _tasks_v.role_of(task_id) != role_obj.id:
                    # The role could not be attached: never run it unrestricted.
                    _tasks_v.cancel_task(task_id)
                    self.store.set_blockers(run.id, list(run.blockers) + [
                        "the role could not be attached to the task; it was cancelled"])
                    return self.store.set_status(run.id, "failed")
            self.store.link_task(run.id, task_id)
            if owner_confirms_single_provider:
                self.store.add_note(run.id, OWNER_SELF_VERIFY_NOTE)
            run = self.store.set_status(run.id, "executing")
        # The worker may have finished (and signalled) before the link existed.
        task = self._task(task_id)
        if task and task.get("status") in TERMINAL_TASK_STATUSES:
            self.on_task_terminal(task_id, task["status"])
            run = self.store.get(run.id) or run
        return run

    async def delegate_async(self, goal: str, criteria: Optional[list] = None, **kw: Any) -> GoalRun:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            None, functools.partial(self.delegate, goal, criteria, **kw))

    # ------------------------------------------------------------- cancel
    CANCEL_WAIT_SECONDS = 20.0

    def cancel(self, run_id: int, *, wait: Optional[float] = None) -> Optional[GoalRun]:
        """Owner cancels a goal. In-flight steps are stopped, pending approvals
        withdrawn (core.tasks cancel hooks), and the run is verified and closed
        as "cancelled" immediately - no restart needed. Idempotent: a run that
        is already closed is returned unchanged. None when the id is unknown.

        Evidence of what was actually achieved before the cancel stays in the
        report; a cancelled run can never be reported as completed."""
        run = self.store.get(int(run_id))
        if run is None:
            return None
        if run.status not in OPEN_STATUSES:
            return run
        if not run.task_ids:
            with self._lock:
                fresh = self.store.get(run.id)
                if fresh is not None and fresh.status in OPEN_STATUSES and not fresh.task_ids:
                    self.store.add_note(run.id, "cancelled by the owner before any task was created; "
                                                "nothing was executed")
                    return self.store.set_status(run.id, "cancelled")
            run = self.store.get(run.id) or run
            if run.status not in OPEN_STATUSES:
                return run
        task_id = run.task_ids[-1]
        terminal_status = "cancelled"
        try:
            if not _tasks.cancel_task(task_id):  # hooks: stop work, revoke approvals
                # Nothing to cancel: the task had already ended on its own.
                t = self._task(task_id)
                if t and t.get("status") in TERMINAL_TASK_STATUSES:
                    terminal_status = t["status"]
        except Exception as exc:
            _log.error("goal run %s: cancelling task %s failed: %s", run.id, task_id, exc)
            self.store.add_note(run.id, f"task cancel failed: {type(exc).__name__}: {_clip(exc, 200)}")
        # The worker's cancel hook also fires the terminal listener; whichever
        # gets there first finalises, the other is a no-op. Make sure it is closed.
        self.on_task_terminal(task_id, terminal_status)
        deadline = time.monotonic() + (self.CANCEL_WAIT_SECONDS if wait is None else wait)
        while time.monotonic() < deadline:
            cur = self.store.get(run.id)
            if cur is None or cur.status not in OPEN_STATUSES:
                return cur
            time.sleep(0.05)
        return self.store.get(run.id)

    # ------------------------------------------------------- terminal handling
    def on_task_terminal(self, task_id: int, status: str) -> bool:
        """Verify and close the goal run that owns `task_id`. Returns True when
        this call finalised a run; False when there is none, it is already
        finished, or another thread is finishing it (idempotent no-op)."""
        with self._lock:
            run = self.store.find_by_task(int(task_id))
            if run is None or run.status not in OPEN_STATUSES or run.id in self._finishing:
                return False
            self._finishing.add(run.id)
        try:
            return self._finalise(run, int(task_id), str(status))
        except Exception as exc:
            # Leave the run open ("verifying") so reconcile() retries it; say so.
            _log.error("goal run %s: verification crashed: %s", run.id, exc)
            try:
                self.store.add_note(run.id, f"verification crashed: {type(exc).__name__}: {_clip(exc, 200)}")
            except Exception:
                pass
            return False
        finally:
            with self._lock:
                self._finishing.discard(run.id)

    def _finalise(self, run: GoalRun, task_id: int, task_status: str) -> bool:
        store = self.store
        store.set_status(run.id, "verifying")
        run = store.get(run.id)
        text, step_notes = self._collect(task_id, task_status)
        if task_status == "cancelled":
            store.add_note(run.id, "cancelled by the owner before the task finished; "
                                   "criteria below show what was actually achieved")
        elif task_status != "done":
            store.add_note(run.id, f"the task ended as '{task_status}', not 'done'")
        for n in step_notes:
            store.add_note(run.id, n)
        refused = self._refused_steps(task_id)
        for s in refused:
            store.add_note(run.id, f"step {s.get('idx')} ({s.get('tool')}) was REFUSED: "
                                   f"{_clip(_redact(_refusal.reason_of(s.get('error'))), 200)}")
        run = store.get(run.id)
        allow = any(n == OWNER_SELF_VERIFY_NOTE for n in run.notes)
        # A refused step means part of the plan was not allowed to happen:
        # the goal is BLOCKED (evidence still recorded), never COMPLETED.
        override = "cancelled" if task_status == "cancelled" else ("blocked" if refused else None)
        _verification.verify_goal(
            run, executor_provider=run.executor_provider or self._executor_provider(),
            router=self._router(), observations=text,
            allow_single_provider=allow, store=store,
            status_override=override)
        final = store.get(run.id)
        self._announce(final)
        self._fire_closed(final)
        return True

    def _announce(self, run: GoalRun) -> None:
        try:
            from core import notify as _nt
            durable = _nt.app_queue() is not None
        except Exception:
            durable = False
        if self._notify is None and not durable:
            return
        label = _verification.LABELS.get(_verification.effective_status(run), "ATTEMPTED")
        unresolved = [c.id for c in run.criteria if c.required
                      and not _goals.is_verified(run.results.get(c.id))]
        tail = f" (unproven: {', '.join(unresolved)})" if unresolved else ""
        text = f"Goal #{run.id} {label}: {_clip(run.goal, 80)}{tail}"
        try:
            from core import notify as _nt
            if _nt.app_queue() is not None:
                # Durable, delivered once (HUD + dashboard), survives restarts.
                _nt.publish(text, kind="goal", dedup_key=f"goal:{run.id}:{run.status}")
                return
        except Exception as exc:
            _log.error("goal notify (durable) failed: %s", exc)
        try:
            self._notify(text)
        except Exception as exc:
            _log.error("goal notify failed: %s", exc)

    def _refused_steps(self, task_id: int) -> list:
        try:
            return [s for s in _tasks.task_steps(task_id)
                    if s.get("status") == "failed" and _refusal.is_refusal_record(s.get("error") or "")]
        except Exception:
            return []

    # --------------------------------------------------------- observations
    def _collect(self, task_id: int, task_status: str) -> tuple:
        """(observation text, per-step caveat notes) from the real step rows."""
        if self._observations_fn is not None:
            try:
                return str(self._observations_fn(task_id) or ""), []
            except Exception as exc:
                return "", [f"observations unavailable: {type(exc).__name__}"]
        try:
            steps = _tasks.task_steps(task_id)
        except Exception as exc:
            return "", [f"task #{task_id} records unavailable: {type(exc).__name__}"]
        if not steps:
            return "", [f"task #{task_id} has no step records"]
        per = max(OBSERVATION_MIN_STEP_CHARS, OBSERVATION_TOTAL_CHARS // len(steps))
        blocks: list = []
        notes: list = []
        for s in steps:
            head = f"[step {s.get('idx')} tool={s.get('tool')} status={s.get('status')}]"
            if s.get("status") == "done":
                body = f"result: {_clip(_redact(s.get('result') or ''), per - len(head) - 10)}"
            else:
                # Output of a step that did not succeed is NOT evidence of success.
                body = f"error: {_clip(_redact(s.get('error') or s.get('status')), 200)}"
                notes.append(f"step {s.get('idx')} '{_clip(s.get('verb'), 40)}' "
                             f"({s.get('tool')}) {s.get('status')}: "
                             f"{_clip(_redact(s.get('error') or 'no detail'), 200)}")
            blocks.append(f"{head}\n{body}")
        return "\n".join(blocks), notes

    # --------------------------------------------------------------- reconcile
    def reconcile(self) -> list:
        """Resume-safe sweep after a restart. Open runs whose task already
        ended are verified now; runs whose task still waits (awaiting_user,
        running) stay "executing"; runs that never got a task are closed as
        failed. Returns the ids of runs that changed."""
        if self._store is None and not DEFAULT_PATH.exists():
            return []                       # nothing was ever delegated; create nothing
        updated: list = []
        for run in self.store.list_open():
            if self._rec_stop.is_set() and threading.current_thread() is self._rec_thread:
                break                       # shutdown requested: leave the rest for next start
            with self._lock:
                if run.id in self._finishing:
                    continue
            if not run.task_ids:
                with self._lock:            # a delegate() may be mid-flight in this process
                    fresh = self.store.get(run.id)
                    if fresh is None or fresh.task_ids or fresh.status not in OPEN_STATUSES:
                        continue
                    self.store.add_note(run.id, "interrupted before a task was created; "
                                                "nothing was executed")
                    self.store.set_status(run.id, "failed")
                updated.append(run.id)
                continue
            task_id = run.task_ids[-1]
            task = self._task(task_id)
            if task is None:
                self.store.add_note(run.id, f"task #{task_id} record is missing; verifying from the world only")
                if self.on_task_terminal(task_id, "failed"):
                    updated.append(run.id)
                continue
            if task.get("status") in TERMINAL_TASK_STATUSES:
                if self.on_task_terminal(task_id, task["status"]):
                    updated.append(run.id)
        return updated

    # ------------------------------------------- background reconcile lifecycle
    def start_reconcile(self) -> bool:
        """Run reconcile() on ONE background daemon thread (never the UI thread).

        Idempotent across reconnects: if a sweep is already running, no second
        thread is created; instead one follow-up pass is queued so a terminal
        event that landed mid-sweep is not lost. Returns True when a new thread
        was started, False when the request was folded into the running one.
        After shutdown() a new call starts again (restart)."""
        with self._rec_lock:
            self._rec_stop.clear()
            t = self._rec_thread
            if t is not None and t.is_alive():
                self._rec_again = True
                return False
            self._rec_again = False
            t = threading.Thread(target=self._reconcile_loop, daemon=True,
                                 name="goal-reconcile")
            self._rec_thread = t
            self._rec_starts += 1
            t.start()
            return True

    def _reconcile_loop(self) -> None:
        while True:
            if self._rec_stop.is_set():
                break
            try:
                self.reconcile()
            except Exception as exc:          # never silent; the next start retries
                _log.error("goal reconcile failed: %s: %s", type(exc).__name__, _redact(exc))
                self._rec_errors.append(f"{type(exc).__name__}: {_clip(_redact(exc), 200)}")
            with self._rec_lock:
                if self._rec_again and not self._rec_stop.is_set():
                    self._rec_again = False
                    continue
                # Clear ownership under the lock so a concurrent start either
                # queued a pass above or sees no live thread and starts one.
                if self._rec_thread is threading.current_thread():
                    self._rec_thread = None
                return
        with self._rec_lock:
            if self._rec_thread is threading.current_thread():
                self._rec_thread = None

    def reconcile_running(self) -> bool:
        with self._rec_lock:
            return self._rec_thread is not None and self._rec_thread.is_alive()

    def shutdown(self, timeout: float = 5.0) -> bool:
        """Stop the background sweep gracefully: no new pass starts, the run
        being verified right now is allowed to finish (an interrupted verify
        would leave the run 'verifying'; reconcile() retries it next start).
        Returns True when no sweep thread is alive afterwards."""
        self._rec_stop.set()
        with self._rec_lock:
            t = self._rec_thread
            self._rec_again = False
        if t is not None and t is not threading.current_thread():
            t.join(max(0.0, float(timeout)))
            if t.is_alive():
                _log.error("goal reconcile did not stop within %.1fs", timeout)
                return False
        return True

    # ------------------------------------------------------------------ reads
    def get(self, run_id: int) -> Optional[GoalRun]:
        return self.store.get(int(run_id))

    def status(self, run_id: int) -> Optional[dict]:
        run = self.store.get(int(run_id))
        if run is None:
            return None
        eff = _verification.effective_status(run)
        task = None
        if run.task_ids:
            try:
                task = _tasks.task_summary(run.task_ids[-1])
            except Exception:
                task = None
        return {
            "id": run.id, "goal": run.goal, "status": run.status,
            "effective_status": eff,
            "label": _verification.LABELS.get(eff, "ATTEMPTED"),
            "task_ids": list(run.task_ids), "task": task,
            "criteria": [{"id": c.id, "text": c.text, "required": c.required,
                          "state": ("verified" if _goals.is_verified(run.results.get(c.id))
                                    else (run.results[c.id].status if c.id in run.results
                                          else "unchecked"))}
                         for c in run.criteria],
            "blockers": list(run.blockers),
            "warnings": list(run.feasibility.warnings) if run.feasibility else [],
        }

    def report(self, run_id: int) -> Optional[str]:
        run = self.store.get(int(run_id))
        return _verification.render_report(run) if run is not None else None

    def list_runs(self, limit: int = 20) -> list:
        return self.store.list_runs(limit=max(1, min(int(limit), 100)))

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _clean_goal(goal: Any) -> str:
        g = " ".join(str(goal or "").split())
        if not g:
            raise ValueError("goal must be a non-empty string")
        if len(g) > MAX_GOAL_CHARS:
            raise ValueError(f"goal is too long ({len(g)} > {MAX_GOAL_CHARS} characters)")
        return g

    @staticmethod
    def _coerce_criteria(criteria: Any) -> list:
        if not isinstance(criteria, (list, tuple)):
            return []
        out = []
        for c in criteria:
            out.append({"text": c, "kind": "judged"} if isinstance(c, str) else c)
        return out

    def _record_closed(self, spec: Any, status: str, provider: Optional[str]) -> GoalRun:
        """Persist a run that never started executing (blocked / failed)."""
        run = self.store.create(spec, executor_provider=provider or self._executor_provider())
        return self.store.set_status(run.id, status)

    def _task(self, task_id: int) -> Optional[dict]:
        try:
            return _tasks.get_task(int(task_id))
        except Exception:
            return None

    def _router(self) -> Any:
        if self._router_provider is None:
            return None
        try:
            return self._router_provider()
        except Exception:
            return None

    def _executor_provider(self) -> Optional[str]:
        if self._executor_fn is None:
            return None
        try:
            return self._executor_fn() or None
        except Exception:
            return None


# --------------------------------------------------- process-wide singleton
_runner: Optional[GoalRunner] = None
_runner_lock = threading.Lock()


def configure(store: Optional[GoalStore] = None, **kwargs: Any) -> GoalRunner:
    """Build and install a NEW process-wide runner (tests / explicit rebuild).
    The app uses ensure_configured(), which never duplicates the runner."""
    global _runner
    with _runner_lock:
        old, _runner = _runner, GoalRunner(store, **kwargs)
        new = _runner
    if old is not None and old is not new:
        old.shutdown(2.0)               # never leave an orphaned sweep thread behind
    return new


def ensure_configured(store: Optional[GoalStore] = None, **kwargs: Any) -> GoalRunner:
    """Return THE process-wide runner, creating it on first use.

    main.py calls this on every Live-session (re)connect. Unlike configure(),
    a second call never builds a second GoalRunner: the existing one keeps its
    store, locks and in-flight claims and only its providers are refreshed.
    A fresh runner per reconnect (the old behaviour) meant two runners with
    separate `_finishing` sets could verify and announce the same run twice."""
    global _runner
    with _runner_lock:
        if _runner is None:
            _runner = GoalRunner(store, **kwargs)
        else:
            _runner.update_collaborators(**kwargs)
        return _runner


def shutdown(timeout: float = 5.0) -> bool:
    """Stop the singleton's background sweep (app exit). True when stopped."""
    r = _runner
    return True if r is None else r.shutdown(timeout)


def scheduled_fire(row: dict, slot_key: str) -> str:
    """core.scheduler fire hook: a fired schedule becomes a DELEGATED goal
    (criteria -> plan -> worker -> verified outcome), not a bare task row
    that nothing ever executes. Owner-supplied criteria may be stored in the
    schedule's meta {"criteria": [...]}; otherwise they are derived and the
    usual honesty rules apply (vague goal -> BLOCKED, nothing runs).
    Returns "goal:<id>:<status>" for the fire history. Raises when no runner
    is configured (the fire is recorded as failed, never as done)."""
    runner = _runner
    if runner is None:
        raise RuntimeError("goal runner is not configured")
    try:
        meta = json.loads(row.get("meta_json") or "{}")
    except Exception:
        meta = {}
    criteria = meta.get("criteria") if isinstance(meta, dict) else None
    # Review H1: a schedule created from a tainted conversation passes that
    # taint to every goal it starts; an untainted one starts explicitly clean
    # (it must not pick up whatever the live conversation is doing now).
    from core import taint as _taint
    with _taint.inherit_scope((meta.get("tainted_by") if isinstance(meta, dict) else None) or ""):
        run = runner.delegate(str(row.get("goal") or ""), criteria or None)
    if criteria:
        try:   # review L4: criteria came through a tool call, not typed by the owner
            runner.store.add_note(run.id, "acceptance criteria were supplied via the schedule "
                                          "(model tool call); they are not owner-authored")
        except Exception:
            pass
    if runner._notify is not None:
        try:
            runner._notify(f"SYS: Scheduled '{_clip(row.get('name') or row.get('goal'), 40)}' "
                           f"started as goal #{run.id} ({run.status}).")
        except Exception:
            pass
    return f"goal:{run.id}:{run.status}"


def get_runner() -> Optional[GoalRunner]:
    """The configured runner, or None when main.py has not configured one."""
    return _runner


def reset() -> None:
    """Drop the singleton (tests)."""
    global _runner
    with _runner_lock:
        old, _runner = _runner, None
    if old is not None:
        old.shutdown(2.0)
