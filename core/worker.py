"""
Agent worker loop.

Lives as a long-running asyncio task inside the main Live session TaskGroup.
Polls the task store for ready steps, dispatches each to the registered
action handler (or the inline tool dispatcher passed in), verifies the
result, and advances or fails the step. Reports progress through a notify
callback — in production that is `JarvisLive.plugin_say` + `ui.write_log`,
so the user hears the agent finishing a task without having to ask.

Resilience:
  - A tool raising just fails that step; other tasks keep moving.
  - On startup, any step left in 'running' from a prior crash is reset
    back to 'planned' — the worker tries again rather than leaving zombies.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import sqlite3
import time
import traceback
from typing import Any, Awaitable, Callable

from core import tasks as _tasks
from core import journal as _journal
from core import gemini as _gem
from core import planner as _planner
from core import killswitch as _killswitch
from core import confirm as _confirm
from core import approval_queue as _aq
from core import refusal as _refusal
from core import tool_result as _tool_result
from core.resource_gate import OPEN_GATE


# How often to poll for ready work. The main loop is event-driven for user
# utterances; the worker is a background heartbeat, so a modest tick is fine.
_POLL_SECONDS = 0.5

# Max concurrent step dispatches per tick. The tool handlers are mostly
# executor-bound (sync), so running many at once mainly costs threads; three
# is plenty for a single human user.
_MAX_INFLIGHT = 3

# Each step may be repaired at most this many times before it is left as
# failed. One repair covers "tool arg was slightly wrong"; two covers a
# chain of retries; three stops an infinite loop.
_MAX_REPAIRS = 2

# Upper bound on strategic replans per task. Replanning is coarser than
# arg-level repair: on terminal failure, the SMART model is asked to amend
# the remaining plan. Two attempts is enough to escape a dead end without
# risking an infinite loop of replans that all fail the same way.
_MAX_REPLANS = 2

# A tool result starting with this means "a human must approve first" — the
# action has NOT happened. The step parks as awaiting_user (see _run_step).
_PENDING_SENTINEL = _confirm.PENDING_SENTINEL

# How often the awaiting-step sweep runs (expiry of unanswered approvals).
_SWEEP_SECONDS = 1.0

# Fallback deadline for an awaiting step that has no queue row to expire it.
_AWAIT_FALLBACK_SECONDS = _confirm.TIMEOUT_SECONDS + 30.0


Dispatcher = Callable[[str, dict], Awaitable[str]]
Notifier = Callable[[str], None]
DeclarationProvider = Callable[[], list[dict]]


class TaskWorker:
    """Owns one asyncio task that drains ready steps from the SQLite store.

    Parameters
    ----------
    dispatch : Dispatcher
        async callable (tool_name, args) → result string. Should raise on
        failure; the worker catches and records the exception. Caller wires
        this to whatever can actually run a tool — in JARVIS that is a thin
        shim that routes through TOOL_DECLARATIONS, action_registry and
        plugin_registry.
    notify : Notifier
        Called with human-readable progress lines. Non-blocking, best-effort.
    """

    def __init__(self, dispatch: Dispatcher,
                 notify: Notifier | None = None,
                 declarations: DeclarationProvider | None = None,
                 resource_gate: Any | None = None,
                 notify_queue: Any | None = None,
                 approval_queue: Any | None = None):
        self._dispatch = dispatch
        # Durable approval queue used to link/expire awaiting steps. None ->
        # the process default (memory/approvals.sqlite); an unusable queue
        # degrades to the in-memory fallback deadline below.
        self._approval_queue = approval_queue
        # approval_id -> confirm outcome, kept so an outcome that arrives
        # before the step has been linked is not lost.
        self._outcomes: dict[int, dict] = {}
        self._await_deadline: dict[int, float] = {}
        self._last_sweep = 0.0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._notify = notify or (lambda _m: None)
        # Declaration provider is read lazily on each replan so plugins that
        # hot-register tools are reflected without a worker restart. Absent
        # provider disables replanning (worker still runs the arg-level repair
        # path exactly as before).
        self._declarations = declarations
        # Gate defaults to the always-open sentinel, so existing callers get
        # exactly the old behavior. Pass a real ResourceGate() when the
        # host might be loaded.
        self._gate = resource_gate if resource_gate is not None else OPEN_GATE
        # Optional durable notification queue. When set, terminal task
        # transitions (done/failed/cancelled) are enqueued for sink fan-out
        # with a dedup key `task:<id>:<status>`. The voice/UI _notify path
        # still fires in parallel for immediacy.
        self._notify_queue = notify_queue
        self._stop = asyncio.Event()
        # Event-driven wake — tasks.subscribe hands us a thread-safe setter so
        # user turns and step completions kick the loop immediately rather
        # than waiting for the next poll tick. The 0.5s sleep below is the
        # fallback heartbeat when nothing fired.
        self._nudge = asyncio.Event()
        self._inflight: dict[int, asyncio.Task] = {}
        self._dispatch_at: dict[int, float] = {}      # step id -> wall time dispatched
        self._inflight_task: dict[int, int] = {}      # step id -> task id
        # Terminal-task listeners (task_id, status) - e.g. the goal runner.
        self._terminal_listeners: list[Callable[[int, str], None]] = []
        self._listener_futures: list[Any] = []

    def add_terminal_listener(self, cb: Callable[[int, str], None]) -> None:
        """Call `cb(task_id, status)` whenever a task becomes done / failed /
        cancelled. Inside a running loop the call is made in an executor
        thread (a listener may block on an LLM); a listener that raises is
        logged and ignored - it can never break the worker."""
        if cb not in self._terminal_listeners:
            self._terminal_listeners.append(cb)

    def remove_terminal_listener(self, cb: Callable[[int, str], None]) -> None:
        try:
            self._terminal_listeners.remove(cb)
        except ValueError:
            pass

    def _fire_terminal(self, task_id: int, status: str) -> None:
        def _call(cb):
            try:
                cb(task_id, status)
            except Exception as e:
                print(f"[Worker] terminal listener failed: {e}")
        listeners = list(self._terminal_listeners)
        if not listeners:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        for cb in listeners:
            if loop is None:
                _call(cb)
                continue
            try:
                self._listener_futures = [f for f in self._listener_futures
                                          if not f.done()]
                self._listener_futures.append(loop.run_in_executor(None, _call, cb))
            except Exception as e:
                print(f"[Worker] terminal listener dispatch failed: {e}")

    async def drain_terminal_listeners(self) -> None:
        """Await listener calls started so far (tests / orderly shutdown)."""
        pending = [f for f in self._listener_futures if not f.done()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        """Main loop. Awaits until stop() is called or cancelled.

        Wake pattern: block on `self._nudge` with a `_POLL_SECONDS` timeout.
        Any task-store mutation sets the nudge from any thread via
        `loop.call_soon_threadsafe`, so new work is picked up with near-zero
        latency; the timeout is just the safety heartbeat.
        """
        loop = asyncio.get_event_loop()
        self._loop = loop
        def _wake():
            try:
                loop.call_soon_threadsafe(self._nudge.set)
            except RuntimeError:
                pass   # loop already closed
        _tasks.subscribe(_wake)
        # Owner cancellations (agent tool, dashboard stop, goal cancel) stop
        # in-flight work and close the owning goal straight away.
        _tasks.add_cancel_hook(self._on_task_cancelled)
        # Hear about HUD approve/deny/timeout so awaiting steps resolve.
        _confirm.add_outcome_listener(self.on_confirm_outcome)
        self._rehydrate()
        self._notify("SYS: Agent worker online.")
        try:
            while not self._stop.is_set():
                try:
                    await self._tick()
                except Exception as e:
                    print(f"[Worker] tick error: {e}")
                    traceback.print_exc()
                try:
                    await asyncio.wait_for(self._nudge.wait(),
                                           timeout=_POLL_SECONDS)
                except asyncio.TimeoutError:
                    pass
                self._nudge.clear()
        finally:
            _tasks.unsubscribe(_wake)
            _tasks.remove_cancel_hook(self._on_task_cancelled)
            _confirm.remove_outcome_listener(self.on_confirm_outcome)
            self._loop = None
            for t in list(self._inflight.values()):
                t.cancel()

    def _rehydrate(self) -> None:
        """Any step left 'running' from a prior crash is reset to 'planned'
        so the next tick will retry it. Tasks whose status is 'running'
        stay that way — we have no way to know if they finished, so let the
        step state dictate truth.

        'awaiting_user' steps are deliberately left alone: re-planning them
        would re-run a gated action. They are expired by the sweep once their
        approval row (or, with no row, a fresh fallback deadline) runs out."""
        for s in _tasks.list_tasks(status="running"):
            for step in _tasks.task_steps(s["id"]):
                if step["status"] == "running":
                    if _tool_result.has_side_effects(step.get("tool") or "", step.get("args") or {}):
                        # P2-04: it may have acted before the crash; running
                        # it again could send/pay/move twice. Fail honestly.
                        _tasks.set_step_status(
                            step["id"], "failed",
                            error=(f"{_tool_result.FAILED_PREFIX} interrupted by a restart "
                                   f"mid-action; not retried automatically to avoid a "
                                   f"duplicate side effect - check the result manually"))
                        self._cancel_dependents(s["id"], step["id"])
                        continue
                    _tasks.set_step_status(
                        step["id"], "planned",
                        error="(restarted after crash)",
                    )
                elif step["status"] == "awaiting_user":
                    if self._reask_after_restart(step):
                        continue
                    self._await_deadline.setdefault(
                        step["id"], time.monotonic() + _AWAIT_FALLBACK_SECONDS)

    def _reask_after_restart(self, step: dict) -> bool:
        """P1.3 - a step parked by a PREVIOUS process cannot be approved (the
        stored action died with that process). Instead of letting it expire,
        expire its old approval rows ("restart") and put the step back to
        'planned': the next dispatch goes through the real gates again, which
        re-evaluate the stored arguments and raise a FRESH approval (new token,
        new row, new args hash). Nothing runs without a new human decision.
        Approvals raised by this process (e.g. a Live reconnect re-created the
        worker) are left alone. Returns True when the step was re-queued."""
        q = self._queue()
        if q is None:
            return False
        try:
            rows = q.all_for_step(step["id"])
        except Exception:
            return False
        if not rows:
            return False
        if any(_confirm.issued_in_this_process(r["id"], q) for r in rows):
            return False                       # live in this process: not a restart
        if any(r["status"] in ("approved", "consumed") for r in rows):
            return False                       # decided before the restart: let the sweep/outcome settle it
        for r in rows:
            if r["status"] == "pending":
                try:
                    q.expire(r["id"])
                except Exception:
                    pass
        _tasks.set_step_status(step["id"], "planned",
                               error="(approval re-requested after restart)")
        _journal.write("step_reask_after_restart", task_id=step["task_id"],
                       step_id=step["id"], tool=step.get("tool"))
        self._notify(f"SYS: '{step.get('verb')}' needs your approval again (JARVIS restarted).")
        return True

    async def _tick(self) -> None:
        # Honor the emergency stop before anything else.
        if _killswitch.is_active():
            # Emergency stop (P1.6): cancel in-flight work and dispatch
            # nothing new, but stay alive so ticking resumes after the owner
            # resets the switch (it used to stop the worker for the rest of
            # the Live session).
            for t in list(self._inflight.values()):
                t.cancel()
            return
        self._sweep_awaiting()
        # Reap finished dispatches.
        for sid in list(self._inflight):
            t = self._inflight[sid]
            if t.done():
                self._inflight.pop(sid, None)
                self._dispatch_at.pop(sid, None)
                self._inflight_task.pop(sid, None)
                # Any uncaught exception is already stored by _run_step; log
                # anything that slipped past.
                try:
                    t.result()
                except asyncio.CancelledError:
                    pass
                except Exception as e:  # defensive
                    print(f"[Worker] step {sid} dispatch lost: {e}")

        # P1.8: the cap shrinks under CPU/RAM pressure (8 GB target); the
        # open gate used in tests always answers _MAX_INFLIGHT.
        try:
            cap = int(self._gate.suggested_inflight(_MAX_INFLIGHT))
        except Exception:
            cap = _MAX_INFLIGHT
        free = max(1, min(cap, _MAX_INFLIGHT)) - len(self._inflight)
        if free <= 0:
            return
        # Resource gate — pause new dequeues under heavy load. In-flight
        # steps keep running; only new work is deferred for one tick.
        if not self._gate.allow():
            return
        ready = _tasks.ready_steps(limit=free)
        for step in ready:
            if step["id"] in self._inflight:
                continue
            _tasks.set_step_status(step["id"], "running")
            fresh = _tasks.get_step(step["id"])
            if fresh is None or fresh["status"] != "running":
                continue    # cancelled between ready_steps() and now: never dispatch it
            # First running step promotes its parent task.
            parent = _tasks.get_task(step["task_id"])
            if parent and parent["status"] == "planned":
                _tasks.set_task_status(step["task_id"], "running")
                self._notify(f"SYS: Task #{step['task_id']} started — {parent['goal'][:60]}")
            self._dispatch_at[step["id"]] = time.time()
            self._inflight_task[step["id"]] = step["task_id"]
            self._inflight[step["id"]] = asyncio.create_task(self._run_step(step))

    async def _run_step(self, step: dict) -> None:
        sid = step["id"]
        tool = step["tool"]
        args = dict(step["args"] or {})
        verb = step["verb"]
        verify = step.get("verify") or {}
        task_id = step["task_id"]
        repairs = 0
        _journal.write("step_start", task_id=task_id, step_id=sid,
                       tool=tool, verb=verb, args=args)
        try:
            while True:
                pre_url = (_browser_url()
                           if verify.get("kind") == "url_changed" else None)
                if tool == "speak":
                    text = str(args.get("text", ""))
                    self._notify(f"SYS: {verb}: {text}")
                    _tasks.set_step_status(sid, "done", result=text)
                    _journal.write("step_done", step_id=sid, verb=verb,
                                   tool=tool, result=text, repairs=repairs)
                    return
                # P2-04: every step has a budget (planner value, else per-tool default).
                timeout_s = step.get("timeout_s") or _tool_result.timeout_for(tool)
                dispatched_at = time.time()
                try:
                    from core import roles as _roles
                    _role = _roles.role_for_task(task_id)      # P4-02: owner-assigned role
                    with _confirm.step_scope(sid), _roles.role_scope(_role):
                        if timeout_s and float(timeout_s) > 0:
                            result = await asyncio.wait_for(
                                self._dispatch(tool, args),
                                timeout=float(timeout_s),
                            )
                        else:
                            result = await self._dispatch(tool, args)
                except asyncio.TimeoutError:
                    err = f"timeout after {timeout_s}s"
                    _journal.write("step_timeout", step_id=sid, tool=tool,
                                   args=args, timeout_s=timeout_s,
                                   repairs=repairs)
                    if _tool_result.has_side_effects(tool, args):
                        # The action may still complete in its thread: the
                        # outcome is UNKNOWN. Replanning could repeat it.
                        err = (f"{_tool_result.FAILED_PREFIX} timeout after {timeout_s}s - "
                               f"outcome unknown; not retried to avoid a duplicate action")
                        _tasks.set_step_status(sid, "failed", error=err)
                        self._cancel_dependents(task_id, sid)
                        self._notify(f"SYS: ✗ {verb} — {err}")
                        return
                    _tasks.set_step_status(sid, "failed", error=err)
                    if await self._attempt_replan(task_id, step, err):
                        return
                    self._notify(f"SYS: ✗ {verb} — {err}")
                    return
                except Exception as e:
                    if _refusal.is_refusal(e):
                        # A gate said no. Never "repair" the arguments or
                        # replan around it: that is retrying the refused act.
                        self._fail_refused(step, e)
                        return
                    err = f"{type(e).__name__}: {str(e)[:200]}"
                    _journal.write("step_error", step_id=sid, tool=tool,
                                   args=args, error=err, repairs=repairs)
                    if repairs < _MAX_REPAIRS:
                        patched = await self._repair(step, args, err)
                        if patched is not None:
                            args = patched
                            repairs += 1
                            continue
                    _tasks.set_step_status(sid, "failed", error=err)
                    if await self._attempt_replan(task_id, step, err):
                        return
                    self._notify(f"SYS: ✗ {verb} — {err}")
                    return
                if isinstance(result, str) and \
                        result.lstrip().startswith(_PENDING_SENTINEL):
                    # The tool did NOT act: it raised an on-screen approval.
                    # Park the step; no verify, no repair, no replan.
                    self._park_awaiting(step, result, dispatched_at)
                    return
                if _refusal.is_refusal(result):
                    # The tool did not act and says so: a failed step, never
                    # a result (it used to pass any step without a verifier).
                    self._fail_refused(step, result)
                    return
                cur = _tasks.get_step(sid)
                if cur is not None and cur["status"] == "cancelled":
                    # Cancelled while the tool was running: its output is not
                    # recorded as an outcome and never marks the step done.
                    _journal.write("step_result_discarded", step_id=sid,
                                   tool=tool, reason="cancelled")
                    return
                if _tool_result.is_failure(result):
                    # The tool reported its own failure (typed): not a result.
                    ok, why = False, str(result)[:300]
                elif not verify and _tool_result.looks_failed(result):
                    # Untyped error sentence from a tool with no declared
                    # verifier (e.g. "dst_path is required"): never a success.
                    ok, why = False, str(result)[:300]
                else:
                    ok, why = _verify(verify or None, result, tool, args,
                                      pre_url=pre_url)
                if ok:
                    _tasks.set_step_status(sid, "done", result=str(result)[:4000])
                    self._notify(f"SYS: ✓ {verb}")
                    _journal.write("step_done", step_id=sid, verb=verb,
                                   tool=tool,
                                   result=str(result)[:600], repairs=repairs)
                    return
                _journal.write("step_verify_fail", step_id=sid, tool=tool,
                               verify=verify, result=str(result)[:400],
                               why=why, repairs=repairs)
                if repairs < _MAX_REPAIRS:
                    patched = await self._repair(step, args, why,
                                                  last_result=str(result)[:400])
                    if patched is not None:
                        args = patched
                        repairs += 1
                        continue
                _tasks.set_step_status(sid, "failed",
                                       result=str(result)[:4000],
                                       error=why)
                if await self._attempt_replan(task_id, step, why):
                    return
                self._notify(f"SYS: ✗ {verb} — {why}")
                return
        except asyncio.CancelledError:
            _tasks.set_step_status(sid, "cancelled")
            _journal.write("step_cancel", step_id=sid)
            raise
        finally:
            self._maybe_finalise_task(task_id)

    # ── owner cancellation ───────────────────────────────────────────────────
    def _on_task_cancelled(self, task_id: int, step_ids: list) -> None:
        """core.tasks cancel hook (any thread), called AFTER the DB rows were
        marked cancelled. Stops what is in flight, withdraws approvals that were
        raised by this task's running dispatches but not linked yet, and fires
        the terminal listeners so the owning goal is verified and closed now,
        not at the next restart."""
        mine = [sid for sid, tid in list(self._inflight_task.items())
                if tid == task_id]
        # Approvals are linked to their step when raised (confirm.step_scope,
        # propagated into tool threads by run_in_thread) and revoked by
        # confirm's own cancel hook. This hook deliberately does NOT guess at
        # "unlinked" approvals: that could withdraw an unrelated one the owner
        # raised in conversation.
        for sid in step_ids or []:
            self._await_deadline.pop(sid, None)
        _journal.write("task_cancelled", task_id=task_id, steps=list(step_ids or []))

        def _stop_and_announce() -> None:
            for sid in mine:
                t = self._inflight.get(sid)
                if t is not None and not t.done():
                    t.cancel()
            task = _tasks.get_task(task_id)
            goal = task["goal"] if task else ""
            self._notify(f"SYS: Task #{task_id} cancelled — {goal[:60]}")
            self._enqueue_terminal(task_id, "cancelled", goal)

        loop = self._loop
        if loop is not None and loop.is_running():
            try:
                loop.call_soon_threadsafe(_stop_and_announce)
                return
            except RuntimeError:
                pass
        _stop_and_announce()

    # ── approval-gated steps ────────────────────────────────────────────────
    def _queue(self):
        if self._approval_queue is not None:
            return self._approval_queue
        try:
            return _aq.get_default()
        except Exception:
            return None

    def _park_awaiting(self, step: dict, result: str,
                       dispatched_at: float) -> None:
        sid = step["id"]
        cur = _tasks.get_step(sid)
        if cur is not None and cur["status"] == "cancelled":
            return      # cancelled while the tool ran: nothing to wait for
        _tasks.set_step_status(sid, "awaiting_user",
                               result=str(result)[:4000])
        self._await_deadline[sid] = time.monotonic() + _AWAIT_FALLBACK_SECONDS
        approval_id = self._link_approval(step, dispatched_at)
        _journal.write("step_awaiting_user", task_id=step["task_id"],
                       step_id=sid, tool=step["tool"], verb=step["verb"],
                       approval_id=approval_id)
        self._publish(f"SYS: ⏸ {step['verb']} — waiting for your approval",
                      kind="approval", key=f"await:{sid}:{dispatched_at:.0f}")
        # The user may already have answered before we linked the step.
        early = self._outcomes.pop(approval_id, None) if approval_id else None
        if early is not None:
            self._apply_outcome(sid, early)

    def _link_approval(self, step: dict, dispatched_at: float) -> int | None:
        """Find the queue row raised by this dispatch and bind it to the step.
        Normally confirm.step_scope already linked it; otherwise claim the
        newest unlinked row created during the dispatch, preferring one whose
        tool/key mentions this step's tool."""
        q = self._queue()
        if q is None:
            return None
        try:
            existing = q.for_step(step["id"])
            if existing is not None and existing["created_at"] >= dispatched_at - 1:
                return existing["id"]
            cands = q.unlinked_since(dispatched_at - 1)
            if not cands:
                return None
            tool = str(step["tool"]).lower()
            named = [c for c in cands
                     if tool in str(c["tool"]).lower()
                     or tool in str(c["category"]).lower()]
            pick = (named or cands)[-1]
            q.link_step(pick["id"], step["id"])
            return pick["id"]
        except Exception as e:
            print(f"[Worker] approval link failed: {e}")
            return None

    def on_confirm_outcome(self, outcome: dict) -> None:
        """core.confirm listener (any thread). Resolves the step bound to the
        approval, or remembers the outcome until the step is linked."""
        aid = outcome.get("approval_id")
        if aid is None:
            return
        sid = None
        q = self._queue()
        if q is not None:
            try:
                row = q.get(aid)
                sid = row["step_id"] if row else None
            except Exception:
                sid = None
        if sid is None:
            if len(self._outcomes) > 256:
                self._outcomes.clear()
            self._outcomes[aid] = outcome
            return
        loop = self._loop
        if loop is not None and loop.is_running():
            try:
                loop.call_soon_threadsafe(self._apply_outcome, sid, outcome)
                return
            except RuntimeError:
                pass
        self._apply_outcome(sid, outcome)

    def _apply_outcome(self, step_id: int, outcome: dict) -> None:
        status = outcome.get("status")
        if status == "done":
            self.resolve_awaiting(step_id, True, outcome.get("result"))
        elif status == "error":
            self.resolve_awaiting(step_id, False, None,
                                  reason=outcome.get("reason") or
                                  "approved action failed", approved_ran=True)
        else:
            reason = outcome.get("reason") or (
                "user denied" if status == "denied" else "approval expired")
            self.resolve_awaiting(step_id, False, None, reason=reason)

    def _publish(self, text: str, *, kind: str, key: str) -> None:
        """P1.9: durable when the app queue exists (HUD + dashboard, once),
        otherwise the session notify callback as before."""
        try:
            from core import notify as _nt
            if _nt.publish(text, kind=kind, dedup_key=key, fallback=None):
                return
        except Exception:
            pass
        self._notify(text)

    def _fail_refused(self, step: dict, value) -> None:
        """Terminal failure for a refused step: no verify, no repair, no
        replan; its dependents are cancelled (they assumed it happened)."""
        sid, task_id = step["id"], step["task_id"]
        cur = _tasks.get_step(sid)
        if cur is not None and cur["status"] == "cancelled":
            return
        err = _refusal.as_error(value)
        _tasks.set_step_status(sid, "failed", error=err)
        _journal.write("step_refused", task_id=task_id, step_id=sid,
                       tool=step.get("tool"), reason=_refusal.reason_of(value)[:300])
        self._cancel_dependents(task_id, sid)
        self._notify(f"SYS: ✗ {step.get('verb')} — refused: {_refusal.reason_of(value)[:120]}")

    def resolve_awaiting(self, step_id: int, approved: bool,
                         result: str | None = None, *,
                         reason: str | None = None,
                         approved_ran: bool = False) -> bool:
        """Finish a step parked as 'awaiting_user'. Returns False (no-op) if
        the step is not awaiting, so duplicate deliveries are harmless.

        approved + result -> step done with the real result.
        otherwise         -> step failed ("user denied" / "approval expired")
                             and its transitive dependents are cancelled. It
                             NEVER triggers a replan: that could re-attempt the
                             very action the user just refused."""
        step = _tasks.get_step(step_id)
        if not step or step["status"] != "awaiting_user":
            return False
        task_id = step["task_id"]
        self._await_deadline.pop(step_id, None)
        verb = step["verb"]
        if approved and not approved_ran and result is not None \
                and _refusal.is_refusal(result):
            # Approved, but the action still refused when it ran (e.g. its
            # grant no longer matched): that is not a result.
            approved, reason = False, _refusal.reason_of(result)
        if approved and not approved_ran and result is not None:
            _tasks.set_step_status(step_id, "done", result=str(result)[:4000])
            _journal.write("step_done", step_id=step_id, verb=verb,
                           tool=step["tool"], result=str(result)[:600],
                           repairs=0, via="approval")
            self._notify(f"SYS: ✓ {verb}")
        else:
            why = reason or ("user denied" if not approved
                             else "approved action returned no result")
            if not approved and not approved_ran:
                # No human consent (denied / expired / withdrawn / refused on
                # run): a refusal, so the goal can never be reported COMPLETED.
                why = _refusal.as_error(why)
            _tasks.set_step_status(step_id, "failed", error=why)
            _journal.write("step_denied", task_id=task_id, step_id=step_id,
                           tool=step["tool"], reason=why)
            self._cancel_dependents(task_id, step_id)
            self._notify(f"SYS: ✗ {verb} — {why}")
        self._maybe_finalise_task(task_id)
        return True

    def _cancel_dependents(self, task_id: int, step_id: int) -> None:
        steps = _tasks.task_steps(task_id)
        blocked = {step_id}
        changed = True
        while changed:
            changed = False
            for s in steps:
                if s["id"] not in blocked and set(s.get("deps") or []) & blocked:
                    blocked.add(s["id"])
                    changed = True
        for s in steps:
            if s["id"] in blocked and s["id"] != step_id and \
                    s["status"] in ("planned", "ready"):
                _tasks.set_step_status(s["id"], "cancelled",
                                       error=f"blocked by step {step_id}")

    def _sweep_awaiting(self) -> None:
        """Expire awaiting steps whose approval ran out (rate limited)."""
        now_m = time.monotonic()
        if now_m - self._last_sweep < _SWEEP_SECONDS:
            return
        self._last_sweep = now_m
        q = self._queue()
        if q is not None:
            try:
                q.expire_due(time.time())
            except Exception as e:
                print(f"[Worker] approval expiry failed: {e}")
        try:
            tasks = _tasks.list_tasks(status="running")
        except Exception:
            return
        for t in tasks:
            for step in _tasks.task_steps(t["id"]):
                if step["status"] != "awaiting_user":
                    continue
                sid = step["id"]
                row = None
                if q is not None:
                    try:
                        row = q.for_step(sid)
                    except Exception:
                        row = None
                if row is not None:
                    st = row["status"]
                    if st == "pending":
                        continue
                    out = self._outcomes.pop(row["id"], None)
                    if out is not None:
                        self._apply_outcome(sid, out)
                    elif st in ("expired", "superseded"):
                        self.resolve_awaiting(sid, False, None, reason=(
                            "approval superseded" if st == "superseded"
                            else "approval expired"))
                    elif st == "denied":
                        self.resolve_awaiting(sid, False, None,
                                              reason="user denied")
                    elif now_m > self._await_deadline.get(sid, now_m + 1):
                        # approved/consumed but the result never arrived
                        # (e.g. process restarted mid-run): do not retry.
                        self.resolve_awaiting(sid, False, None,
                                              reason="approval expired")
                    continue
                dl = self._await_deadline.setdefault(
                    sid, now_m + _AWAIT_FALLBACK_SECONDS)
                if now_m > dl:
                    self.resolve_awaiting(sid, False, None,
                                          reason="approval expired")

    async def _repair(self, step: dict, last_args: dict, error: str,
                      last_result: str | None = None) -> dict | None:
        """Ask the SMART model for a single retry with adjusted args.
        Returns a replacement `args` dict, or None when repair is not
        appropriate. Never calls another tool itself — just rewrites args."""
        prompt = (
            "You are the repair brain of a voice-assistant agent. A tool call "
            "failed. Decide if a SINGLE retry with adjusted arguments might "
            "work. Respond with JSON: either {\"retry\": true, \"args\": {...}} "
            "with the full replacement args object, or {\"retry\": false, "
            "\"reason\": \"<short>\"}. Never invent a different tool.\n\n"
            f"Step: {step.get('verb')}\n"
            f"Tool: {step.get('tool')}\n"
            f"Previous args: {json.dumps(last_args)}\n"
            f"Error / verifier message: {error}\n"
            f"Last tool result (if any): {last_result or '(none)'}\n"
        )
        loop = asyncio.get_event_loop()
        try:
            resp = await loop.run_in_executor(
                None,
                lambda: _gem.as_json([prompt], tier=_gem.FAST,
                                     timeout_ms=15_000, default=None),
            )
        except Exception as e:
            print(f"[Worker] repair llm err: {e}")
            return None
        if not isinstance(resp, dict) or not resp.get("retry"):
            return None
        new_args = resp.get("args")
        if not isinstance(new_args, dict):
            return None
        _journal.write("step_repair", step_id=step["id"],
                       tool=step["tool"], old=last_args, new=new_args)
        self._notify(f"SYS: ↻ retrying {step.get('verb')} with repair")
        return new_args

    async def _attempt_replan(self, task_id: int, failed_step: dict,
                              reason: str) -> bool:
        """When arg-level repair is exhausted, ask the planner to amend the
        remaining plan. Returns True if a new plan was committed (the task
        stays alive and the worker will pick up the new steps); False if
        replanning is disabled, over its budget, or produced no steps.
        Never replans a task that contains a REFUSED step: the replanner
        does not know about the refusal and could route around it."""
        try:
            if any(st.get("status") == "failed" and _refusal.is_refusal_record(st.get("error") or "")
                   for st in _tasks.task_steps(task_id)):
                _journal.write("replan_skip", task_id=task_id, reason="task has a refused step")
                return False
        except Exception:
            return False
        if self._declarations is None:
            return False
        try:
            used = _tasks.get_replan_count(task_id)
        except Exception as e:
            print(f"[Worker] replan count read failed: {e}")
            return False
        if used >= _MAX_REPLANS:
            return False
        task = _tasks.get_task(task_id)
        if not task:
            return False
        done_steps = [
            s for s in _tasks.task_steps(task_id)
            if s.get("status") == "done"
        ]
        try:
            declarations = list(self._declarations() or [])
            from core import roles as _roles_rp     # review L2: replans stay inside the role
            _rrole = _roles_rp.role_for_task(task_id)
            if _rrole is not None:
                declarations = _roles_rp.filter_declarations(_rrole, declarations)
        except Exception as e:
            print(f"[Worker] declaration provider failed: {e}")
            return False
        loop = asyncio.get_event_loop()
        try:
            new_steps = await loop.run_in_executor(
                None,
                lambda: _planner.replan_from(
                    task_id=task_id,
                    goal=task["goal"],
                    done_steps=done_steps,
                    failed_step=failed_step,
                    failure_reason=reason,
                    declarations=declarations,
                    log=lambda m: print(m),
                ),
            )
        except _planner.PlanError as e:
            _journal.write("replan_fail", task_id=task_id,
                           step_id=failed_step["id"], error=str(e))
            return False
        except Exception as e:
            _journal.write("replan_fail", task_id=task_id,
                           step_id=failed_step["id"],
                           error=f"{type(e).__name__}: {e}")
            return False
        if not new_steps:
            return False
        try:
            row_ids = _planner.commit_replan(task_id, new_steps)
        except Exception as e:
            print(f"[Worker] replan commit failed: {e}")
            return False
        _tasks.bump_replan_count(task_id)
        _journal.write("replan_ok", task_id=task_id,
                       step_id=failed_step["id"], reason=reason[:300],
                       new_step_ids=row_ids)
        self._notify(
            f"SYS: ↻ Replanned task #{task_id} after '{failed_step.get('verb','?')}' "
            f"— {len(new_steps)} new step(s)."
        )
        return True

    def _maybe_finalise_task(self, task_id: int) -> None:
        steps = _tasks.task_steps(task_id)
        if not steps:
            return
        statuses = {s["status"] for s in steps}
        if statuses & {"planned", "ready", "running", "awaiting_user"}:
            return
        t0 = _tasks.get_task(task_id)
        if t0 and t0["status"] == "cancelled":
            return      # owner cancelled: already announced by the cancel hook
        # Everything is terminal. Decide the task's final state.
        if "failed" in statuses:
            _tasks.set_task_status(task_id, "failed")
            t = _tasks.get_task(task_id)
            if t:
                self._publish(f"SYS: Task #{task_id} failed — {t['goal'][:60]}",
                              kind="task", key=f"task-failed:{task_id}")
                self._enqueue_terminal(task_id, "failed", t["goal"])
        elif "cancelled" in statuses:
            # Some steps ran, the rest were cancelled: the task did NOT finish.
            # (It used to be reported "done" whenever any step had succeeded.)
            # cancel_task()'s hook (registered while run() is active) announces
            # it; only announce here when no hook was listening.
            changed = _tasks.cancel_task(task_id)
            if changed and self._loop is None:
                t = _tasks.get_task(task_id)
                if t:
                    self._enqueue_terminal(task_id, "cancelled", t["goal"])
        else:
            _tasks.set_task_status(task_id, "done")
            t = _tasks.get_task(task_id)
            if t:
                self._notify(f"SYS: ✓ Task #{task_id} done — {t['goal'][:60]}")
                self._enqueue_terminal(task_id, "done", t["goal"])

    def _enqueue_terminal(self, task_id: int, status: str, goal: str) -> None:
        """Best-effort enqueue into the durable notification queue. Silent
        when no queue is wired — the voice/UI path has already fired."""
        self._fire_terminal(task_id, status)
        q = self._notify_queue
        if q is None:
            return
        try:
            q.enqueue(
                {
                    "kind": f"task_{status}",
                    "task_id": task_id,
                    "goal": goal[:160],
                    "title": "JARVIS",
                    "message": f"Task #{task_id} {status} — {goal[:60]}",
                },
                dedup_key=f"task:{task_id}:{status}",
            )
        except Exception as e:
            print(f"[Worker] notify enqueue failed: {e}")


