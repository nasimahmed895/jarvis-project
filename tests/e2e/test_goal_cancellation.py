"""
Cycle 2 / S3 end-to-end: cancellation, approval revocation, immediate goal
reconciliation. REAL TaskWorker + REAL tasks sqlite + REAL approval queue +
REAL GoalStore/GoalRunner/verification. Only the LLM backend and the tool
dispatcher are fakes (tool side effects are real files in tmp_path).

Every scenario asserts on persisted state, on the files on disk and on the
report text. Failures these tests pin (all reproduced on the old code):
  * cancel left the goal "executing" until an app restart;
  * a cancelled step that was still running flipped back to "done";
  * a task with some done + some cancelled steps was finalised "done";
  * a cancelled task's parked approval still ran its action when clicked.
"""
from __future__ import annotations

import asyncio
import threading
import time

import pytest

from core import confirm, goals, tasks
from core.goal_runner import GoalRunner
from core.goal_store import GoalStore
from tests.e2e.test_goal_delegation import (  # noqa: F401  (env is a fixture)
    CLOSED, DECLS, Env, FakeTools, ScriptedBackend, env, not_completed, script,
    wait_until,
)

pytestmark = pytest.mark.e2e

DECLS2 = DECLS + [{"name": n, "description": f"{n} tool"} for n in
                  ("slow", "thread_slow", "slow_gated", "slow_write")]


class SlowTools(FakeTools):
    """FakeTools plus tools that are still running when the owner cancels."""

    def __init__(self):
        super().__init__()
        self.started = threading.Event()
        self.thread_finished = threading.Event()
        self.thread_side_effect = None

    async def __call__(self, tool, args):
        if tool == "slow":
            self.calls.append((tool, dict(args)))
            self.started.set()
            await asyncio.sleep(30)
            return "slow finished"
        if tool == "slow_write":              # writes only AFTER the delay
            self.calls.append((tool, dict(args)))
            self.started.set()
            await asyncio.sleep(1.0)
            return self._write(args)
        if tool == "thread_slow":             # un-interruptible blocking tool
            self.calls.append((tool, dict(args)))
            self.started.set()

            def blocking():
                time.sleep(0.8)
                self.thread_finished.set()
                return "thread tool finished"
            return await asyncio.to_thread(blocking)
        if tool == "slow_gated":              # raises an approval, then keeps running
            self.calls.append((tool, dict(args)))
            confirm.request(
                key="slow_gated_write", title="Write the report file late",
                detail=str(args.get("path")), run=lambda: self._write(args),
                category="file_write", tool="slow_gated", args=dict(args))
            self.started.set()
            await asyncio.sleep(30)
            return "never"
        return await super().__call__(tool, args)


def setup_run(env, tool, criteria=None, extra_steps=(), tools=None):
    env.tools = tools or SlowTools()
    env.runner = env.make_runner(env.store, declarations_provider=lambda: list(DECLS2))
    script(env, criteria or env.file_criteria(), env.plan(tool=tool, extra_steps=extra_steps))
    env.start_worker()
    return env.runner


def two_step_plan(env):
    """step1 writes the file (real), step2 is slow and depends on it."""
    return [{"id": 2, "verb": "wait forever", "tool": "slow", "args": {},
             "deps": [1], "verify": None}]


# ---------------------------------------------------------- a. running step
def test_a_cancel_running_goal_closes_immediately_and_stops_the_step(env):
    runner = setup_run(env, "slow")
    run = runner.delegate("Do something slow")
    assert env.tools.started.wait(5), "slow step never started"
    tid = run.task_ids[0]

    t0 = time.monotonic()
    done = runner.cancel(run.id)
    elapsed = time.monotonic() - t0

    assert elapsed < 5.0, f"cancel took {elapsed:.1f}s"
    assert done.status == "cancelled"                         # closed NOW, no restart
    assert tasks.get_task(tid)["status"] == "cancelled"
    wait_until(lambda: tasks.task_steps(tid)[0]["status"] == "cancelled", what="step cancelled")
    rep = runner.report(run.id)
    assert rep.startswith("# CANCELLED:") and not_completed(rep)
    assert "cancelled by the owner" in rep
    assert "[UNVERIFIED] c1" in rep or "[FAILED] c1" in rep
    wait_until(lambda: env.announced, what="notification")
    assert env.announced[0].startswith(f"Goal #{run.id} CANCELLED:")
    assert len(env.announced) == 1


def test_a_cancelled_goal_stays_cancelled_after_the_worker_settles(env):
    runner = setup_run(env, "slow")
    run = runner.delegate("Do something slow")
    assert env.tools.started.wait(5)
    runner.cancel(run.id)
    time.sleep(1.5)                                           # let the worker loop run several ticks
    assert tasks.get_task(run.task_ids[0])["status"] == "cancelled"
    assert env.store.get(run.id).status == "cancelled"
    assert len(env.announced) == 1


