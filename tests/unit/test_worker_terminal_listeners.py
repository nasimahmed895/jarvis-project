"""TaskWorker terminal listeners: called on done/failed/cancelled; a bad listener is harmless."""
from __future__ import annotations

import asyncio

import pytest

from core import journal, tasks
from core import planner
from core.worker import TaskWorker

pytestmark = pytest.mark.unit


class Q:
    def __init__(self):
        self.items = []

    def enqueue(self, payload, dedup_key=None):
        self.items.append((payload, dedup_key))


@pytest.fixture(autouse=True)
def _db(tmp_path):
    tasks.connect(tmp_path / "tasks.sqlite")
    journal.connect(tmp_path / "journal")


async def _noop(tool, args):
    return "ok"


def finished_task(statuses):
    t = tasks.create_task("g")
    for i, st in enumerate(statuses, 1):
        sid = tasks.add_step(t, i, f"s{i}", "x", {}, [])
        tasks.set_step_status(sid, st)
    return t


@pytest.mark.parametrize("steps,expected", [
    (["done"], "done"), (["done", "failed"], "failed"), (["cancelled"], "cancelled")])
def test_listener_gets_task_id_and_terminal_status_without_a_loop(steps, expected):
    w = TaskWorker(_noop)
    seen = []
    w.add_terminal_listener(lambda tid, st: seen.append((tid, st)))
    t = finished_task(steps)
    w._maybe_finalise_task(t)
    assert seen == [(t, expected)]


def test_not_called_while_steps_remain_and_duplicates_ignored():
    w = TaskWorker(_noop)
    seen = []
    cb = lambda tid, st: seen.append((tid, st))
    w.add_terminal_listener(cb)
    w.add_terminal_listener(cb)                       # registered once
    t = finished_task(["done", "planned"])
    w._maybe_finalise_task(t)
    assert seen == []
    sid = tasks.task_steps(t)[1]["id"]
    tasks.set_step_status(sid, "done")
    w._maybe_finalise_task(t)
    assert seen == [(t, "done")]


def test_raising_listener_does_not_break_worker_queue_or_other_listeners():
    q = Q()
    w = TaskWorker(_noop, notify_queue=q)
    good = []

    def bad(tid, st):
        raise RuntimeError("listener bug")
    w.add_terminal_listener(bad)
    w.add_terminal_listener(lambda tid, st: good.append(tid))
    t = finished_task(["done"])
    w._maybe_finalise_task(t)                          # must not raise
    assert good == [t]
    assert tasks.get_task(t)["status"] == "done"
    assert q.items and q.items[0][1] == f"task:{t}:done"


def test_listener_runs_off_the_loop_inside_a_running_loop_and_errors_are_contained():
    import threading
    w = TaskWorker(_noop)
    threads = []
    w.add_terminal_listener(lambda tid, st: threads.append(threading.current_thread()))
    w.add_terminal_listener(lambda tid, st: 1 / 0)
    t = finished_task(["done"])

    async def main():
        w._maybe_finalise_task(t)
        await w.drain_terminal_listeners()
    asyncio.run(main())                                # no exception escapes
    assert len(threads) == 1 and threads[0] is not threading.main_thread()
    assert tasks.get_task(t)["status"] == "done"


def test_remove_listener():
    w = TaskWorker(_noop)
    seen = []
    cb = lambda tid, st: seen.append(tid)
    w.add_terminal_listener(cb)
    w.remove_terminal_listener(cb)
    w.remove_terminal_listener(cb)                     # removing twice is harmless
    w._maybe_finalise_task(finished_task(["done"]))
    assert seen == []


def test_commit_plan_holds_task_out_of_worker_until_all_steps_exist(monkeypatch):
    seen_status = []
    real_add = tasks.add_step

    def spy(*a, **k):
        seen_status.append(tasks.get_task(k["task_id"])["status"])
        return real_add(*a, **k)
    monkeypatch.setattr(tasks, "add_step", spy)
    steps = [{"id": 1, "verb": "a", "tool": "x", "args": {}, "deps": [], "verify": None},
             {"id": 2, "verb": "b", "tool": "x", "args": {}, "deps": [1], "verify": None}]
    tid = planner.commit_plan("g", steps)
    assert seen_status == ["awaiting_user", "awaiting_user"]   # not runnable while inserting
    assert tasks.get_task(tid)["status"] == "planned"
    assert len(tasks.ready_steps(tid)) == 1


def test_commit_plan_failure_cancels_half_built_task(monkeypatch):
    real_add = tasks.add_step
    n = {"c": 0}

    def flaky(*a, **k):
        n["c"] += 1
        if n["c"] == 2:
            raise RuntimeError("disk full")
        return real_add(*a, **k)
    monkeypatch.setattr(tasks, "add_step", flaky)
    steps = [{"id": 1, "verb": "a", "tool": "x", "args": {}, "deps": [], "verify": None},
             {"id": 2, "verb": "b", "tool": "x", "args": {}, "deps": [], "verify": None}]
    with pytest.raises(RuntimeError):
        planner.commit_plan("g", steps)
    t = tasks.list_tasks()[0]
    assert t["status"] == "cancelled" and tasks.ready_steps() == []
