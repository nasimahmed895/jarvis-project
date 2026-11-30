"""Worker handling of the [CONFIRMATION_PENDING] sentinel."""
from __future__ import annotations

import asyncio
import tempfile
import threading
import time
import unittest
from pathlib import Path

from core import confirm, journal, tasks
from core.approval_queue import ApprovalQueue
from core.worker import TaskWorker

SENTINEL = "[CONFIRMATION_PENDING] I have put a confirmation on screen."


class AwaitingBase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        base = Path(tempfile.mkdtemp(prefix="worker-await-"))
        tasks.connect(base / "tasks.sqlite")
        journal.connect(base / "journal")
        self.q = ApprovalQueue(base / "approvals.sqlite")
        confirm.use_queue(self.q)
        self.calls: list[str] = []
        self.notes: list[str] = []

        async def dispatch(tool, args):
            self.calls.append(tool)
            if tool == "gated":
                return SENTINEL
            return "ok"

        self.dispatch = dispatch
        self.w = TaskWorker(dispatch=dispatch, notify=self.notes.append,
                            approval_queue=self.q)

    def tearDown(self):
        confirm.use_queue(confirm._UNSET)
        confirm.bind(show=None, hide=None)
        confirm._pending = None

    async def drive(self, ticks=4):
        for _ in range(ticks):
            await self.w._tick()
            for t in list(self.w._inflight.values()):
                await t
            await asyncio.sleep(0)
        await self.w._tick()    # reap

    def make_task(self):
        tid = tasks.create_task("send a message then log it")
        a = tasks.add_step(tid, 1, "send", "gated", {"to": "x"}, [])
        b = tasks.add_step(tid, 2, "log", "plain", {}, [a])
        return tid, a, b


class TestSentinelParksStep(AwaitingBase):
    async def test_step_awaits_and_dependent_is_blocked(self):
        tid, a, b = self.make_task()
        await self.drive()
        self.assertEqual(tasks.get_step(a)["status"], "awaiting_user")
        self.assertEqual(tasks.get_step(b)["status"], "planned")
        self.assertEqual(self.calls, ["gated"])
        # Task is neither done nor failed while a step awaits the user.
        self.assertEqual(tasks.get_task(tid)["status"], "running")

    async def test_approve_completes_step_and_runs_dependent(self):
        tid, a, b = self.make_task()
        await self.drive()
        self.assertTrue(self.w.resolve_awaiting(a, True, "Message sent."))
        self.assertEqual(tasks.get_step(a)["status"], "done")
        self.assertEqual(tasks.get_step(a)["result"], "Message sent.")
        await self.drive()
        self.assertEqual(tasks.get_step(b)["status"], "done")
        self.assertEqual(tasks.get_task(tid)["status"], "done")
        self.assertEqual(self.calls, ["gated", "plain"])

    async def test_deny_fails_step_cancels_dependents_no_replan(self):
        replans = []
        self.w._declarations = lambda: replans.append(1) or []
        tid, a, b = self.make_task()
        await self.drive()
        self.assertTrue(self.w.resolve_awaiting(a, False, None))
        s = tasks.get_step(a)
        self.assertEqual(s["status"], "failed")
        self.assertEqual(s["error"], "[REFUSED] user denied")
        self.assertEqual(tasks.get_step(b)["status"], "cancelled")
        self.assertEqual(replans, [])
        self.assertEqual(tasks.get_task(tid)["status"], "failed")
        await self.drive()
        self.assertEqual(self.calls, ["gated"])      # never retried

    async def test_resolve_is_idempotent(self):
        _, a, _ = self.make_task()
        await self.drive()
        self.assertTrue(self.w.resolve_awaiting(a, True, "x"))
        self.assertFalse(self.w.resolve_awaiting(a, False, None))
        self.assertEqual(tasks.get_step(a)["status"], "done")

    async def test_resolve_ignores_non_awaiting_step(self):
        tid = tasks.create_task("g")
        s = tasks.add_step(tid, 1, "v", "plain", {}, [])
        self.assertFalse(self.w.resolve_awaiting(s, False, None))
        self.assertEqual(tasks.get_step(s)["status"], "planned")


