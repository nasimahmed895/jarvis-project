"""Task priority + ready_steps ordering + backward-compatible migration."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from core import tasks


def _reset() -> None:
    with tasks._DB_LOCK:
        if tasks._DB is not None:
            tasks._DB.close()
        tasks._DB = None
        tasks._DB_PATH = None


@pytest.fixture
def db(tmp_path: Path):
    _reset()
    tasks.connect(tmp_path / "t.sqlite")
    yield tmp_path
    _reset()


def _one_step(prio, goal="g") -> tuple[int, int]:
    tid = tasks.create_task(goal, priority=prio)
    sid = tasks.add_step(tid, 1, "v", "speak", {"text": goal})
    return tid, sid


def test_default_priority_is_five(db):
    tid = tasks.create_task("x")
    assert tasks.get_task(tid)["priority"] == 5
    assert tasks.get_task(tid)["kind"] is None


def test_priority_zero_is_urgent_and_served_first(db):
    _, s_bg = _one_step(9, "bg")
    _, s_norm = _one_step(None, "norm")
    _, s_urgent = _one_step(0, "urgent")
    order = [s["id"] for s in tasks.ready_steps()]
    assert order == [s_urgent, s_norm, s_bg]


def test_equal_priority_is_fifo_and_stable(db):
    ids = [_one_step(3, f"g{i}")[1] for i in range(5)]
    assert [s["id"] for s in tasks.ready_steps()] == ids
    assert [s["id"] for s in tasks.ready_steps()] == ids  # stable


def test_limit_respects_priority(db):
    for _ in range(4):
        _one_step(5)
    _, urgent = _one_step(1)
    assert [s["id"] for s in tasks.ready_steps(limit=1)] == [urgent]


def test_set_task_priority_reorders(db):
    _, a = _one_step(5, "a")
    t2, b = _one_step(5, "b")
    assert [s["id"] for s in tasks.ready_steps()] == [a, b]
    assert tasks.set_task_priority(t2, 0) is True
    assert [s["id"] for s in tasks.ready_steps()] == [b, a]
    assert tasks.set_task_priority(99999, 1) is False


@pytest.mark.parametrize("bad", [-1, 10, "3", 2.5, True])
def test_invalid_priority_rejected(db, bad):
    with pytest.raises(ValueError):
        tasks.create_task("x", priority=bad)
    tid = tasks.create_task("y")
    with pytest.raises(ValueError):
        tasks.set_task_priority(tid, bad)


def test_invalid_kind_rejected_and_valid_kept(db):
    with pytest.raises(ValueError):
        tasks.create_task("x", kind="bogus")
    tid = tasks.create_task("x", kind="scheduled")
    assert tasks.get_task(tid)["kind"] == "scheduled"


def test_deps_still_gate_and_do_not_starve_ready_work(db):
    tid = tasks.create_task("chain", priority=0)
    s1 = tasks.add_step(tid, 1, "a", "speak", {})
    s2 = tasks.add_step(tid, 2, "b", "speak", {}, deps=[s1])
    other = tasks.create_task("other", priority=9)
    s3 = tasks.add_step(other, 1, "c", "speak", {})
    # s2 is blocked; with limit=2 the ready s3 must still be returned.
    assert [s["id"] for s in tasks.ready_steps(limit=2)] == [s1, s3]
    tasks.set_step_status(s1, "running")
    tasks.set_step_status(s1, "done", result="ok")
    assert [s["id"] for s in tasks.ready_steps(limit=2)] == [s2, s3]


def test_ready_steps_per_task_ordered_by_idx(db):
    tid = tasks.create_task("t")
    b = tasks.add_step(tid, 2, "b", "speak", {})
    a = tasks.add_step(tid, 1, "a", "speak", {})
    assert [s["id"] for s in tasks.ready_steps(task_id=tid)] == [a, b]


def test_cancelled_task_steps_not_ready(db):
    tid, sid = _one_step(0)
    tasks.cancel_task(tid)
    assert tasks.ready_steps() == []


def test_old_database_without_new_columns_migrates(tmp_path):
    _reset()
    path = tmp_path / "old.sqlite"
    con = sqlite3.connect(str(path))
    con.executescript(
        """
        CREATE TABLE tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, goal TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'planned', created_at REAL NOT NULL,
          updated_at REAL NOT NULL, result TEXT DEFAULT NULL,
          parent_id INTEGER DEFAULT NULL, replan_count INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE steps (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL,
          idx INTEGER NOT NULL, verb TEXT NOT NULL, tool TEXT NOT NULL,
          args_json TEXT NOT NULL DEFAULT '{}', deps_json TEXT NOT NULL DEFAULT '[]',
          verify_json TEXT DEFAULT NULL, status TEXT NOT NULL DEFAULT 'planned',
          result TEXT DEFAULT NULL, error TEXT DEFAULT NULL, started_at REAL DEFAULT NULL,
          finished_at REAL DEFAULT NULL);
        INSERT INTO tasks(goal, created_at, updated_at) VALUES('legacy', 1, 1);
        INSERT INTO steps(task_id, idx, verb, tool) VALUES(1, 1, 'v', 'speak');
        """
    )
    con.commit()
    con.close()
    try:
        tasks.connect(path)
        t = tasks.get_task(1)
        assert t["priority"] == 5 and t["kind"] is None
        s = tasks.get_step(1)
        assert s["attempts"] == 0 and s["worker"] is None
        assert [x["id"] for x in tasks.ready_steps()] == [1]
        new = tasks.create_task("new", priority=0)
        assert tasks.get_task(new)["priority"] == 0
        # re-running the migration is idempotent
        tasks._init_schema()
    finally:
        _reset()


def test_running_transition_counts_attempts(db):
    _, sid = _one_step(5)
    tasks.set_step_status(sid, "running")
    tasks.set_step_status(sid, "planned")     # crash rehydration
    tasks.set_step_status(sid, "running")
    tasks.set_step_status(sid, "done", result="ok")
    assert tasks.get_step(sid)["attempts"] == 2
