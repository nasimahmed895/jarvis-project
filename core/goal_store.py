"""
GoalStore - durable record of goal runs (sqlite, resume-safe).

    store = GoalStore("memory/goals.sqlite")      # default path is gitignored
    run = store.create(spec)                      # status "accepted"
    store.link_task(run.id, task_id)
    store.set_status(run.id, "executing")
    store.record_result(run.id, "c1", CriterionResult("verified", "file is 1.2 kB", "code:file_exists"))
    store.set_status(run.id, "completed")         # raises unless every required criterion is verified

Everything is committed per call, so a crash or restart loses nothing; reopen
the same path and `get` / `list_open` return the saved state.

Integrity rule (enforced here, not just by convention): a run can only be
"completed" while every required criterion is verified with non-empty
evidence. If a later result invalidates that, the run is demoted to "partial".
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from core.goals import (
    Criterion, CriterionResult, Feasibility, GoalSpec, RUN_STATUSES,
    can_complete,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "memory" / "goals.sqlite"     # matched by .gitignore memory/*.sqlite

OPEN_STATUSES = ("accepted", "planning", "executing", "verifying")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS goal_runs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    goal             TEXT NOT NULL,
    status           TEXT NOT NULL,
    criteria_source  TEXT NOT NULL DEFAULT 'model',
    criteria_json    TEXT NOT NULL DEFAULT '[]',
    results_json     TEXT NOT NULL DEFAULT '{}',
    task_ids_json    TEXT NOT NULL DEFAULT '[]',
    blockers_json    TEXT NOT NULL DEFAULT '[]',
    feasibility_json TEXT,
    notes_json       TEXT NOT NULL DEFAULT '[]',
    executor_provider TEXT,
    created_at       REAL NOT NULL,
    updated_at       REAL NOT NULL,
    completed_at     REAL
);
CREATE INDEX IF NOT EXISTS idx_goal_runs_status ON goal_runs(status);
"""


@dataclass
class GoalRun:
    id: int
    goal: str
    status: str
    criteria: list = field(default_factory=list)       # list[Criterion]
    results: dict = field(default_factory=dict)        # criterion id -> CriterionResult
    task_ids: list = field(default_factory=list)
    blockers: list = field(default_factory=list)
    feasibility: Optional[Feasibility] = None
    criteria_source: str = "model"
    notes: list = field(default_factory=list)
    executor_provider: Optional[str] = None
    created_at: float = 0.0
    updated_at: float = 0.0
    completed_at: Optional[float] = None


class GoalStoreError(ValueError):
    pass


