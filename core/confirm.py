"""
core/confirm.py — a confirmation the model cannot forge.

THE PROBLEM WITH THE OLD GATE
    computer_settings guarded shutdown and restart like this:

        confirmed = str(params.get("confirmed", "")).lower()
        if confirmed not in ("yes", "true", "1", "confirm"):
            return "Please confirm by calling again with confirmed=yes."

    `confirmed` is a tool parameter, which means the *model* writes it. Nothing
    stops it from sending confirmed=yes on the first call, and nothing checks
    that a human was ever involved. It is a convention, not a gate — and its
    coverage was two actions, so deleting files and switching off the WiFi the
    assistant is talking over went through with no gate at all.

THE DESIGN HERE
    The confirmation token is issued by the *interface*, never by the model:

      1. An action calls `request(...)` with a callable that does the real work.
      2. This module hands the UI a banner with CONFIRM / CANCEL and returns
         IMMEDIATELY with a sentence for the model to say out loud.
      3. If — and only if — the user presses CONFIRM, the UI calls `resolve()`,
         which tells the active conversation what the user chose and runs the
         stored callable off the Qt thread.

    Nothing blocks. The model keeps talking while the banner is up, so this
    costs no latency at all; in fact it is cheaper than the old gate, which
    burned two tool round trips (reject, then re-call) on every shutdown.

WHAT BELONGS HERE AND WHAT DOES NOT
    Only genuinely irreversible things. Anything that can be reversed should be
    done at once and pushed onto core/undo.py instead — undo is faster than a
    question, and an assistant that asks before every action is one nobody uses.
"""

from __future__ import annotations

import contextlib
import contextvars
import secrets as _secrets
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from core import approval_queue as _aq
from core.refusal import refused as _refused

# A pending confirmation is abandoned after this long. Chosen to outlast a
# normal "hang on, let me look at the screen" pause without leaving a live
# shutdown button sitting on the HUD for the rest of the day.
TIMEOUT_SECONDS = 90.0

# Sentinel the model-facing return value of request() starts with. The task
# worker keys off it to park a step as 'awaiting_user' instead of 'done'.
PENDING_SENTINEL = "[CONFIRMATION_PENDING]"


@dataclass
class _Pending:
    key:     str
    title:   str
    detail:  str
    run:     Callable[[], str]
    at:      float
    approval_id: Optional[int] = None
    args_hash:   str = ""
    queue:       object = None   # the queue that owns approval_id
    step_id:     Optional[int] = None   # worker step that raised it (re-applied when run() executes)
    token:       str = ""               # binds a HUD answer to THIS request (Phase 0 / C4)


_pending: Optional[_Pending] = None
_lock = threading.Lock()

# Approval-queue ids raised by THIS process. After a restart, rows that are
# not in here belong to a previous process: their run() closure is gone, so
# they can never be honoured (Phase 1 / P1.3 re-asks instead).
_issued_ids: set = set()

# Set once at startup by main.py. Signature: (title, detail) -> None for show,
# and () -> None for hide. Both are marshalled onto the Qt thread by the UI.
_show_cb: Optional[Callable[[str, str], None]] = None
_hide_cb: Optional[Callable[[], None]] = None
_log_cb:  Optional[Callable[[str], None]] = None
_resolved_cb: Optional[Callable[[str, bool], None]] = None
_show_takes_token = False

# Who may approve. Only the on-screen HUD can say yes; the durable queue's
# other approver names ("dashboard", "user") are not accepted here.
HUMAN_APPROVERS = frozenset({"hud"})

# Durable approval record (core/approval_queue.py). Optional and failure-safe:
# when unavailable everything below behaves exactly as it did before the queue
# existed — including failing closed.
_UNSET = object()
_queue_override = _UNSET
_outcome_listeners: list[Callable[[dict], None]] = []

# The worker step currently being dispatched (set via step_scope()). Lets a
# request raised deep inside a tool be linked to the step that caused it.
_step_ctx: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar(
    "confirm_step_id", default=None)


