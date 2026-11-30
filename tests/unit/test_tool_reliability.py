"""Phase 2 / P2-04 - execution reliability: bounded tool calls, typed
failures that executors cannot mistake for success, no duplicate side
effects after a crash."""
from __future__ import annotations

import asyncio
import tempfile
import time
import unittest
from pathlib import Path

import pytest

from core import journal, tasks, tool_result
from core.worker import TaskWorker
from tests.unit._main_dispatch_harness import build

pytestmark = pytest.mark.unit


def test_failure_is_typed_and_timeouts_are_per_tool():
    f = tool_result.failed("disk full")
    assert tool_result.is_failure(f) and f.startswith("[FAILED]")
    assert not tool_result.is_failure("[FAILED] looks like one but is plain text")
    assert tool_result.timeout_for("dev_agent") == 600 and tool_result.timeout_for("todo") == 120
    t = tool_result.timed_out("x", 5)
    assert tool_result.is_failure(t) and "UNKNOWN" in t


def test_side_effect_classification():
    assert tool_result.has_side_effects("send_message", {})
    assert tool_result.has_side_effects("file_controller", {"action": "write"})
    assert not tool_result.has_side_effects("web_search", {})


def test_live_dispatch_is_bounded(monkeypatch):
    lp = asyncio.new_event_loop()
    import threading
    th = threading.Thread(target=lp.run_forever, daemon=True)
    th.start()
    try:
        h = build(actions={"web_search": lambda a: time.sleep(2) or "late"})
        h._loop = lp
        monkeypatch.setitem(tool_result.TIMEOUTS, "web_search", 0.1)
        fc = type("FC", (), {"name": "web_search", "args": {"q": "x"}, "id": "1"})()
        out = asyncio.run_coroutine_threadsafe(h._execute_tool_inner(fc), lp).result(5)
        assert "did not finish within" in out.response["result"]
    finally:
        lp.call_soon_threadsafe(lp.stop)
        th.join(2)


class TestWorker(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        base = Path(tempfile.mkdtemp(prefix="p24-"))
        tasks.connect(base / "tasks.sqlite")
        journal.connect(base / "journal")
        self.calls = []

        async def dispatch(tool, args):
            self.calls.append(tool)
            if tool == "fails":
                return tool_result.failed("the API returned 500")
            if tool == "slow_send":
                await asyncio.sleep(5)
            return "ok"
        self.w = TaskWorker(dispatch=dispatch, notify=lambda m: None)

        async def no_repair(*a, **k):
            return None
        self.w._repair = no_repair

    async def drive(self, n=3):
        for _ in range(n):
            await self.w._tick()
            for t in list(self.w._inflight.values()):
                await t
            await asyncio.sleep(0)

    async def test_typed_failure_without_verifier_is_not_done(self):
        tid = tasks.create_task("g")
        s = tasks.add_step(tid, 1, "call api", "fails", {}, [])
        await self.drive()
        st = tasks.get_step(s)
        self.assertEqual(st["status"], "failed")
        self.assertIn("API returned 500", st["error"])

    async def test_timeout_on_a_side_effect_step_is_not_replanned(self):
        tid = tasks.create_task("g")
        replans = []
        self.w._declarations = lambda: replans.append(1) or [{"name": "x"}]
        s = tasks.add_step(tid, 1, "send", "slow_send", {}, [])
        conn = tasks._DB
        conn.execute("UPDATE steps SET timeout_s=1 WHERE id=?", (s,))
        conn.commit()
        await self.drive()
        st = tasks.get_step(s)
        self.assertEqual(st["status"], "failed")
        self.assertIn("outcome unknown", st["error"])
        self.assertEqual(replans, [])