def test_a_cancel_is_idempotent(env):
    runner = setup_run(env, "slow")
    run = runner.delegate("Do something slow")
    assert env.tools.started.wait(5)
    first = runner.cancel(run.id)
    snap = (first.updated_at, first.completed_at, list(first.notes))
    second = runner.cancel(run.id)
    assert second.status == "cancelled"
    assert (second.updated_at, second.completed_at, list(second.notes)) == snap
    assert len(env.announced) == 1


def test_a_cancel_unknown_goal_is_none(env):
    runner = setup_run(env, "slow")
    assert runner.cancel(9999) is None


# ----------------------------------------- b. result of a cancelled step is discarded
def test_b_late_result_of_a_cancelled_dispatch_cannot_revive_the_step(env):
    """A blocking tool cannot be interrupted; its output must still be discarded."""
    runner = setup_run(env, "thread_slow", criteria={"criteria": [
        {"text": "The tool reported thread tool finished", "kind": "deterministic",
         "spec": {"kind": "result_contains", "text": "thread tool finished"}},
        {"text": f"File {env.target} exists and is not empty", "kind": "deterministic",
         "spec": {"kind": "file_exists", "path": str(env.target), "non_empty": True}}]})
    run = runner.delegate("Run the blocking tool")
    assert env.tools.started.wait(5)
    done = runner.cancel(run.id)
    assert done.status == "cancelled"
    assert env.tools.thread_finished.wait(5), "the blocking tool should still finish"
    time.sleep(0.5)
    tid = run.task_ids[0]
    step = tasks.task_steps(tid)[0]
    assert step["status"] == "cancelled"                      # did NOT flip to done
    assert tasks.get_task(tid)["status"] == "cancelled"
    assert env.store.get(run.id).status == "cancelled"
    assert "thread tool finished" not in (step["result"] or "")


def test_b_cancelled_is_sticky_in_the_task_store(env):
    tid = tasks.create_task("g")
    sid = tasks.add_step(tid, 1, "v", "t")
    assert tasks.cancel_task(tid) is True
    tasks.set_step_status(sid, "done", result="late")
    tasks.set_task_status(tid, "done")
    assert tasks.get_step(sid)["status"] == "cancelled"
    assert tasks.get_task(tid)["status"] == "cancelled"
    assert tasks.cancel_task(tid) is False                    # idempotent


def test_b_cancel_never_rewrites_a_finished_task(env):
    tid = tasks.create_task("g")
    tasks.add_step(tid, 1, "v", "t")
    tasks.set_task_status(tid, "done")
    assert tasks.cancel_task(tid) is False
    assert tasks.get_task(tid)["status"] == "done"


# ----------------------------------------- c. partial progress is not "done"
def test_c_task_with_done_and_cancelled_steps_is_cancelled_not_done(env):
    runner = setup_run(env, "write_file", extra_steps=two_step_plan(env))
    run = runner.delegate("Write the file then wait")
    assert env.tools.started.wait(5)                          # step 2 is running => step 1 done
    tid = run.task_ids[0]
    assert env.target.read_text() == "hello world"
    done = runner.cancel(run.id)
    assert done.status == "cancelled"
    time.sleep(0.5)
    steps = {s["idx"]: s["status"] for s in tasks.task_steps(tid)}
    assert steps == {1: "done", 2: "cancelled"}
    assert tasks.get_task(tid)["status"] == "cancelled"       # used to be finalised "done"
    rep = runner.report(run.id)
    assert rep.startswith("# CANCELLED:")
    assert "[VERIFIED] c1" in rep                             # the achieved part is still evidenced


# ----------------------------------------- d. approvals are revoked by cancel
def _park(env, run):
    tid = run.task_ids[0]
    wait_until(lambda: any(s["status"] == "awaiting_user" for s in tasks.task_steps(tid)),
               what="step to park as awaiting_user")
    return tid


def test_d_cancel_while_awaiting_approval_then_late_click_runs_nothing(env):
    runner = setup_run(env, "gated")
    run = runner.delegate("Write the report file after I approve")
    tid = _park(env, run)
    (row,) = env.queue.pending()
    assert not env.target.exists()

    done = runner.cancel(run.id)
    assert done.status == "cancelled"
    assert confirm.pending_title() == "", "the banner must be taken down"
    assert env.queue.get(row["id"])["status"] == "expired"

    confirm.resolve(True, token=confirm.pending_token())                                     # a late click on the HUD
    time.sleep(0.5)
    assert not env.target.exists(), "cancelled task's approval must not run its action"
    assert env.queue.get(row["id"])["status"] != "consumed"
    assert tasks.get_task(tid)["status"] == "cancelled"
    assert env.store.get(run.id).status == "cancelled"
    assert not_completed(runner.report(run.id))


def test_d_approval_raised_mid_dispatch_is_revoked_too(env):
    """The tool raised the approval but the step never got to park."""
    runner = setup_run(env, "slow_gated")
    run = runner.delegate("Write the report file later")
    assert env.tools.started.wait(5)
    wait_until(lambda: env.queue.pending(), what="approval row")
    (row,) = env.queue.pending()
    done = runner.cancel(run.id)
    assert done.status == "cancelled"
    assert env.queue.get(row["id"])["status"] == "expired"
    confirm.resolve(True, token=confirm.pending_token())
    time.sleep(0.5)
    assert not env.target.exists()


