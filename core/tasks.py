"""
SQLite-backed task/step store for the agent loop.

A session can plan a goal into steps, dispatch them to tools, verify each
outcome, and resume across restarts. Deliberately small: two tables, one
connection, one lock. No ORM.

Schema:
    tasks(id, goal, status, created_at, updated_at, result, parent_id,
          replan_count, idempotency_key, priority, kind)
    steps(id, task_id, idx, verb, tool, args_json, deps_json, verify_json,
          status, result, error, started_at, finished_at, timeout_s,
          duration_s, attempts, worker)

Universal-engine additions (all additive, migrated in place):
    tasks.priority  0 (urgent) .. 9 (background), default 5. `ready_steps`
                    serves lower numbers first; equal priority keeps FIFO.
    tasks.kind      optional origin tag: 'micro' | 'plan' | 'scheduled'.
    steps.attempts  number of times the step entered 'running' (or the
                    explicit count recorded for a micro task). retries are
                    derived as max(attempts - 1, 0).
    steps.worker    optional name of the worker/agent that executed it.

Status values (task + step):
    planned        — waiting for the planner to finish or for deps
    ready          — step: deps are all done
    running        — being dispatched right now
    done           — success, result recorded
    failed         — tool raised or verifier said no
    awaiting_user  — paused on a confirmation gate
    cancelled      — user killed it
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

_DB_LOCK = threading.RLock()
_DB: sqlite3.Connection | None = None
_DB_PATH: Path | None = None

# ── Change subscribers (P1.5 event-driven worker wake) ──────────────────────
#
# The worker previously polled every 0.5s. That is a noticeable wake-up gap
# between "user said do X" and "step starts running". Any function that
# mutates task/step state fires `_notify_subscribers()` so a subscriber can
# flip an asyncio.Event in its own loop (via `loop.call_soon_threadsafe`)
# and pick the work up immediately. Subscribers are raw callables kept
# short — they must not do real work; just signal.
_SUBSCRIBERS: list = []


def subscribe(cb) -> None:
    """Register a zero-arg callable fired after every state mutation.
    Safe to call before `connect()`."""
    with _DB_LOCK:
        if cb not in _SUBSCRIBERS:
            _SUBSCRIBERS.append(cb)


def unsubscribe(cb) -> None:
    with _DB_LOCK:
        try:
            _SUBSCRIBERS.remove(cb)
        except ValueError:
            pass


def _notify_subscribers() -> None:
    for cb in list(_SUBSCRIBERS):
        try:
            cb()
        except Exception as e:
            print(f"[tasks] subscriber error: {e}")

# Cancel hooks: called as hook(task_id, step_ids) AFTER a cancellation is
# committed, where step_ids are the steps that were still active (planned /
# ready / running / awaiting_user). They revoke pending approvals, stop
# in-flight dispatches and tell the goal engine - see cancel_task().
_CANCEL_HOOKS: list = []


def add_cancel_hook(cb) -> None:
    with _DB_LOCK:
        if cb not in _CANCEL_HOOKS:
            _CANCEL_HOOKS.append(cb)


def remove_cancel_hook(cb) -> None:
    with _DB_LOCK:
        try:
            _CANCEL_HOOKS.remove(cb)
        except ValueError:
            pass


PRIORITY_MIN = 0          # urgent
PRIORITY_MAX = 9          # background
DEFAULT_PRIORITY = 5
TASK_KINDS = {"micro", "plan", "scheduled"}

TASK_STATUSES = {"planned", "running", "done", "failed",
                 "awaiting_user", "cancelled"}
STEP_STATUSES = {"planned", "ready", "running", "done", "failed",
                 "awaiting_user", "cancelled"}


def connect(db_path: Path | str) -> None:
    """Open or reuse the task database. Safe to call multiple times."""
    global _DB, _DB_PATH
    with _DB_LOCK:
        if _DB is not None and _DB_PATH == Path(db_path):
            return
        if _DB is not None:
            try:
                _DB.close()
            except Exception:
                pass
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        _DB = sqlite3.connect(
            str(db_path),
            check_same_thread=False,
            detect_types=sqlite3.PARSE_DECLTYPES,
        )
        _DB.row_factory = sqlite3.Row
        _DB.execute("PRAGMA journal_mode=WAL")
        _DB.execute("PRAGMA foreign_keys=ON")
        _DB_PATH = Path(db_path)
        _init_schema()


def _init_schema() -> None:
    assert _DB is not None
    _DB.executescript(
        """
        CREATE TABLE IF NOT EXISTS tasks (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            goal          TEXT    NOT NULL,
            status        TEXT    NOT NULL DEFAULT 'planned',
            created_at    REAL    NOT NULL,
            updated_at    REAL    NOT NULL,
            result        TEXT    DEFAULT NULL,
            parent_id     INTEGER DEFAULT NULL,
            replan_count  INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS steps (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id      INTEGER NOT NULL,
            idx          INTEGER NOT NULL,
            verb         TEXT    NOT NULL,
            tool         TEXT    NOT NULL,
            args_json    TEXT    NOT NULL DEFAULT '{}',
            deps_json    TEXT    NOT NULL DEFAULT '[]',
            verify_json  TEXT    DEFAULT NULL,
            status       TEXT    NOT NULL DEFAULT 'planned',
            result       TEXT    DEFAULT NULL,
            error        TEXT    DEFAULT NULL,
            started_at   REAL    DEFAULT NULL,
            finished_at  REAL    DEFAULT NULL,
            FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_steps_task     ON steps(task_id);
        CREATE INDEX IF NOT EXISTS idx_steps_status   ON steps(status);
        CREATE INDEX IF NOT EXISTS idx_tasks_status   ON tasks(status);
        """
    )
    # Idempotent migrations: SQLite has no ADD COLUMN IF NOT EXISTS, so
    # each ALTER is wrapped and the duplicate-column error swallowed.
    for ddl in (
        "ALTER TABLE tasks ADD COLUMN replan_count INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE tasks ADD COLUMN idempotency_key TEXT DEFAULT NULL",
        "ALTER TABLE steps ADD COLUMN timeout_s INTEGER DEFAULT NULL",
        "ALTER TABLE steps ADD COLUMN duration_s REAL DEFAULT NULL",
        "ALTER TABLE tasks ADD COLUMN priority INTEGER NOT NULL DEFAULT 5",
        "ALTER TABLE tasks ADD COLUMN kind TEXT DEFAULT NULL",
        "ALTER TABLE steps ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE steps ADD COLUMN worker TEXT DEFAULT NULL",
        # Phase 1 review H1/H2: prompt-injection taint per task, persisted
        # so it survives a restart and is inherited by tasks created from it.
        "ALTER TABLE tasks ADD COLUMN tainted_by TEXT DEFAULT NULL",
        # Phase 4 / P4-02: the role a delegated task runs under (set by
        # orchestration code, never by the model).
        "ALTER TABLE tasks ADD COLUMN role TEXT DEFAULT NULL",
        # Phase 4 review M1: the mode the task was created in (enforced for
        # its steps, so delegation cannot escape the owner's mode).
        "ALTER TABLE tasks ADD COLUMN mode TEXT DEFAULT NULL",
    ):
        try:
            _DB.execute(ddl)
        except sqlite3.OperationalError:
            pass
    # Unique index on non-null keys; SQLite treats each NULL as distinct,
    # so unkeyed tasks are never considered duplicates of each other.
    _DB.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_idempotency "
        "ON tasks(idempotency_key) WHERE idempotency_key IS NOT NULL"
    )
    _DB.execute(
        "CREATE INDEX IF NOT EXISTS idx_tasks_priority ON tasks(priority)"
    )
    _DB.commit()


def _now() -> float:
    return time.time()


# ── Tasks ────────────────────────────────────────────────────────────────────

def _check_priority(priority: int | None) -> int:
    if priority is None:
        return DEFAULT_PRIORITY
    if isinstance(priority, bool) or not isinstance(priority, int):
        raise ValueError(f"priority must be an int, got {priority!r}")
    if not PRIORITY_MIN <= priority <= PRIORITY_MAX:
        raise ValueError(
            f"priority must be {PRIORITY_MIN}..{PRIORITY_MAX}, got {priority}")
    return priority


def _check_kind(kind: str | None) -> str | None:
    if kind is not None and kind not in TASK_KINDS:
        raise ValueError(f"unknown task kind: {kind!r}")
    return kind


def create_task(goal: str, parent_id: int | None = None,
                idempotency_key: str | None = None,
                priority: int | None = None,
                kind: str | None = None) -> int:
    """Insert a task row. When `idempotency_key` is given and a task with the
    same key exists in any non-terminal or terminal state, return that task's
    id instead of creating a duplicate — this is how the agent layer avoids
    double-dispatching the same user request.

    `priority` is 0 (urgent) .. 9 (background); None means the default 5.
    `kind` is an optional origin tag ('micro' | 'plan' | 'scheduled').
    """
    prio = _check_priority(priority)
    kind = _check_kind(kind)
    with _DB_LOCK:
        if idempotency_key:
            row = _DB.execute(
                "SELECT id FROM tasks WHERE idempotency_key=?",
                (idempotency_key,),
            ).fetchone()
            if row:
                return int(row["id"])
        cur = _DB.execute(
            "INSERT INTO tasks(goal, status, created_at, updated_at, "
            "parent_id, idempotency_key, priority, kind) "
            "VALUES(?, 'planned', ?, ?, ?, ?, ?, ?)",
            (goal, _now(), _now(), parent_id, idempotency_key, prio, kind),
        )
        _DB.commit()
        new_id = int(cur.lastrowid)
    for hook in list(_CREATE_HOOKS):
        try:
            hook(new_id)
        except Exception:
            pass
    _notify_subscribers()
    return new_id


_CREATE_HOOKS: list = []


def add_create_hook(cb) -> None:
    """`cb(task_id)` after every new task row (core.taint uses it to pass the
    creating context's taint on to the new task)."""
    if cb not in _CREATE_HOOKS:
        _CREATE_HOOKS.append(cb)


def set_tainted(task_id: int, source: str) -> None:
    with _DB_LOCK:
        _DB.execute("UPDATE tasks SET tainted_by=COALESCE(tainted_by, ?) WHERE id=?",
                    (str(source)[:120], int(task_id)))
        _DB.commit()


def set_role(task_id: int, role_id: str) -> None:
    """Set once by the orchestrator; a task's role can never be changed."""
    with _DB_LOCK:
        _DB.execute("UPDATE tasks SET role=? WHERE id=? AND role IS NULL",
                    (str(role_id), int(task_id)))
        _DB.commit()


def set_mode(task_id: int, mode_id: str) -> None:
    with _DB_LOCK:
        _DB.execute("UPDATE tasks SET mode=? WHERE id=? AND mode IS NULL", (str(mode_id), int(task_id)))
        _DB.commit()


def mode_of(task_id: int) -> str | None:
    with _DB_LOCK:
        row = _DB.execute("SELECT mode FROM tasks WHERE id=?", (int(task_id),)).fetchone()
    return (row["mode"] if row else None) or None


def role_of(task_id: int) -> str | None:
    with _DB_LOCK:
        row = _DB.execute("SELECT role FROM tasks WHERE id=?", (int(task_id),)).fetchone()
    return (row["role"] if row else None) or None


def tainted_by(task_id: int) -> str | None:
    with _DB_LOCK:
        row = _DB.execute("SELECT tainted_by FROM tasks WHERE id=?", (int(task_id),)).fetchone()
    return (row["tainted_by"] if row else None) or None


def set_task_priority(task_id: int, priority: int) -> bool:
    """Re-prioritise a task (0 urgent .. 9 background). Returns True when the
    task exists. Affects only steps not yet dequeued."""
    prio = _check_priority(priority)
    with _DB_LOCK:
        cur = _DB.execute(
            "UPDATE tasks SET priority=?, updated_at=? WHERE id=?",
            (prio, _now(), task_id),
        )
        _DB.commit()
        found = (cur.rowcount or 0) > 0
    if found:
        _notify_subscribers()
    return found


def record_completed(goal: str, tool: str, args: dict | None, *,
                     status: str, result: str | None = None,
                     error: str | None = None, attempts: int = 1,
                     duration_s: float | None = None,
                     priority: int | None = None, kind: str | None = "micro",
                     verify: dict | None = None, worker: str | None = None,
                     verb: str | None = None) -> int:
    """Write an already-finished one-step task (task row + step row) in a
    single transaction and return the task id. Used by the micro-task path so
    tiny calls still show up in history, completion tracking and metrics
    without ever being queued for the worker (the step is never 'planned').

    `status` must be one of done / failed / awaiting_user / cancelled.
    """
    if status not in ("done", "failed", "awaiting_user", "cancelled"):
        raise ValueError(f"record_completed: bad status {status!r}")
    prio = _check_priority(priority)
    kind = _check_kind(kind)
    now = _now()
    dur = None if duration_s is None else max(0.0, float(duration_s))
    started = None if dur is None else now - dur
    finished = now if status in ("done", "failed", "cancelled") else None
    with _DB_LOCK:
        try:
            cur = _DB.execute(
                "INSERT INTO tasks(goal, status, created_at, updated_at, "
                "result, priority, kind) VALUES(?,?,?,?,?,?,?)",
                (goal, status, started if started is not None else now, now,
                 result, prio, kind),
            )
            tid = int(cur.lastrowid)
            _DB.execute(
                "INSERT INTO steps(task_id, idx, verb, tool, args_json, "
                "deps_json, verify_json, status, result, error, started_at, "
                "finished_at, duration_s, attempts, worker) "
                "VALUES(?,?,?,?,?,'[]',?,?,?,?,?,?,?,?,?)",
                (tid, 1, verb or tool, tool,
                 json.dumps(args or {}, default=str),
                 json.dumps(verify) if verify else None,
                 status, result, error, started, finished, dur,
                 max(0, int(attempts)), worker),
            )
            _DB.commit()
        except Exception:
            _DB.rollback()
            raise
    _notify_subscribers()
    return tid


def set_task_status(task_id: int, status: str, result: str | None = None) -> None:
    if status not in TASK_STATUSES:
        raise ValueError(f"unknown task status: {status}")
    if status == "cancelled":
        # One cancellation path: steps, approvals, in-flight work and goals
        # are all handled by cancel_task().
        if cancel_task(task_id) and result is not None:
            with _DB_LOCK:
                _DB.execute("UPDATE tasks SET result=? WHERE id=? AND status='cancelled'",
                            (result, task_id))
                _DB.commit()
        return
    with _DB_LOCK:
        # "cancelled" is terminal: a late done/failed write cannot undo it.
        _DB.execute(
            "UPDATE tasks SET status=?, updated_at=?, "
            "result=COALESCE(?, result) WHERE id=? AND status!='cancelled'",
            (status, _now(), result, task_id),
        )
        _DB.commit()
    _notify_subscribers()


def get_task(task_id: int) -> dict | None:
    with _DB_LOCK:
        row = _DB.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return dict(row) if row else None


def list_tasks(status: str | Iterable[str] | None = None,
               limit: int = 50) -> list[dict]:
    with _DB_LOCK:
        if status is None:
            rows = _DB.execute(
                "SELECT * FROM tasks ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        else:
            if isinstance(status, str):
                status = [status]
            placeholders = ",".join("?" * len(list(status)))
            rows = _DB.execute(
                f"SELECT * FROM tasks WHERE status IN ({placeholders}) "
                f"ORDER BY id DESC LIMIT ?",
                (*status, limit),
            ).fetchall()
        return [dict(r) for r in rows]


# ── Steps ────────────────────────────────────────────────────────────────────

def add_step(task_id: int, idx: int, verb: str, tool: str,
             args: dict | None = None, deps: list[int] | None = None,
             verify: dict | None = None,
             timeout_s: int | None = None) -> int:
    with _DB_LOCK:
        cur = _DB.execute(
            "INSERT INTO steps(task_id, idx, verb, tool, args_json, "
            "deps_json, verify_json, status, timeout_s) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, 'planned', ?)",
            (task_id, idx, verb, tool,
             json.dumps(args or {}),
             json.dumps(deps or []),
             json.dumps(verify) if verify else None,
             timeout_s),
        )
        _DB.commit()
        new_id = int(cur.lastrowid)
    _notify_subscribers()
    return new_id


def set_step_status(step_id: int, status: str,
                    result: str | None = None,
                    error: str | None = None) -> None:
    if status not in STEP_STATUSES:
        raise ValueError(f"unknown step status: {status}")
    now = _now()
    with _DB_LOCK:
        cols = ["status=?", "result=COALESCE(?, result)",
                "error=COALESCE(?, error)"]
        vals: list[Any] = [status, result, error]
        if status == "running":
            cols.append("started_at=?")
            vals.append(now)
            cols.append("attempts=attempts+1")
        if status in ("done", "failed", "cancelled"):
            cols.append("finished_at=?")
            vals.append(now)
            # Fill duration_s from started_at when available, so every
            # terminal row carries a wall-clock measurement.
            row = _DB.execute(
                "SELECT started_at FROM steps WHERE id=?", (step_id,)
            ).fetchone()
            if row and row["started_at"] is not None:
                cols.append("duration_s=?")
                vals.append(max(0.0, now - float(row["started_at"])))
        vals.append(step_id)
        # "cancelled" is terminal: a dispatch that outlives its cancellation
        # must not turn the step back into done/failed.
        guard = "" if status == "cancelled" else " AND status!='cancelled'"
        _DB.execute(f"UPDATE steps SET {', '.join(cols)} WHERE id=?{guard}", vals)
        _DB.commit()
    _notify_subscribers()


def set_step_worker(step_id: int, worker: str | None) -> None:
    """Tag a step with the worker/agent that ran it (for task_metrics)."""
    with _DB_LOCK:
        _DB.execute("UPDATE steps SET worker=? WHERE id=?", (worker, step_id))
        _DB.commit()


def get_step(step_id: int) -> dict | None:
    with _DB_LOCK:
        row = _DB.execute("SELECT * FROM steps WHERE id=?", (step_id,)).fetchone()
        return _hydrate_step(row)


def task_steps(task_id: int) -> list[dict]:
    with _DB_LOCK:
        rows = _DB.execute(
            "SELECT * FROM steps WHERE task_id=? ORDER BY idx", (task_id,)
        ).fetchall()
        return [_hydrate_step(r) for r in rows]


# A step is dependency-ready when every id in its deps_json is a 'done' step.
# Evaluated in SQL (json_each) so LIMIT applies to *ready* steps only; before
# this, blocked steps with low ids could fill the limit and starve ready work.
_DEPS_DONE_SQL = (
    "NOT EXISTS (SELECT 1 FROM json_each(s.deps_json) d WHERE NOT EXISTS ("
    "SELECT 1 FROM steps p WHERE p.id = d.value AND p.status = 'done'))"
)


def ready_steps(task_id: int | None = None, limit: int = 32) -> list[dict]:
    """Return steps whose status is planned and whose deps are all done.
    Skips steps belonging to tasks in a non-running state (cancelled, etc).

    Global queue order: task priority (0 urgent .. 9 background), then step
    id (= age; FIFO and stable among equal priorities). Per-task order is by
    step idx."""
    with _DB_LOCK:
        if task_id is None:
            rows = _DB.execute(
                "SELECT s.* FROM steps s JOIN tasks t ON s.task_id=t.id "
                "WHERE s.status='planned' AND t.status IN ('planned','running') "
                f"AND {_DEPS_DONE_SQL} "
                "ORDER BY t.priority, s.id LIMIT ?", (limit,)
            ).fetchall()
        else:
            rows = _DB.execute(
                "SELECT s.* FROM steps s "
                "WHERE s.task_id=? AND s.status='planned' "
                f"AND {_DEPS_DONE_SQL} "
                "ORDER BY s.idx LIMIT ?", (task_id, limit),
            ).fetchall()
        return [_hydrate_step(r) for r in rows]


def cancel_task(task_id: int) -> bool:
    """Cancel a task and everything still active in it. Returns True when this
    call changed anything.

    * Idempotent: a task that already finished (done / failed / cancelled) is
      left exactly as it is - cancelling can never rewrite history.
    * "cancelled" is sticky for steps (see set_step_status): a dispatch that is
      still running when the owner cancels cannot flip its step back to done.
    * Registered cancel hooks run after the commit (outside the DB lock) so the
      worker can stop in-flight work, approvals can be revoked and the goal
      engine can close the owning run immediately."""
    with _DB_LOCK:
        row = _DB.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row is None or row["status"] in ("done", "failed", "cancelled"):
            return False
        active = [r["id"] for r in _DB.execute(
            "SELECT id FROM steps WHERE task_id=? AND status IN "
            "('planned','ready','running','awaiting_user')", (task_id,)).fetchall()]
        _DB.execute(
            "UPDATE steps SET status='cancelled', finished_at=? "
            "WHERE task_id=? AND status IN ('planned','ready','running','awaiting_user')",
            (_now(), task_id),
        )
        _DB.execute(
            "UPDATE tasks SET status='cancelled', updated_at=? WHERE id=?",
            (_now(), task_id),
        )
        _DB.commit()
        hooks = list(_CANCEL_HOOKS)
    for hook in hooks:
        try:
            hook(task_id, list(active))
        except Exception as e:
            print(f"[tasks] cancel hook error: {e}")
    _notify_subscribers()
    return True


def cancel_pending_steps(task_id: int, except_ids: Iterable[int] | None = None) -> int:
    """Cancel only not-yet-started steps in a task; preserves done/failed/running.

    Used by the replanner: when a step fails and new steps replace the remaining
    work, the old planned/ready steps have to go so they don't run against a
    stale plan. Returns the number of steps cancelled."""
    excludes = list(except_ids or [])
    with _DB_LOCK:
        if excludes:
            ph = ",".join("?" * len(excludes))
            cur = _DB.execute(
                f"UPDATE steps SET status='cancelled', finished_at=? "
                f"WHERE task_id=? AND status IN ('planned','ready') "
                f"AND id NOT IN ({ph})",
                (_now(), task_id, *excludes),
            )
        else:
            cur = _DB.execute(
                "UPDATE steps SET status='cancelled', finished_at=? "
                "WHERE task_id=? AND status IN ('planned','ready')",
                (_now(), task_id),
            )
        _DB.commit()
        return int(cur.rowcount or 0)


def get_replan_count(task_id: int) -> int:
    with _DB_LOCK:
        row = _DB.execute(
            "SELECT replan_count FROM tasks WHERE id=?", (task_id,)
        ).fetchone()
        return int(row[0]) if row else 0


def bump_replan_count(task_id: int) -> int:
    with _DB_LOCK:
        _DB.execute(
            "UPDATE tasks SET replan_count=replan_count+1, updated_at=? WHERE id=?",
            (_now(), task_id),
        )
        _DB.commit()
    return get_replan_count(task_id)


def next_step_idx(task_id: int) -> int:
    """Highest step idx currently on the task plus one. Used when the
    replanner splices additional steps into an existing task so idx values
    stay monotonic."""
    with _DB_LOCK:
        row = _DB.execute(
            "SELECT COALESCE(MAX(idx), 0) FROM steps WHERE task_id=?",
            (task_id,),
        ).fetchone()
        return int(row[0] or 0) + 1


def _hydrate_step(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    d = dict(row)
    d["args"]   = json.loads(d.pop("args_json")   or "{}")
    d["deps"]   = json.loads(d.pop("deps_json")   or "[]")
    vj = d.pop("verify_json")
    d["verify"] = json.loads(vj) if vj else None
    return d


# ── Convenience ─────────────────────────────────────────────────────────────

def task_summary(task_id: int) -> str:
    """One-line human summary of a task and its step progress."""
    t = get_task(task_id)
    if not t:
        return f"Task {task_id}: not found."
    steps = task_steps(task_id)
    counts: dict[str, int] = {}
    for s in steps:
        counts[s["status"]] = counts.get(s["status"], 0) + 1
    parts = [f"#{t['id']} {t['status']}"]
    if steps:
        parts.append(" / ".join(f"{k}={v}" for k, v in counts.items()))
    parts.append(f"goal: {t['goal'][:80]}")
    return " · ".join(parts)


def pending_task_count() -> int:
    with _DB_LOCK:
        return int(_DB.execute(
            "SELECT COUNT(*) FROM tasks WHERE status IN ('planned','running','awaiting_user')"
        ).fetchone()[0])


# ── Metrics ─────────────────────────────────────────────────────────────────

_METRIC_GROUPS = {
    "tool":   "COALESCE(s.tool, '?')",
    "worker": "COALESCE(s.worker, '(unassigned)')",
    "kind":   "COALESCE(t.kind, '(none)')",
}


def task_metrics(group_by: str = "tool", since: float | None = None) -> list[dict]:
    """Read-only per-group execution metrics derived from the steps table.

    `group_by`: 'tool' | 'worker' | 'kind' (task kind). `since`: unix seconds;
    only steps whose COALESCE(finished_at, started_at, task.created_at) is at
    or after it are counted.

    Each row: {key, total, done, failed, cancelled, awaiting_user, active,
    success_rate, avg_duration_s, attempts, retries}
      * success_rate  = done / (done + failed); None when neither exists.
        (cancelled / awaiting_user / active steps are not outcomes.)
      * avg_duration_s = mean duration_s over done+failed steps that have one;
        None when none do.
      * attempts = sum(steps.attempts); retries = sum(max(attempts-1, 0)).
        Steps recorded before the `attempts` column existed count as 0
        attempts and 0 retries.
    Rows are sorted by total (desc) then key.
    """
    col = _METRIC_GROUPS.get(group_by)
    if col is None:
        raise ValueError(
            f"group_by must be one of {sorted(_METRIC_GROUPS)}, got {group_by!r}")
    where = ""
    params: list[Any] = []
    if since is not None:
        where = ("WHERE COALESCE(s.finished_at, s.started_at, t.created_at) "
                 ">= ?")
        params.append(float(since))
    sql = (
        f"SELECT {col} AS k, "
        "COUNT(*) AS total, "
        "SUM(s.status='done') AS done, "
        "SUM(s.status='failed') AS failed, "
        "SUM(s.status='cancelled') AS cancelled, "
        "SUM(s.status='awaiting_user') AS awaiting_user, "
        "SUM(s.status IN ('planned','ready','running')) AS active, "
        "AVG(CASE WHEN s.status IN ('done','failed') "
        "    THEN s.duration_s END) AS avg_dur, "
        "SUM(s.attempts) AS attempts, "
        "SUM(CASE WHEN s.attempts > 1 THEN s.attempts - 1 ELSE 0 END) AS retries "
        "FROM steps s JOIN tasks t ON s.task_id = t.id "
        f"{where} GROUP BY k ORDER BY total DESC, k"
    )
    with _DB_LOCK:
        rows = _DB.execute(sql, params).fetchall()
    out: list[dict] = []
    for r in rows:
        done, failed = int(r["done"] or 0), int(r["failed"] or 0)
        out.append({
            "key": r["k"],
            "total": int(r["total"]),
            "done": done,
            "failed": failed,
            "cancelled": int(r["cancelled"] or 0),
            "awaiting_user": int(r["awaiting_user"] or 0),
            "active": int(r["active"] or 0),
            "success_rate": (done / (done + failed)) if (done + failed) else None,
            "avg_duration_s": (float(r["avg_dur"])
                               if r["avg_dur"] is not None else None),
            "attempts": int(r["attempts"] or 0),
            "retries": int(r["retries"] or 0),
        })
    return out