def bind(show, hide, log=None, resolved=None) -> None:
    """Wire this module to the HUD. Called once from main.py at startup."""
    global _show_cb, _hide_cb, _log_cb, _resolved_cb, _show_takes_token
    _show_cb, _hide_cb, _log_cb, _resolved_cb = show, hide, log, resolved
    _show_takes_token = False
    try:
        from core import killswitch as _ks
        _ks.on_trigger(_cancel_on_killswitch)
    except Exception:
        pass
    if show is not None:
        try:
            import inspect
            params = inspect.signature(show).parameters
            _show_takes_token = "token" in params or any(
                p.kind is p.VAR_KEYWORD for p in params.values())
        except (TypeError, ValueError):
            _show_takes_token = False


def use_queue(queue) -> None:
    """Use `queue` instead of the process default; None disables the queue."""
    global _queue_override
    _queue_override = queue


def _q():
    if _queue_override is not _UNSET:
        return _queue_override
    try:
        return _aq.get_default()
    except Exception:
        return None


def add_outcome_listener(cb: Callable[[dict], None]) -> None:
    """Subscribe to the final outcome of every confirmation.

    `cb(outcome)` gets {"approval_id", "key", "title", "status", "approved",
    "result", "reason"}; status is one of done | error | denied | expired |
    superseded. Called from whichever thread finished the request — the
    subscriber must be thread-safe. core/worker.TaskWorker registers itself."""
    if cb not in _outcome_listeners:
        _outcome_listeners.append(cb)


def remove_outcome_listener(cb: Callable[[dict], None]) -> None:
    try:
        _outcome_listeners.remove(cb)
    except ValueError:
        pass


@contextlib.contextmanager
def step_scope(step_id: Optional[int]):
    """Mark requests raised inside this block as belonging to a worker step."""
    tok = _step_ctx.set(step_id)
    try:
        yield
    finally:
        _step_ctx.reset(tok)


def _step_cancelled(step_id: int) -> bool:
    try:
        from core import tasks as _t
        s = _t.get_step(step_id)
        if s is None:
            return False
        if s["status"] == "cancelled":
            return True
        t = _t.get_task(s["task_id"])
        return bool(t and t["status"] == "cancelled")
    except Exception:
        return False


def in_autonomous_step() -> bool:
    """True while code runs on behalf of a worker step (a delegated goal or a
    planned task) rather than directly in the owner's live conversation.

    Convenience switches such as trust mode must never apply here: nobody is
    watching an autonomous step, so the only consent that counts is the one
    the HUD collects for that exact action."""
    return _step_ctx.get() is not None


def _emit(p: _Pending, status: str, *, approved: bool,
          result: Optional[str] = None, reason: str = "") -> None:
    outcome = {"approval_id": p.approval_id, "key": p.key, "title": p.title,
               "status": status, "approved": approved, "result": result,
               "reason": reason, "step_id": p.step_id}
    for cb in list(_outcome_listeners):
        try:
            cb(outcome)
        except Exception as e:
            _log(f"ERR: confirmation listener failed — {e}")


def _log(msg: str) -> None:
    if _log_cb:
        try:
            _log_cb(msg)
        except Exception:
            pass


