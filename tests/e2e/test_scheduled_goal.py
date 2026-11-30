"""Phase 1 / P1.2 e2e - a scheduled goal really runs.

REAL Scheduler (sqlite) + goal_runner.scheduled_fire + GoalRunner + TaskWorker
+ task/approval/goal stores + verification. Only the LLM backend and the tool
dispatcher are fakes (FakeTools writes real files)."""
from __future__ import annotations

import time

import pytest

from core import confirm, goal_runner, killswitch, tasks
from core import scheduler as sched_mod
from core.scheduler import Scheduler
from tests.e2e.test_goal_delegation import (  # noqa: F401  (env is a fixture)
    env, not_completed, script, wait_until,
)

pytestmark = pytest.mark.e2e


@pytest.fixture
def sched(env, tmp_path, monkeypatch):
    monkeypatch.setattr(goal_runner, "_runner", env.runner)
    monkeypatch.setattr(killswitch, "_FLAG_PATH", tmp_path / "ks.flag", raising=False)
    killswitch.reset()
    s = Scheduler(tmp_path / "sched.sqlite", fire_fn=goal_runner.scheduled_fire,
                  enforce_limits=True)
    yield s
    killswitch.reset()
    sched_mod.reset_scheduler()


def _runs(env):
    return env.store.list_runs(limit=50)


def test_scheduled_goal_fires_plans_executes_and_verifies(env, sched):
    script(env, env.file_criteria([env.wrote_criterion()]), env.plan())
    env.start_worker()
    sid = sched.add_once("nightly report", time.time() - 1, "Write hello world into the report file")
    assert sched.tick() == 1
    (run,) = _runs(env)
    done = env.wait_closed(run.id)
    assert done.status == "completed"
    assert env.target.read_text() == "hello world"            # the real side effect
    (fire,) = sched.history(sid)
    assert fire["status"] == "dispatched" and fire["ref"].startswith(f"goal:{run.id}:")
    rep = env.runner.report(run.id)
    assert rep.startswith("# COMPLETED:")
    assert any("Scheduled 'nightly report' started as goal" in m for m in env.announced)


def test_restart_with_the_same_db_does_not_run_the_goal_twice(env, sched, tmp_path):
    script(env, env.file_criteria(), env.plan())
    env.start_worker()
    sid = sched.add_interval("hourly", 3600, "Write the report file", start_at=time.time() - 1)
    assert sched.tick() == 1
    restarted = Scheduler(tmp_path / "sched.sqlite", fire_fn=goal_runner.scheduled_fire,
                          enforce_limits=True)                 # same DB, "after restart"
    assert restarted.tick() == 0
    assert len(_runs(env)) == 1 and len(sched.history(sid)) == 1


def test_killswitch_stops_scheduled_goals(env, sched):
    script(env, env.file_criteria(), env.plan())
    sched.add_once("t", time.time() - 1, "Write the report file")
    killswitch.trigger("owner stop")
    assert sched.tick() == 0 and _runs(env) == []
    killswitch.reset()
    assert sched.tick() == 1 and len(_runs(env)) == 1


def test_unattended_scheduled_goal_parks_gated_step_for_the_owner(env, sched):
    confirm.bind(show=lambda *a, **k: None, hide=lambda: None)
    try:
        script(env, env.file_criteria(), env.plan(tool="gated"))
        env.start_worker()
        sched.add_once("t", time.time() - 1, "Write the report file")
        sched.tick()
        (run,) = _runs(env)
        wait_until(lambda: (lambda r: r.task_ids and tasks.task_steps(r.task_ids[0])
                            and tasks.task_steps(r.task_ids[0])[0]["status"] == "awaiting_user")(
                                env.store.get(run.id)), what="step to park")
        assert not env.target.exists()                         # nothing ran without the HUD
        assert env.store.get(run.id).status == "executing"
    finally:
        confirm.bind(show=None, hide=None)
        confirm._pending = None


def test_vague_scheduled_goal_is_blocked_and_runs_nothing(env, sched):
    script(env, {"criteria": [{"text": "it works", "kind": "judged"}]}, env.plan())
    sched.add_once("t", time.time() - 1, "Make things better")
    sched.tick()
    (run,) = _runs(env)
    assert run.status == "blocked" and run.task_ids == []
    assert env.tools.calls == []