def test_d_approval_already_clicked_but_not_run_is_revoked(env):
    q = env.queue
    aid = q.request("lvl3", "x", summary="s", ttl=60, step_id=None, args_hash="h")
    assert q.decide(aid, True, "hud") is True                 # approved, not consumed
    assert q.revoke(aid) is True
    assert q.consume(aid, "h") is False
    assert q.get(aid)["status"] == "expired"
    assert q.revoke(aid) is False                             # idempotent


# ----------------------------------------- e. every cancel path closes the goal
def test_e_agent_tool_cancel_path_closes_the_goal_without_goalrunner_cancel(env):
    runner = setup_run(env, "slow")
    run = runner.delegate("Do something slow")
    assert env.tools.started.wait(5)
    tasks.cancel_task(run.task_ids[0])                        # what main.py's agent(cancel) calls
    done = env.wait_closed(run.id, timeout=10)
    assert done.status == "cancelled"
    assert env.announced and env.announced[0].startswith(f"Goal #{run.id} CANCELLED:")


def test_e_dashboard_stop_path_closes_the_goal(env):
    runner = setup_run(env, "slow")
    run = runner.delegate("Do something slow")
    assert env.tools.started.wait(5)
    tasks.set_task_status(run.task_ids[0], "cancelled", "Stopped from dashboard.")
    done = env.wait_closed(run.id, timeout=10)
    assert done.status == "cancelled"
    assert tasks.task_steps(run.task_ids[0])[0]["status"] == "cancelled"   # steps were really stopped
    assert tasks.get_task(run.task_ids[0])["result"] == "Stopped from dashboard."


def test_e_goal_tool_cancel_action(env):
    import actions.goal as goal_action
    from core import goal_runner as gr
    runner = setup_run(env, "slow")
    gr._runner = runner
    try:
        run = runner.delegate("Do something slow")
        assert env.tools.started.wait(5)
        out = goal_action.goal({"action": "cancel", "id": run.id})
        assert "CANCELLED" in out and f"#{run.id}" in out
        again = goal_action.goal({"action": "cancel", "id": run.id})
        assert "already finished" in again
        assert "No goal run" in goal_action.goal({"action": "cancel", "id": 12345})
        assert "positive integer" in goal_action.goal({"action": "cancel"})
        assert "# CANCELLED:" in goal_action.goal({"action": "report", "id": run.id})
    finally:
        gr.reset()


def test_e_cancelled_before_any_task_exists(env):
    runner = setup_run(env, "slow")
    from core.goals import GoalSpec, Criterion
    spec = GoalSpec(goal="never started", criteria=[Criterion(
        "c1", "File /tmp/x exists", "deterministic", {"kind": "file_exists", "path": "/tmp/x"})])
    run = env.store.create(spec)
    out = runner.cancel(run.id)
    assert out.status == "cancelled" and out.task_ids == []
    assert any("nothing was executed" in n for n in out.notes)


# ----------------------------------------- f. restart recovery
def test_f_cancel_while_app_down_is_reconciled_on_restart(env):
    runner = setup_run(env, "gated")
    run = runner.delegate("Write the report file after I approve")
    tid = _park(env, run)
    (row,) = env.queue.pending()
    env.thread.stop()                                          # app goes down
    tasks.cancel_task(tid)                                     # e.g. CLI / another process
    assert env.store.get(run.id).status == "executing"         # nobody was there to close it

    store2 = GoalStore(env.goal_db)                            # restart
    announced2: list = []
    runner2 = GoalRunner(store2, notify=announced2.append,
                         declarations_provider=lambda: list(DECLS2))
    assert runner2.reconcile() == [run.id]
    final = store2.get(run.id)
    assert final.status == "cancelled"
    assert env.queue.get(row["id"])["status"] == "expired"     # approval was revoked at cancel time
    assert len(announced2) == 1
    assert announced2[0].startswith(f"Goal #{run.id} CANCELLED: Write the report file after I approve")
    assert runner2.reconcile() == []                           # idempotent
    store2.close()


def test_f_denied_approval_still_ends_failed_not_cancelled(env):
    runner = setup_run(env, "gated")
    run = runner.delegate("Write the report file after I approve")
    _park(env, run)
    confirm.resolve(False)
    done = env.wait_closed(run.id)
    assert done.status == "blocked" and not env.target.exists()


# ----------------------------------------- g. no regression for normal runs
def test_g_normal_run_unaffected_by_cancel_hooks(env):
    runner = setup_run(env, "write_file")
    run = runner.delegate("Write hello world into the report file")
    done = env.wait_closed(run.id)
    assert done.status == "completed"
    assert runner.cancel(run.id).status == "completed"         # cancelling a finished goal changes nothing
    assert tasks.get_task(done.task_ids[0])["status"] == "done"
