"""
core/scheduler.py — persistent cron / interval / one-shot scheduler (P2.2).

Stdlib only. Runs beside the agent worker as an asyncio task. On each tick
(15s heartbeat by default) it scans the `schedules` table for rows whose
`next_run_at` has passed, creates a `tasks` entry per goal via
`core.tasks.create_task`, updates `last_run_at` and recomputes
`next_run_at`.

Why we do not use APScheduler here:
- One fewer dependency for a feature with a well-defined scope (minute-grain
  cron + interval + one-shot). The tasks SQLite already proves the
  persistence pattern.
- The idempotency key from P1.2 is enough to prevent duplicate dispatch
  even if the scheduler ticks before the previous tick's write committed —
  we pass a stable `schedule:<id>:<iso-slot>` key per fire.

Cron grammar (minimal, enough for everyday schedules):
  5 fields separated by whitespace: minute hour day-of-month month day-of-week
  Each field: `*`, `N`, `A-B`, `A-B/S`, `*/S`, `A,B,C` (combinations allowed).
  Day-of-week: 0 (Sunday) .. 6 (Saturday). `MON-FRI` style aliases are NOT
  supported — numbers only.

The hand-rolled parser is deliberately small; it validates each field on
add and raises `ValueError` before persisting a malformed expression.
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from core import tasks as _tasks
from core.logging_setup import get_logger

_log = get_logger(__name__)

_TICK_SECS = 15.0

# Safety floors for unattended work on an 8 GB machine with metered APIs
# (Phase 1 / P1.2). Enforced on add; existing rows are not rewritten.
MIN_INTERVAL_S = 300.0          # nothing fires more often than every 5 minutes
MAX_SCHEDULES = 50              # enabled + disabled rows
MAX_FIRES_PER_HOUR = 12         # across ALL schedules (cost / quota guard, review M6)

_KINDS = {"cron", "interval", "date"}


# ── Cron parsing ─────────────────────────────────────────────────────────────

_FIELD_BOUNDS = (
    ("minute", 0, 59),
    ("hour", 0, 23),
    ("dom", 1, 31),
    ("month", 1, 12),
    ("dow", 0, 6),
)


def _parse_field(expr: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for piece in expr.split(","):
        step = 1
        if "/" in piece:
            piece, step_s = piece.split("/", 1)
            step = int(step_s)
            if step <= 0:
                raise ValueError(f"step must be positive: {expr}")
        if piece == "*":
            start, end = lo, hi
        elif "-" in piece:
            a, b = piece.split("-", 1)
            start, end = int(a), int(b)
        else:
            start = end = int(piece)
        if start < lo or end > hi or start > end:
            raise ValueError(f"{expr!r} out of {lo}..{hi}")
        out.update(range(start, end + 1, step))
    return out


def parse_cron(expr: str) -> tuple[set[int], set[int], set[int], set[int], set[int]]:
    fields = expr.strip().split()
    if len(fields) != 5:
        raise ValueError(f"cron needs 5 fields: {expr!r}")
    return tuple(_parse_field(f, lo, hi) for f, (_, lo, hi) in zip(fields, _FIELD_BOUNDS))  # type: ignore[return-value]


def next_cron_after(expr: str, after: _dt.datetime) -> _dt.datetime:
    """Return the next minute-aligned datetime at which `expr` fires strictly
    after `after`. Minute precision is enough; this isn't a sub-second
    orchestrator."""
    mins, hours, doms, months, dows = parse_cron(expr)
    # Start at the next whole minute strictly after `after`.
    cur = (after.replace(second=0, microsecond=0) + _dt.timedelta(minutes=1))
    # Cap the search — a well-formed cron fires within a year, so bail if
    # we somehow walk past that. Protects against impossible expressions
    # (Feb 30 etc).
    limit = after + _dt.timedelta(days=366)
    while cur <= limit:
        if (cur.minute in mins
                and cur.hour in hours
                and cur.day in doms
                and cur.month in months
                and _weekday_to_cron(cur) in dows):
            return cur
        cur += _dt.timedelta(minutes=1)
    raise ValueError(f"no match for cron {expr!r} within a year of {after}")


def _weekday_to_cron(dt: _dt.datetime) -> int:
    """Python weekday(): Monday=0..Sunday=6. Cron DOW: Sunday=0..Saturday=6."""
    return (dt.weekday() + 1) % 7


# ── Persistence ──────────────────────────────────────────────────────────────

class Scheduler:
    """Persistent scheduler. Owns one SQLite connection and one asyncio tick
    task. Thread-safe — the DB lock lets `add/remove/list` be called from any
    thread while the tick runs in the asyncio loop."""

    def __init__(self, db_path: Path | str,
                 create_task_fn: Callable[[str, Optional[str]], int] | None = None,
                 tick_secs: float = _TICK_SECS,
                 clock: Callable[[], float] | None = None,
                 fire_fn: Callable[[dict, str], object] | None = None,
                 enforce_limits: bool = False):
        """`create_task_fn` (legacy) inserts a bare task row per fire.
        `fire_fn(row, slot_key)` replaces it when given: the app passes a
        hook that DELEGATES the goal (plan -> worker -> verified outcome).
        Every fire is claimed once per slot in `schedule_fires`, so a crash
        or restart can never run the same slot twice. `enforce_limits`
        turns on MIN_INTERVAL_S / MAX_SCHEDULES (the app and the tool use it;
        legacy tests do not)."""
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._tick_secs = tick_secs
        self._clock = clock or time.time
        self._create_task = create_task_fn or _default_create_task
        self._fire_fn = fire_fn
        self._enforce = bool(enforce_limits)
        self._thread: Optional[threading.Thread] = None
        self._tstop = threading.Event()
        self._maintenance: list = []          # [fn, every_s, last_run] (P3.9)
        self._conn = sqlite3.connect(
            str(self._path), check_same_thread=False,
            detect_types=sqlite3.PARSE_DECLTYPES,
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._init_schema()
        self._stop = asyncio.Event()

    def _init_schema(self) -> None:
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS schedules (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                name          TEXT    NOT NULL DEFAULT '',
                kind          TEXT    NOT NULL,
                cron_expr     TEXT    DEFAULT NULL,
                interval_s    REAL    DEFAULT NULL,
                run_at        REAL    DEFAULT NULL,
                goal          TEXT    NOT NULL,
                meta_json     TEXT    NOT NULL DEFAULT '{}',
                enabled       INTEGER NOT NULL DEFAULT 1,
                last_run_at   REAL    DEFAULT NULL,
                next_run_at   REAL    NOT NULL,
                created_at    REAL    NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_schedule_due
                ON schedules(enabled, next_run_at);
            CREATE TABLE IF NOT EXISTS schedule_fires (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                schedule_id  INTEGER NOT NULL,
                slot_key     TEXT    NOT NULL UNIQUE,
                status       TEXT    NOT NULL,   -- claimed|dispatched|failed|skipped
                ref          TEXT    DEFAULT NULL,
                detail       TEXT    NOT NULL DEFAULT '',
                created_at   REAL    NOT NULL,
                updated_at   REAL    NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_fires_schedule
                ON schedule_fires(schedule_id, created_at);
        """)
        self._conn.commit()

    # ── Public API ───────────────────────────────────────────────────────

    def add_cron(self, name: str, cron_expr: str, goal: str,
                 meta: dict | None = None, now: float | None = None) -> int:
        now = now if now is not None else self._clock()
        next_run = next_cron_after(cron_expr,
                                   _dt.datetime.fromtimestamp(now)).timestamp()
        if self._enforce:
            gap = cron_min_gap_s(cron_expr, now)
            if gap < MIN_INTERVAL_S:
                raise ValueError(f"cron {cron_expr!r} fires every {gap/60:.0f} min; "
                                 f"the minimum is {MIN_INTERVAL_S/60:.0f} min")
        return self._insert("cron", name, goal, meta, now, next_run,
                            cron_expr=cron_expr)

    def add_interval(self, name: str, interval_s: float, goal: str,
                     meta: dict | None = None,
                     start_at: float | None = None,
                     now: float | None = None) -> int:
        if interval_s <= 0:
            raise ValueError("interval_s must be positive")
        if self._enforce and interval_s < MIN_INTERVAL_S:
            raise ValueError(f"interval must be at least {MIN_INTERVAL_S/60:.0f} minutes")
        now = now if now is not None else self._clock()
        next_run = start_at if start_at is not None else now + interval_s
        return self._insert("interval", name, goal, meta, now, next_run,
                            interval_s=interval_s)

    def add_once(self, name: str, run_at: float, goal: str,
                 meta: dict | None = None, now: float | None = None) -> int:
        now = now if now is not None else self._clock()
        return self._insert("date", name, goal, meta, now, run_at,
                            run_at=run_at)

    def remove(self, schedule_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM schedules WHERE id=?", (schedule_id,))
            self._conn.commit()

    def set_enabled(self, schedule_id: int, enabled: bool) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE schedules SET enabled=? WHERE id=?",
                (1 if enabled else 0, schedule_id),
            )
            self._conn.commit()

    def list(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM schedules ORDER BY next_run_at"
            ).fetchall()
            return [dict(r) for r in rows]

    def get(self, schedule_id: int) -> dict | None:
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM schedules WHERE id=?", (schedule_id,),
            ).fetchone()
            return dict(r) if r else None

    # ── Tick ─────────────────────────────────────────────────────────────

    def tick(self, now: float | None = None) -> int:
        """Fire every schedule whose next_run_at has passed. Returns the
        number of task creations. Called on an asyncio tick by `run()`;
        callable directly in tests with a synthetic clock."""
        now = now if now is not None else self._clock()
        fired = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM schedules WHERE enabled=1 AND next_run_at<=? "
                "ORDER BY next_run_at",
                (now,),
            ).fetchall()
        for row in rows:
            fired += 1 if self._fire(dict(row), now) else 0
        return fired

    def _fire(self, row: dict, now: float) -> bool:
        goal = row["goal"]
        # Stable key — same slot cannot be fired twice, even if a crash
        # mid-tick leaves `last_run_at` unchanged.
        slot_iso = _dt.datetime.fromtimestamp(row["next_run_at"]).isoformat(timespec="minutes")
        key = f"schedule:{row['id']}:{slot_iso}"
        if self._fire_fn is not None:
            if _killswitch_active():
                # Leave the row due: it fires (once) after the owner resets.
                return False
            if self._enforce and self._fires_last_hour(now) >= MAX_FIRES_PER_HOUR:
                # Budget exhausted: record the skipped slot and move on (no
                # catch-up storm later).
                if self._claim(row["id"], key, now):
                    self._mark(key, "skipped", detail="hourly fire budget reached")
                self._advance_row(row, now)
                return False
            if not self._claim(row["id"], key, now):
                # This slot was already claimed (crash/restart between claim
                # and advance): advance without firing it again.
                self._advance_row(row, now)
                return False
            try:
                ref = self._fire_fn(dict(row), key)
                self._mark(key, "dispatched", ref=ref)
            except Exception as e:
                self._mark(key, "failed", detail=f"{type(e).__name__}: {str(e)[:200]}")
                _log.error("schedule_fire_failed", extra={
                    "schedule_id": row["id"], "err": str(e),
                })
            self._advance_row(row, now)
            _log.info("schedule_fired", extra={
                "schedule_id": row["id"], "sched_name": row["name"], "goal": goal[:80],
            })
            return True
        try:
            self._create_task(goal, key)
        except Exception as e:
            _log.error("schedule_fire_failed", extra={
                "schedule_id": row["id"], "err": str(e),
            })
            return False
        # Walk the next_run_at forward.
        next_run = self._advance(row, now)
        with self._lock:
            if next_run is None:
                # One-shot — disable rather than delete, so `list()` can still
                # show history until the user explicitly removes it.
                self._conn.execute(
                    "UPDATE schedules SET enabled=0, last_run_at=? WHERE id=?",
                    (now, row["id"]),
                )
            else:
                self._conn.execute(
                    "UPDATE schedules SET last_run_at=?, next_run_at=? WHERE id=?",
                    (now, next_run, row["id"]),
                )
            self._conn.commit()
        _log.info("schedule_fired", extra={
            "schedule_id": row["id"], "sched_name": row["name"], "goal": goal[:80],
        })
        return True

    def _advance_row(self, row: dict, now: float) -> None:
        next_run = self._advance(row, now)
        with self._lock:
            if next_run is None:
                self._conn.execute(
                    "UPDATE schedules SET enabled=0, last_run_at=? WHERE id=?",
                    (now, row["id"]))
            else:
                self._conn.execute(
                    "UPDATE schedules SET last_run_at=?, next_run_at=? WHERE id=?",
                    (now, next_run, row["id"]))
            self._conn.commit()

    def _claim(self, schedule_id: int, key: str, now: float) -> bool:
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO schedule_fires(schedule_id, slot_key, status, "
                    "created_at, updated_at) VALUES(?, ?, 'claimed', ?, ?)",
                    (schedule_id, key, now, now))
                self._conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    def _mark(self, key: str, status: str, *, ref=None, detail: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE schedule_fires SET status=?, ref=?, detail=?, updated_at=? "
                "WHERE slot_key=?",
                (status, None if ref is None else str(ref), detail[:500], self._clock(), key))
            self._conn.commit()

    def _fires_last_hour(self, now: float) -> int:
        with self._lock:
            return int(self._conn.execute(
                "SELECT COUNT(*) FROM schedule_fires WHERE status!='skipped' AND created_at>?",
                (now - 3600,)).fetchone()[0])

    def history(self, schedule_id: int | None = None, limit: int = 20) -> list[dict]:
        with self._lock:
            if schedule_id is None:
                rows = self._conn.execute(
                    "SELECT * FROM schedule_fires ORDER BY id DESC LIMIT ?",
                    (int(limit),)).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM schedule_fires WHERE schedule_id=? "
                    "ORDER BY id DESC LIMIT ?", (int(schedule_id), int(limit))).fetchall()
            return [dict(r) for r in rows]

    # ── background thread (one per process; independent of Live sessions) ──

    def start_background(self) -> bool:
        """Tick on a daemon thread. Idempotent: never a second thread."""
        if self._thread is not None and self._thread.is_alive():
            return False
        self._tstop.clear()
        self._thread = threading.Thread(target=self._thread_loop, daemon=True,
                                        name="scheduler")
        self._thread.start()
        return True

    def add_maintenance(self, fn: Callable[[], object], every_s: float) -> None:
        """Run `fn()` on the scheduler thread at most every `every_s` seconds
        (Phase 3 / P3.9: periodic reflection without another thread). Never
        while the killswitch is active; an exception is logged, not raised."""
        self._maintenance.append([fn, max(60.0, float(every_s)), 0.0])

    def run_maintenance(self, now: float | None = None) -> int:
        now = self._clock() if now is None else now
        ran = 0
        if _killswitch_active():
            return 0
        for item in self._maintenance:
            if _killswitch_active():           # review L4: re-check between items
                break
            fn, every, last = item
            if now - last < every:
                continue
            item[2] = now
            try:
                fn()
                ran += 1
            except Exception as e:
                _log.error("scheduler_maintenance_err", extra={"err": str(e)[:200]})
        return ran

    def _thread_loop(self) -> None:
        while not self._tstop.is_set():
            try:
                self.tick()
            except Exception as e:
                _log.error("scheduler_tick_err", extra={"err": str(e)})
            try:
                self.run_maintenance()
            except Exception as e:
                _log.error("scheduler_maintenance_err", extra={"err": str(e)})
            self._tstop.wait(self._tick_secs)

    def stop_background(self, timeout: float = 5.0) -> bool:
        self._tstop.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout)
            return not t.is_alive()
        return True

    def _advance(self, row: dict, now: float) -> float | None:
        kind = row["kind"]
        if kind == "date":
            return None
        if kind == "interval":
            step = float(row["interval_s"])
            nxt = float(row["next_run_at"]) + step
            # Catch up if the scheduler slept through several windows.
            while nxt <= now:
                nxt += step
            return nxt
        if kind == "cron":
            nxt = next_cron_after(row["cron_expr"],
                                  _dt.datetime.fromtimestamp(now)).timestamp()
            return nxt
        raise ValueError(f"unknown schedule kind: {kind}")

    async def run(self) -> None:
        """Background tick loop. Stop via `stop()`."""
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as e:
                _log.error("scheduler_tick_err", extra={"err": str(e)})
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self._tick_secs)
            except asyncio.TimeoutError:
                pass

    def stop(self) -> None:
        self._stop.set()

    # ── Internal ─────────────────────────────────────────────────────────

    def _insert(self, kind: str, name: str, goal: str, meta: dict | None,
                now: float, next_run_at: float,
                cron_expr: str | None = None,
                interval_s: float | None = None,
                run_at: float | None = None) -> int:
        if kind not in _KINDS:
            raise ValueError(f"unknown kind: {kind}")
        if not goal.strip():
            raise ValueError("goal cannot be blank")
        with self._lock:
            if self._enforce:
                n = self._conn.execute("SELECT COUNT(*) FROM schedules").fetchone()[0]
                if n >= MAX_SCHEDULES:
                    raise ValueError(f"at most {MAX_SCHEDULES} schedules; remove one first")
            cur = self._conn.execute(
                "INSERT INTO schedules(name, kind, cron_expr, interval_s, "
                "run_at, goal, meta_json, enabled, next_run_at, created_at) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
                (name, kind, cron_expr, interval_s, run_at, goal,
                 json.dumps(meta or {}), next_run_at, now),
            )
            self._conn.commit()
            return int(cur.lastrowid)


