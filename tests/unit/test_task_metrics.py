"""task_metrics / record_completed math."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from core import tasks
from tests.unit.test_task_priority import _reset


@pytest.fixture
def db(tmp_path: Path):
    _reset()
    tasks.connect(tmp_path / "m.sqlite")
    yield
    _reset()


def _rec(tool, status, dur=None, attempts=1, worker=None, kind="micro"):
    return tasks.record_completed(f"{tool} g", tool, {"a": 1}, status=status,
                                  attempts=attempts, duration_s=dur,
                                  worker=worker, kind=kind)


def _by_key(rows):
    return {r["key"]: r for r in rows}


def test_empty_metrics(db):
    assert tasks.task_metrics() == []


def test_per_tool_math(db):
    _rec("shell", "done", 1.0)
    _rec("shell", "done", 3.0, attempts=3)      # 2 retries
    _rec("shell", "failed", 2.0, attempts=2)    # 1 retry
    _rec("shell", "awaiting_user", 0.5)
    _rec("open", "done", 0.2)
    m = _by_key(tasks.task_metrics("tool"))
    s = m["shell"]
    assert s["total"] == 4
    assert (s["done"], s["failed"], s["awaiting_user"]) == (2, 1, 1)
    assert s["success_rate"] == pytest.approx(2 / 3)
    assert s["avg_duration_s"] == pytest.approx(2.0)   # done+failed only
    assert s["attempts"] == 7 and s["retries"] == 3
    assert m["open"]["success_rate"] == 1.0
    assert tasks.task_metrics("tool")[0]["key"] == "shell"   # sorted by total


def test_success_rate_none_without_outcomes(db):
    _rec("x", "awaiting_user")
    r = tasks.task_metrics()[0]
    assert r["success_rate"] is None and r["avg_duration_s"] is None


def test_group_by_worker_and_kind(db):
    _rec("a", "done", 1, worker="w1")
    _rec("b", "failed", 1, worker="w1")
    _rec("c", "done", 1, worker=None, kind="plan")
    w = _by_key(tasks.task_metrics("worker"))
    assert w["w1"]["total"] == 2 and w["(unassigned)"]["total"] == 1
    k = _by_key(tasks.task_metrics("kind"))
    assert k["micro"]["total"] == 2 and k["plan"]["total"] == 1


def test_since_filter(db):
    _rec("old", "done", 1)
    cutoff = time.time() + 0.01
    time.sleep(0.03)
    _rec("new", "done", 1)
    keys = {r["key"] for r in tasks.task_metrics(since=cutoff)}
    assert keys == {"new"}


def test_invalid_group_rejected(db):
    with pytest.raises(ValueError):
        tasks.task_metrics("password; DROP TABLE tasks")


def test_worker_path_populates_metrics(db):
    tid = tasks.create_task("g")
    sid = tasks.add_step(tid, 1, "v", "shell", {})
    tasks.set_step_status(sid, "running")
    tasks.set_step_status(sid, "planned")
    tasks.set_step_status(sid, "running")
    tasks.set_step_status(sid, "failed", error="boom")
    tasks.set_step_worker(sid, "w9")
    r = _by_key(tasks.task_metrics("worker"))["w9"]
    assert r["failed"] == 1 and r["attempts"] == 2 and r["retries"] == 1
    assert r["avg_duration_s"] is not None


def test_active_steps_counted_separately(db):
    tid = tasks.create_task("g")
    tasks.add_step(tid, 1, "v", "shell", {})
    r = tasks.task_metrics()[0]
    assert r["active"] == 1 and r["success_rate"] is None


def test_record_completed_is_terminal_and_not_queued(db):
    tid = _rec("shell", "done", 0.5)
    t = tasks.get_task(tid)
    assert t["status"] == "done" and t["kind"] == "micro"
    assert tasks.ready_steps() == []
    st = tasks.task_steps(tid)
    assert len(st) == 1 and st[0]["status"] == "done"
    assert st[0]["duration_s"] == pytest.approx(0.5, abs=0.01)
    assert tasks.pending_task_count() == 0


def test_record_completed_awaiting_counts_pending(db):
    _rec("shell", "awaiting_user")
    assert tasks.pending_task_count() == 1


def test_record_completed_bad_status_rolls_nothing(db):
    with pytest.raises(ValueError):
        tasks.record_completed("g", "t", {}, status="planned")
    assert tasks.list_tasks() == []