class TestExpiryAndRestart(AwaitingBase):
    async def test_queue_expiry_fails_step_without_replan(self):
        replans = []
        self.w._declarations = lambda: replans.append(1) or []
        tid, a, b = self.make_task()
        await self.drive()
        # Pretend the approval raised during dispatch (same queue row).
        aid = self.q.request("lvl3", "gated", {}, ttl=0.01)
        self.q.link_step(aid, a)
        time.sleep(0.05)
        self.w._last_sweep = 0
        await self.w._tick()
        s = tasks.get_step(a)
        self.assertEqual((s["status"], s["error"]), ("failed", "[REFUSED] approval expired"))
        self.assertEqual(tasks.get_step(b)["status"], "cancelled")
        self.assertEqual(replans, [])

    async def test_rehydrate_keeps_awaiting(self):
        tid, a, b = self.make_task()
        await self.drive()
        aid = self.q.request("lvl3", "gated", {}, ttl=60)
        self.q.link_step(aid, a)
        # Raised by THIS process (Live reconnect, not a restart): stays parked.
        # A row from a previous process is re-asked instead (Phase 1 / P1.3).
        confirm.mark_issued(self.q, aid)
        w2 = TaskWorker(dispatch=self.dispatch, notify=lambda _m: None,
                        approval_queue=self.q)
        w2._rehydrate()
        self.assertEqual(tasks.get_step(a)["status"], "awaiting_user")
        w2._last_sweep = 0
        await w2._tick()
        self.assertEqual(tasks.get_step(a)["status"], "awaiting_user")
        self.assertEqual(tasks.get_step(b)["status"], "planned")
        self.assertEqual(self.calls, ["gated"])      # not re-dispatched

    async def test_rehydrate_still_resets_running(self):
        """A READ-ONLY step interrupted by a crash is retried."""
        tid = tasks.create_task("g")
        s = tasks.add_step(tid, 1, "v", "web_search", {"query": "x"}, [])
        tasks.set_task_status(tid, "running")
        tasks.set_step_status(s, "running")
        self.w._rehydrate()
        self.assertEqual(tasks.get_step(s)["status"], "planned")

    async def test_rehydrate_never_retries_a_side_effect_step(self):
        """Phase 2 / P2-04: a step that may already have acted (send, write,
        move...) is failed honestly instead of being run a second time."""
        tid = tasks.create_task("g")
        s = tasks.add_step(tid, 1, "send", "send_message", {"receiver": "a"}, [])
        b = tasks.add_step(tid, 2, "log", "web_search", {}, [s])
        tasks.set_task_status(tid, "running")
        tasks.set_step_status(s, "running")
        self.w._rehydrate()
        st = tasks.get_step(s)
        self.assertEqual(st["status"], "failed")
        self.assertIn("duplicate side effect", st["error"])
        self.assertEqual(tasks.get_step(b)["status"], "cancelled")

    async def test_unlinked_awaiting_expires_on_fallback_deadline(self):
        tid, a, b = self.make_task()
        await self.drive()
        self.w._approval_queue = None
        self.w._queue = lambda: None
        self.w._await_deadline[a] = time.monotonic() - 1
        self.w._last_sweep = 0
        await self.w._tick()
        self.assertEqual(tasks.get_step(a)["status"], "failed")


class TestEndToEndWithConfirm(AwaitingBase):
    async def test_hud_confirm_resolves_step(self):
        ran = threading.Event()

        async def dispatch(tool, args):
            if tool == "gated":
                return confirm.request("k", "Send msg", "to x",
                                       lambda: ran.set() or "Sent to x.",
                                       tool="gated", args=args)
            return "ok"

        self.w._dispatch = dispatch
        confirm.bind(show=lambda *_: None, hide=lambda: None)
        confirm.add_outcome_listener(self.w.on_confirm_outcome)
        try:
            tid, a, b = self.make_task()
            await self.drive()
            self.assertEqual(tasks.get_step(a)["status"], "awaiting_user")
            row = self.q.for_step(a)
            self.assertIsNotNone(row)           # linked via step_scope
            confirm.resolve(True, token=confirm.pending_token())
            self.assertTrue(ran.wait(2))
            for _ in range(200):
                if tasks.get_step(a)["status"] != "awaiting_user":
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(tasks.get_step(a)["status"], "done")
            self.assertEqual(tasks.get_step(a)["result"], "Sent to x.")
            await self.drive()
            self.assertEqual(tasks.get_step(b)["status"], "done")
        finally:
            confirm.remove_outcome_listener(self.w.on_confirm_outcome)

    async def test_hud_cancel_fails_step(self):
        async def dispatch(tool, args):
            if tool == "gated":
                return confirm.request("k", "Send msg", "", lambda: "never")
            return "ok"

        self.w._dispatch = dispatch
        confirm.bind(show=lambda *_: None, hide=lambda: None)
        confirm.add_outcome_listener(self.w.on_confirm_outcome)
        try:
            tid, a, b = self.make_task()
            await self.drive()
            confirm.resolve(False)
            s = tasks.get_step(a)
            self.assertEqual((s["status"], s["error"]), ("failed", "[REFUSED] user denied"))
            self.assertEqual(tasks.get_step(b)["status"], "cancelled")
            self.assertEqual(self.q.for_step(a)["approver"], "hud")
        finally:
            confirm.remove_outcome_listener(self.w.on_confirm_outcome)

    async def test_superseded_request_fails_first_step(self):
        async def dispatch(tool, args):
            return confirm.request("k", f"Do {args['n']}", "",
                                   lambda: "ran", tool=tool)

        self.w._dispatch = dispatch
        confirm.bind(show=lambda *_: None, hide=lambda: None)
        confirm.add_outcome_listener(self.w.on_confirm_outcome)
        try:
            t1 = tasks.create_task("one")
            s1 = tasks.add_step(t1, 1, "v", "gated1", {"n": 1}, [])
            await self.drive()
            t2 = tasks.create_task("two")
            s2 = tasks.add_step(t2, 1, "v", "gated2", {"n": 2}, [])
            await self.drive()
            self.assertEqual(tasks.get_step(s2)["status"], "awaiting_user")
            s = tasks.get_step(s1)
            self.assertEqual(s["status"], "failed")
            self.assertIn("superseded", s["error"])
        finally:
            confirm.remove_outcome_listener(self.w.on_confirm_outcome)


if __name__ == "__main__":
    unittest.main()