def request(key: str, title: str, detail: str, run: Callable[[], str],
            *, category: Optional[str] = None, tool: Optional[str] = None,
            args: Optional[dict] = None) -> str:
    """Park an irreversible action behind the on-screen gate.

    Returns the sentence the tool should hand back to the model — phrased as an
    instruction so the assistant asks the user out loud in their own language,
    rather than reading an English string verbatim.

    `category`, `tool` and `args` are optional metadata for the durable queue;
    when `args` is omitted the approval is bound to (key, title, detail)."""
    global _pending

    if _show_cb is None:
        # No interface bound (headless, or a very early call). Refuse rather
        # than silently performing something irreversible.
        return _refused(f"I cannot confirm '{title}' right now because the interface is "
                f"not available, so I have not done it.")

    step_id = _step_ctx.get()
    if step_id is not None and _step_cancelled(step_id):
        # A tool thread that outlived its cancellation must not raise a fresh
        # approval for a task the owner already stopped.
        return _refused(f"Not done: the task this belongs to was cancelled, so '{title}' "
                f"was not requested.")

    p = _Pending(key=key, title=title, detail=detail, run=run,
                 at=time.monotonic(), step_id=step_id,
                 token=_secrets.token_urlsafe(16))
    q = _q()
    if q is not None:
        try:
            p.args_hash = _aq.hash_args(
                args if args is not None
                else {"key": key, "title": title, "detail": detail})
            p.queue = q
            p.approval_id = q.request(
                category or "confirm", tool or key, summary=f"{title} — {detail}",
                ttl=TIMEOUT_SECONDS, step_id=_step_ctx.get(),
                args_hash=p.args_hash)
            _issued_ids.add((_qkey(q), p.approval_id))
        except Exception as e:
            p.approval_id = None
            _log(f"ERR: approval queue unavailable — {e}")

    with _lock:
        old, _pending = _pending, p

    if old is not None:
        # Never silent: the replaced request is recorded and announced.
        if old.queue is not None and old.approval_id is not None:
            try:
                old.queue.supersede(old.approval_id)
            except Exception:
                pass
        _log(f"SYS: Confirmation superseded — {old.title}")
        _emit(old, "superseded", approved=False,
              reason="approval superseded by a newer request")

    try:
        if _show_takes_token:
            _show_cb(title, detail, token=p.token)   # banner carries its request's token
        else:
            _show_cb(title, detail)
    except Exception as e:
        with _lock:
            if _pending is p:
                _pending = None
        if q is not None and p.approval_id is not None:
            try:
                q.expire(p.approval_id)
            except Exception:
                pass
        return _refused(f"Could not ask for confirmation: {e}. Nothing was done.")

    _log(f"SYS: Awaiting confirmation — {title}")
    return (
        f"{PENDING_SENTINEL} I have put a confirmation on screen for: {title}. "
        f"Say ONE short sentence in the user's own language telling them you need "
        f"them to confirm it on the HUD before you do it. Do not claim it is done."
    )


def _cancel_on_killswitch(_reason: str = "") -> None:
    """Emergency stop armed: drop any open banner (fail closed) so a dead
    CONFIRM button is never left on screen."""
    tok = pending_token()
    if tok:
        resolve(False, "hud", token=tok)


def _killswitch_on() -> bool:
    try:
        from core import killswitch
        return bool(killswitch.is_active())
    except Exception:
        return False


def _reject_accept(p: "_Pending", reason: str, provenance: str) -> None:
    """An accept that cannot be attributed to the owner. The request stays
    pending (the human can still answer it) and the attempt is audited."""
    _log(f"SYS: Approval click rejected — {reason}. Confirm it yourself on the HUD.")
    try:
        from core import policy as _policy
        _policy.audit("approval_rejected", reason=reason, provenance=provenance,
                      title=p.title, approval_id=p.approval_id)
    except Exception:
        pass