class GoalStore:
    def __init__(self, path=None, *, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path) if path is not None else DEFAULT_PATH
        self.clock = clock
        self._lock = threading.RLock()
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(_SCHEMA)
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---------------------------------------------------------------- write
    def create(self, spec: GoalSpec, *, executor_provider: Optional[str] = None) -> GoalRun:
        now = self.clock()
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO goal_runs (goal,status,criteria_source,criteria_json,"
                "blockers_json,feasibility_json,executor_provider,created_at,updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (spec.goal, "accepted", spec.criteria_source,
                 json.dumps([c.to_dict() for c in spec.criteria]),
                 json.dumps(list(spec.blockers)),
                 json.dumps(spec.feasibility.to_dict()) if spec.feasibility else None,
                 executor_provider, now, now))
            self._db.commit()
            return self.get(cur.lastrowid)

    def _require(self, run_id: int) -> GoalRun:
        run = self.get(run_id)
        if run is None:
            raise GoalStoreError(f"no goal run {run_id}")
        return run

    def _update(self, run_id: int, **cols) -> None:
        cols["updated_at"] = self.clock()
        sets = ", ".join(f"{k}=?" for k in cols)
        with self._lock:
            self._db.execute(f"UPDATE goal_runs SET {sets} WHERE id=?",
                             (*cols.values(), run_id))
            self._db.commit()

    def set_status(self, run_id: int, status: str) -> GoalRun:
        """Change status. "completed" is refused unless can_complete() holds."""
        if status not in RUN_STATUSES:
            raise GoalStoreError(f"status must be one of {RUN_STATUSES}")
        with self._lock:
            run = self._require(run_id)
            if status == "completed" and not can_complete(run.criteria, run.results):
                raise GoalStoreError(
                    "cannot mark completed: every required criterion must be "
                    "verified with evidence")
            done = self.clock() if status in ("completed", "partial", "failed", "blocked",
                                              "cancelled") else None
            self._update(run_id, status=status, completed_at=done)
            return self._require(run_id)

    def record_result(self, run_id: int, criterion_id: str,
                      result: CriterionResult) -> GoalRun:
        with self._lock:
            run = self._require(run_id)
            if criterion_id not in {c.id for c in run.criteria}:
                raise GoalStoreError(f"unknown criterion {criterion_id!r}")
            run.results[criterion_id] = result
            cols = {"results_json": json.dumps({k: v.to_dict() for k, v in run.results.items()})}
            if run.status == "completed" and not can_complete(run.criteria, run.results):
                cols["status"] = "partial"      # evidence no longer supports completion
            self._update(run_id, **cols)
            return self._require(run_id)

    def link_task(self, run_id: int, task_id: int) -> GoalRun:
        with self._lock:
            run = self._require(run_id)
            if task_id not in run.task_ids:
                run.task_ids.append(int(task_id))
                self._update(run_id, task_ids_json=json.dumps(run.task_ids))
            return self._require(run_id)

    def set_blockers(self, run_id: int, blockers: list) -> GoalRun:
        self._require(run_id)
        self._update(run_id, blockers_json=json.dumps([str(b) for b in blockers]))
        return self._require(run_id)

    def add_note(self, run_id: int, note: str) -> GoalRun:
        with self._lock:
            run = self._require(run_id)
            run.notes.append(str(note)[:500])
            self._update(run_id, notes_json=json.dumps(run.notes))
            return self._require(run_id)

    def set_executor(self, run_id: int, provider: Optional[str]) -> GoalRun:
        self._require(run_id)
        self._update(run_id, executor_provider=provider)
        return self._require(run_id)

    # ----------------------------------------------------------------- read
    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> GoalRun:
        return GoalRun(
            id=row["id"], goal=row["goal"], status=row["status"],
            criteria=[Criterion.from_dict(d) for d in json.loads(row["criteria_json"])],
            results={k: CriterionResult.from_dict(v)
                     for k, v in json.loads(row["results_json"]).items()},
            task_ids=json.loads(row["task_ids_json"]),
            blockers=json.loads(row["blockers_json"]),
            feasibility=Feasibility.from_dict(json.loads(row["feasibility_json"])
                                              if row["feasibility_json"] else None),
            criteria_source=row["criteria_source"],
            notes=json.loads(row["notes_json"]),
            executor_provider=row["executor_provider"],
            created_at=row["created_at"], updated_at=row["updated_at"],
            completed_at=row["completed_at"])

    def get(self, run_id: int) -> Optional[GoalRun]:
        with self._lock:
            row = self._db.execute("SELECT * FROM goal_runs WHERE id=?", (run_id,)).fetchone()
        return self._row_to_run(row) if row else None

    def list_runs(self, status: Optional[str] = None, limit: int = 50) -> list:
        q, args = "SELECT * FROM goal_runs", []
        if status:
            q += " WHERE status=?"
            args.append(status)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            rows = self._db.execute(q, args).fetchall()
        return [self._row_to_run(r) for r in rows]

    def list_open(self) -> list:
        """Runs that were interrupted mid-flight (resume candidates)."""
        marks = ",".join("?" * len(OPEN_STATUSES))
        with self._lock:
            rows = self._db.execute(
                f"SELECT * FROM goal_runs WHERE status IN ({marks}) ORDER BY id",
                OPEN_STATUSES).fetchall()
        return [self._row_to_run(r) for r in rows]

    def find_by_task(self, task_id: int) -> Optional[GoalRun]:
        for run in self.list_runs(limit=500):
            if task_id in run.task_ids:
                return run
        return None
