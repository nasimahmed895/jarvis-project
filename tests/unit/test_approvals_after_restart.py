"""Phase 1 / P1.3 - pending approvals survive a restart by being RE-ASKED.

A step parked by a previous process is re-queued so the real gate raises a
fresh approval (new token, new row, args re-evaluated); its old row is
expired. Approvals raised by THIS process (Live reconnect) are untouched."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from core import confirm, journal, tasks
from core.approval_queue import ApprovalQueue
from core.worker import TaskWorker


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="p13-"))
        tasks.connect(self.base / "tasks.sqlite")
        journal.connect(self.base / "journal")
        self.q = ApprovalQueue(self.base / "a.sqlite")
        confirm.use_queue(self.q)
        self.shown, self.calls, self.notes = [], [], []
        confirm.bind(show=lambda t, d, token="": self.shown.append((t, token)), hide=lambda: None)
        self.written = []

        async def dispatch(tool, args):
            self.calls.append((tool, dict(args)))
            return confirm.request("k", "Write the file", str(args.get("path")),
                                   run=lambda: self.written.append(args["path"]) or "wrote",
                                   tool=tool, args=dict(args))
        self.dispatch = dispatch

    def tearDown(self):
        confirm.bind(show=None, hide=None)
        confirm.use_queue(confirm._UNSET)
        confirm._pending = None
        confirm._issued_ids.clear()

    def worker(self):
        w = TaskWorker(dispatch=self.dispatch, notify=self.notes.append, approval_queue=self.q)
        return w

    async def drive(self, w, ticks=3):
        for _ in range(ticks):
            await w._tick()
            for t in list(w._inflight.values()):
                await t
            await asyncio.sleep(0)

    def task(self):
        tid = tasks.create_task("write")
        sid = tasks.add_step(tid, 1, "write the file", "gated_write", {"path": "/tmp/x"}, [])
        return tid, sid

    def simulate_restart(self):
        """A new process: in-memory approval state is gone."""
        confirm._issued_ids.clear()
        confirm._pending = None


class TestRestart(Base):
    async def test_ids_from_another_queue_database_do_not_collide(self):
        from core.approval_queue import ApprovalQueue
        other = ApprovalQueue(self.base / "other.sqlite")
        aid = other.request("c", "t", {}, ttl=60)
        confirm.mark_issued(other, aid)
        self.assertTrue(confirm.issued_in_this_process(aid, other))
        self.assertFalse(confirm.issued_in_this_process(aid, self.q))   # same id, other DB
        other.close()

    async def test_restart_reasks_with_a_fresh_approval_and_runs_once_on_approve(self):
        tid, sid = self.task()
        w = self.worker()
        w._rehydrate()
        await self.drive(w)
        self.assertEqual(tasks.get_step(sid)["status"], "awaiting_user")
        (old,) = self.q.all_for_step(sid)
        old_token = confirm.pending_token()

        self.simulate_restart()
        w2 = self.worker()
        w2._rehydrate()
        self.assertEqual(self.q.get(old["id"])["status"], "expired")      # old row can never run
        self.assertEqual(tasks.get_step(sid)["status"], "planned")
        await self.drive(w2)
        self.assertEqual(tasks.get_step(sid)["status"], "awaiting_user")
        rows = self.q.all_for_step(sid)
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(confirm.pending_token(), old_token)          # fresh token
        self.assertEqual(rows[0]["args_hash"], rows[1]["args_hash"])     # same args re-evaluated
        self.assertTrue(any("needs your approval again" in n for n in self.notes))

        # the old banner's token cannot approve the new request
        self.assertFalse(confirm.resolve(True, token=old_token, provenance="native"))
        self.assertTrue(confirm.resolve(True, token=confirm.pending_token(), provenance="native"))
        for _ in range(100):
            if self.written:
                break
            await asyncio.sleep(0.01)
        self.assertEqual(self.written, ["/tmp/x"])                        # exactly once

    async def test_reconnect_in_the_same_process_does_not_reask(self):
        tid, sid = self.task()
        w = self.worker()
        await self.drive(w)
        rows_before = self.q.all_for_step(sid)
        w2 = self.worker()                         # Live reconnect: same process
        w2._rehydrate()
        self.assertEqual(tasks.get_step(sid)["status"], "awaiting_user")
        self.assertEqual(self.q.all_for_step(sid), rows_before)
        self.assertEqual(len(self.calls), 1)

    async def test_decided_before_restart_is_not_reasked(self):
        tid, sid = self.task()
        w = self.worker()
        await self.drive(w)
        (row,) = self.q.all_for_step(sid)
        self.q.decide(row["id"], True, "hud")
        self.simulate_restart()
        self.worker()._rehydrate()
        self.assertEqual(tasks.get_step(sid)["status"], "awaiting_user")

    async def test_denied_after_reask_fails_as_refusal(self):
        tid, sid = self.task()
        w = self.worker()
        await self.drive(w)
        self.simulate_restart()
        w2 = self.worker()
        w2._rehydrate()
        await self.drive(w2)
        confirm.add_outcome_listener(w2._on_confirm_outcome) if hasattr(w2, "_on_confirm_outcome") else None
        w2.resolve_awaiting(sid, False, None, reason="user denied")
        s = tasks.get_step(sid)
        self.assertEqual(s["status"], "failed")
        self.assertTrue(s["error"].startswith("[REFUSED]"))
        self.assertEqual(self.written, [])