def resolve(accepted: bool, approver: str = "hud", *, token: Optional[str] = None,
            provenance: str = "unknown") -> bool:
    """Called by the UI when the user presses CONFIRM or CANCEL.

    Runs the stored callable on a worker thread — this is invoked from the Qt
    thread, and shutting the machine down from inside a button handler would
    freeze the interface on its way out.

    Phase 0 / C4 — a click is not proof of a human:
      * `token` must be the token of the request the banner was raised for;
        a stale or mismatched answer (accept OR cancel) is ignored.
      * An ACCEPT additionally needs approver "hud", a token, a click whose
        native provenance is not this process ("synthetic"), and no JARVIS
        automation input in the quiet window (core.input_guard).
      A rejected accept leaves the request pending. Returns True when the
      answer was applied."""
    global _pending

    stale = False
    rejected = None
    kill_cancel = False
    with _lock:
        p = _pending
        if p is not None and token is not None and token != p.token:
            p, stale = None, True             # answer for a banner that is gone
        if p is not None and accepted:
            why = None
            if approver not in HUMAN_APPROVERS:
                why = f"approver '{approver}' cannot approve"
            elif token is None:
                why = "answer is not bound to the on-screen request"
            elif provenance == "synthetic":
                why = "the click was generated by JARVIS itself"
            elif _killswitch_on():
                # Nothing may run while the emergency stop is on, so leaving the
                # banner up only strands the owner (CONFIRM does nothing and the
                # reason is hidden behind the modal). Fail closed: turn the
                # accept into a cancel, close the banner, say why.
                kill_cancel = True
            else:
                try:
                    from core import input_guard as _ig
                    ok, reason = _ig.human_input_plausible()
                    if not ok:
                        why = reason
                except Exception:
                    pass
            if why is not None:
                rejected, p = (p, why), None
        if p is not None:
            _pending = None                   # claimed: exactly one answer wins
        if kill_cancel:
            accepted = False

    if rejected is not None:
        _reject_accept(rejected[0], rejected[1], provenance)
        return False
    if stale:
        _log("SYS: Ignored an answer for a confirmation that is no longer on screen.")
        return False

    if _hide_cb:
        try:
            _hide_cb()
        except Exception:
            pass

    if p is None:
        return False

    q = p.queue if p.approval_id is not None else None

    if time.monotonic() - p.at > TIMEOUT_SECONDS:
        _log(f"SYS: Confirmation expired — {p.title}")
        if q is not None:
            try:
                q.expire(p.approval_id)
            except Exception:
                pass
        _emit(p, "expired", approved=False, reason="approval expired")
        return False

    if q is not None:
        # Record the human decision. A row that is no longer pending (expired
        # by the worker sweep, superseded, already decided) must not run.
        try:
            recorded = q.decide(p.approval_id, bool(accepted), approver)
        except Exception as e:
            # Phase 0 / C3: fail CLOSED. The durable record is what binds the
            # approval to its arguments and makes it single-use; without it
            # an accept cannot be proven, so nothing runs.
            _log(f"ERR: approval queue decide failed — {e}. Nothing was done.")
            recorded = False
        if not recorded:
            _log(f"SYS: Confirmation no longer valid — {p.title}")
            _emit(p, "expired", approved=False, reason="approval expired")
            return False

    if _resolved_cb:
        try:
            _resolved_cb(p.title, accepted)
        except Exception as e:
            _log(f"ERR: Could not notify JARVIS about confirmation — {e}")

    if kill_cancel:
        _log(f"SYS: Emergency stop is ON, so '{p.title}' was cancelled and nothing was done. "
             f"Press ▶ RESUME (bottom right), then ask JARVIS again.")
    if not accepted:
        _log(f"SYS: Cancelled — {p.title}")
        _emit(p, "denied", approved=False, reason="user denied")
        return True

    if q is not None:
        # Single use, bound to the arguments recorded at request time.
        try:
            spent = q.consume(p.approval_id, p.args_hash)
        except Exception as e:
            _log(f"ERR: approval queue consume failed — {e}. Nothing was done.")
            spent = False
        if not spent:
            _log(f"SYS: Approval already used or expired — {p.title}")
            _emit(p, "expired", approved=False, reason="approval expired")
            return False

    def _worker():
        try:
            # Re-apply the originating step: whatever run() raises next (e.g. a
            # second approval) stays linked to that step - revocable on cancel
            # and still treated as unattended.
            with step_scope(p.step_id):
                result = p.run() or "Done."
            _log(f"SYS: Confirmed — {p.title}. {result}")
            # Keep the type: a RefusalStr from an approved re-run must reach
            # the worker as a refusal, not as plain success text.
            _emit(p, "done", approved=True,
                  result=result if isinstance(result, str) else str(result))
        except Exception as e:
            from core.refusal import is_refusal, reason_of
            if is_refusal(e):
                # Not an execution error: the action was refused when it ran
                # (e.g. its grant no longer matched). Report it as such.
                _log(f"SYS: Not done — {p.title}: {reason_of(e)}")
                _emit(p, "done", approved=True, result=_refused(reason_of(e)))
                return
            _log(f"ERR: {p.title} failed — {e}")
            _emit(p, "error", approved=True,
                  reason=f"{type(e).__name__}: {str(e)[:200]}")

    threading.Thread(target=_worker, daemon=True,
                     name=f"confirm-{p.key}").start()
    return True