def _default_create_task(goal: str, idempotency_key: str | None) -> int:
    return _tasks.create_task(goal, idempotency_key=idempotency_key)


def _killswitch_active() -> bool:
    try:
        from core import killswitch
        return bool(killswitch.is_active())
    except Exception:
        return False


def cron_min_gap_s(expr: str, now: float, samples: int = 24) -> float:
    """Smallest gap between consecutive fires over the next `samples` fires."""
    t = _dt.datetime.fromtimestamp(now)
    prev = next_cron_after(expr, t)
    gap = float("inf")
    for _ in range(samples):
        nxt = next_cron_after(expr, prev)
        gap = min(gap, (nxt - prev).total_seconds())
        prev = nxt
    return gap


# ── process-wide instance (main.py) ──────────────────────────────────────────
_instance: Optional[Scheduler] = None
_instance_lock = threading.Lock()


def ensure_scheduler(db_path: Path | str, **kwargs) -> Scheduler:
    """THE scheduler for this process, created on first call. Later calls
    (e.g. a Live reconnect) return the same instance - never a second tick
    thread firing the same schedules."""
    global _instance
    with _instance_lock:
        if _instance is None:
            _instance = Scheduler(db_path, **kwargs)
        return _instance


def get_scheduler() -> Optional[Scheduler]:
    return _instance


def list_schedules() -> list[dict]:
    """Used by core.risk; [] when no scheduler runs in this process."""
    s = _instance
    return s.list() if s is not None else []


def reset_scheduler() -> None:
    """Tests only."""
    global _instance
    with _instance_lock:
        old, _instance = _instance, None
    if old is not None:
        old.stop_background(2.0)
