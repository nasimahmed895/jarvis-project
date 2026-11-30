"""Phase 1 / P1.8 (ResourceGate sizes worker concurrency) and P1.9 (durable
notifications: persisted, delivered once, survive restart)."""
from __future__ import annotations

import asyncio
import tempfile
import time
import unittest
from pathlib import Path

import pytest

from core import journal, notify, tasks
from core.resource_gate import ResourceGate, adaptive_inflight
from core.worker import TaskWorker


@pytest.fixture(autouse=True)
def _q():
    notify.reset_app_queue()
    yield
    notify.reset_app_queue()


# --------------------------------------------------------------- P1.8
class TestGateSizesConcurrency(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        base = Path(tempfile.mkdtemp(prefix="p18-"))
        tasks.connect(base / "tasks.sqlite")
        journal.connect(base / "journal")
        self.release = asyncio.Event()
        self.started = []

        async def dispatch(tool, args):
            self.started.append(tool)
            await self.release.wait()
            return "ok"
        self.dispatch = dispatch

    async def _inflight_under(self, cpu, ram):
        gate = ResourceGate(cpu_ceiling=101, ram_ceiling=101,
                            cpu_fn=lambda: cpu, ram_fn=lambda: ram)
        w = TaskWorker(dispatch=self.dispatch, notify=lambda m: None, resource_gate=gate)
        tid = tasks.create_task("many")
        for i in range(5):
            tasks.add_step(tid, i + 1, f"s{i}", "t", {"i": i}, [])
        await w._tick()
        await asyncio.sleep(0)
        n = len(w._inflight)
        self.release.set()
        for t in list(w._inflight.values()):
            await t
        return n

    async def test_comfortable_host_runs_base_concurrency(self):
        self.assertEqual(await self._inflight_under(10, 30), 3)

    async def test_memory_pressure_shrinks_concurrency(self):
        self.assertEqual(await self._inflight_under(10, 80), adaptive_inflight(10, 80, 3, 1))
        self.assertLess(adaptive_inflight(10, 80, 3, 1), 3)

    async def test_severe_pressure_still_makes_progress_with_one(self):
        gate = ResourceGate(cpu_ceiling=101, ram_ceiling=101, cpu_fn=lambda: 99, ram_fn=lambda: 99)
        self.assertEqual(gate.suggested_inflight(3), 1)


def test_main_wires_a_real_resource_gate():
    src = (Path(__file__).resolve().parents[2] / "main.py").read_text(encoding="utf-8")
    assert "resource_gate=_rgate" in src and "_RG()" in src


# --------------------------------------------------------------- P1.9
def test_publish_is_durable_and_delivered_once(tmp_path):
    got = []
    q = notify.configure_app_queue(tmp_path / "n.sqlite", [notify.CallableSink(got.append, "hud")])
    assert notify.publish("Goal #1 COMPLETED: x", kind="goal", dedup_key="goal:1:completed")
    assert notify.publish("Goal #1 COMPLETED: x", kind="goal", dedup_key="goal:1:completed")
    q.drain()
    q.drain()
    assert got == ["Goal #1 COMPLETED: x"]


def test_undelivered_notification_survives_a_restart(tmp_path):
    notify.configure_app_queue(tmp_path / "n.sqlite", [])           # no sink: HUD not up
    notify.publish("Task #3 failed — x", kind="task", dedup_key="task-failed:3")
    notify.reset_app_queue()                                        # "restart"
    got = []
    q = notify.configure_app_queue(tmp_path / "n.sqlite", [notify.CallableSink(got.append)])
    q.drain()
    assert got == ["Task #3 failed — x"]


def test_failing_sink_is_retried_not_lost(tmp_path):
    calls = []

    def flaky(text):
        calls.append(text)
        if len(calls) == 1:
            raise RuntimeError("hud not ready")
    q = notify.configure_app_queue(tmp_path / "n.sqlite", [notify.CallableSink(flaky)])
    notify.publish("x", dedup_key="k")
    q.drain()
    q.drain(now=time.time() + 10)
    assert calls == ["x", "x"] and q.pending_count() == 0


def test_without_app_queue_falls_back_to_callback():
    got = []
    assert notify.publish("hi", fallback=got.append) is False and got == ["hi"]


def test_drain_thread_delivers(tmp_path):
    got = []
    notify.configure_app_queue(tmp_path / "n.sqlite", [notify.CallableSink(got.append)])
    notify.start_drain_thread(0.05)
    assert notify.start_drain_thread(0.05) is False                 # one per process
    notify.publish("hello", dedup_key="h")
    end = time.time() + 3
    while not got and time.time() < end:
        time.sleep(0.02)
    assert got == ["hello"]


def test_goal_outcome_goes_through_the_durable_queue(tmp_path):
    from core import tasks as t
    from core.goal_runner import GoalRunner
    from core.goal_store import GoalStore
    from core.goals import manual_spec
    t.connect(tmp_path / "tasks.sqlite")
    got, direct = [], []
    q = notify.configure_app_queue(tmp_path / "n.sqlite", [notify.CallableSink(got.append)])
    store = GoalStore(tmp_path / "g.sqlite")
    r = GoalRunner(store, notify=direct.append)
    run = store.create(manual_spec("g", [{"text": "x", "kind": "deterministic",
                                          "spec": {"kind": "file_exists", "path": "/nope"}}]))
    r._announce(store.set_status(run.id, "failed"))
    r._announce(store.get(run.id))                                  # duplicate announce
    q.drain()
    assert len(got) == 1 and got[0].startswith(f"Goal #{run.id}") and direct == []
    store.close()