def revoke_approvals(approval_ids, reason: str = "cancelled") -> list:
    """Withdraw approvals whose action must no longer run (its task was
    cancelled). Rows are expired in the durable queue, so a late HUD click is
    recorded as invalid and the stored action is never executed; if one of
    them is the banner currently on screen it is taken down. Returns the ids
    that were actually revoked."""
    global _pending
    ids = [i for i in (approval_ids or ()) if i is not None]
    if not ids:
        return []
    revoked: list = []
    q = _q()
    if q is not None:
        for aid in ids:
            try:
                if q.revoke(aid):
                    revoked.append(aid)
            except Exception as e:
                _log(f"ERR: approval revoke failed — {e}")
    with _lock:
        p = _pending
        hit = p is not None and p.approval_id in ids
        if hit:
            _pending = None
    if hit:
        if _hide_cb:
            try:
                _hide_cb()
            except Exception:
                pass
        _log(f"SYS: Confirmation withdrawn ({reason}) — {p.title}")
        _emit(p, "expired", approved=False, reason=f"approval withdrawn: {reason}")
    return revoked


def _on_task_cancelled(task_id: int, step_ids) -> None:
    """core.tasks cancel hook: withdraw every approval parked on the task."""
    q = _q()
    if q is None:
        return
    aids = []
    for sid in step_ids or ():
        try:
            rows = q.all_for_step(sid)
        except Exception:
            rows = []
        aids.extend(r["id"] for r in rows)
    revoke_approvals(aids, reason=f"task #{task_id} cancelled")


try:                                   # never let wiring break an import
    from core import tasks as _tasks_mod
    _tasks_mod.add_cancel_hook(_on_task_cancelled)
except Exception:                      # pragma: no cover
    pass


def is_bound() -> bool:
    """True once the HUD has wired this module. Callers can use it to skip
    the gate in headless or test contexts rather than refusing outright."""
    return _show_cb is not None


def pending_title() -> str:
    """'' when nothing is waiting. Lets an action avoid stacking two banners."""
    with _lock:
        if _pending is None:
            return ""
        if time.monotonic() - _pending.at > TIMEOUT_SECONDS:
            return ""
        return _pending.title


def _qkey(q) -> str:
    """Identify a queue by its database path (ids restart at 1 per file)."""
    path = getattr(q, "_path", None) or getattr(q, "path", None)
    return str(path) if path else f"obj:{id(q)}"


def mark_issued(q, approval_id) -> None:
    _issued_ids.add((_qkey(q), approval_id))


def issued_in_this_process(approval_id, q=None) -> bool:
    if q is None:
        q = _q()
    return (_qkey(q), approval_id) in _issued_ids


def pending_token() -> str:
    """Token of the request currently on the HUD ('' when none). The HUD gets
    it with the banner; tests use it to answer the way the HUD does."""
    with _lock:
        return _pending.token if _pending is not None else ""


def pending_approval_id() -> Optional[int]:
    """Queue id of the request currently on the HUD, if any."""
    with _lock:
        return _pending.approval_id if _pending is not None else None