async def run_in_thread(fn: Callable[..., Any], *args: Any) -> Any:
    """Run a blocking tool in the default executor WITH the caller's context.

    `loop.run_in_executor` does not copy contextvars, so a tool dispatched from
    a worker step would not see which step it belongs to: approvals could not
    be linked to the step and "this is an unattended step" (trust mode is
    ignored there) would be invisible. Tool dispatchers must use this."""
    ctx = contextvars.copy_context()
    return await asyncio.get_running_loop().run_in_executor(None, ctx.run, fn, *args)


def _verify(spec: dict | None, result: Any, tool: str, args: dict,
            pre_url: str | None = None) -> tuple[bool, str]:
    """Check a step's declared verifier against its result. Returns (ok, why).

    `pre_url` is the browser's active URL captured BEFORE this step ran, for
    the `url_changed` verifier. Modes:
      result_contains   — tool returned string contains text
      result_not_empty  — tool returned a non-blank string
      url_contains      — current browser URL contains text
      url_changed       — browser URL differs from pre_url
      page_contains     — current page body text contains text
      file_exists       — a filesystem path exists (and non_empty when set)
    """
    if not spec:
        return True, ""
    kind = str(spec.get("kind", "")).lower()
    text = str(result or "")
    if kind == "result_contains":
        needle = str(spec.get("text", ""))
        return (needle in text, f"missing substring {needle!r}")
    if kind == "result_not_empty":
        return (bool(text.strip()), "empty result")
    if kind == "exit_zero":
        # For shell / python_exec: the handler reports "exit=N" at the head.
        import re as _re
        m = _re.search(r"exit=(-?\d+)", text)
        if not m:
            return (False, "no exit code reported")
        return (m.group(1) == "0", f"exit={m.group(1)}")
    if kind == "stdout_contains":
        # Narrow version of result_contains that only looks at the stdout
        # region of shell / python_exec output.
        needle = str(spec.get("text", ""))
        parts = text.split("--- stdout ---", 1)
        if len(parts) < 2:
            return (needle in text, f"missing substring {needle!r}")
        stdout = parts[1].split("--- stderr ---", 1)[0]
        return (needle in stdout, f"stdout did not contain {needle!r}")
    if kind == "url_contains":
        needle = str(spec.get("text", ""))
        now = _browser_url() or ""
        return (needle.lower() in now.lower(),
                f"url is {now[:120]!r}; wanted substring {needle!r}")
    if kind == "url_changed":
        now = _browser_url() or ""
        if pre_url is None:
            return (bool(now), "no URL observable")
        return (now and now != pre_url,
                f"url still {now[:120]!r}")
    if kind == "page_contains":
        needle = str(spec.get("text", ""))
        page = _browser_text()
        return (needle.lower() in page.lower(),
                f"page {len(page)} chars did not contain {needle!r}")
    if kind == "file_exists":
        from pathlib import Path as _P
        p = _P(str(spec.get("path", "")))
        non_empty = bool(spec.get("non_empty", False))
        ok = p.exists() and (not non_empty or p.stat().st_size > 0)
        return (ok, f"missing path {p}")
    # Unknown verifier kind (P1.10): the planner declared a check we cannot
    # run, so the step is NOT verified. It used to pass silently, which let
    # a typo in a verify spec mark any result as success.
    return False, f"unknown verifier kind {kind!r} - result could not be checked"


def _browser_url() -> str | None:
    """Current active URL via the macOS AppleScript bridge, None if unavailable."""
    try:
        from actions import _mac_chrome as _mc
        if not _mc.available() or not _mc.is_running("chrome"):
            return None
        return _mc.active_url("chrome")
    except Exception:
        return None


def _browser_text() -> str:
    try:
        from actions import _mac_chrome as _mc
        if not _mc.available() or not _mc.is_running("chrome"):
            return ""
        return _mc.get_text("chrome", limit=20000)
    except Exception:
        return ""
