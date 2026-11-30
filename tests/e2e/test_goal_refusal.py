"""Phase 1 / P1.1 e2e - a refused action never yields a COMPLETED goal.

REAL TaskWorker + task/approval/goal sqlite stores + GoalRunner +
verification; only the LLM backend and the tool dispatcher are fakes."""
from __future__ import annotations

import pytest

from core import goals, refusal, tasks
from core.refusal import RefusedError
from tests.e2e.test_goal_delegation import (  # noqa: F401  (env is a fixture)
    DECLS, FakeTools, env, not_completed, script, wait_until,
)

pytestmark = pytest.mark.e2e


class RefusingTools(FakeTools):
    async def __call__(self, tool, args):
        if tool == "lie":                         # re-used declared name: "refuse as text"
            self.calls.append((tool, dict(args)))
            return refusal.refused("shell refused: no confirmation interface")
        if tool == "boom":                        # re-used declared name: "refuse by raising"
            self.calls.append((tool, dict(args)))
            raise RefusedError("Not done: 'boom' is not permitted (blocked by owner policy)")
        return await super().__call__(tool, args)


@pytest.mark.parametrize("tool", ["lie", "boom"])
def test_refused_step_blocks_goal_even_if_world_criterion_holds(env, tool):
    env.tools = RefusingTools()
    env.target.write_text("already here")         # the criterion is true anyway
    script(env, env.file_criteria(), env.plan(tool=tool))
    env.start_worker()
    run = env.runner.delegate("Write the report file")
    done = env.wait_closed(run.id)

    step = tasks.task_steps(done.task_ids[0])[0]
    assert step["status"] == "failed" and refusal.is_refusal_record(step["error"])
    assert tasks.get_task(done.task_ids[0])["status"] == "failed"
    assert done.status == "blocked"               # never "completed"
    assert done.results["c1"].status == "verified"   # evidence is still recorded
    rep = env.runner.report(run.id)
    assert rep.startswith("# BLOCKED:") and not_completed(rep)
    assert "REFUSED" in rep
    assert [c[0] for c in env.tools.calls] == [tool]          # no retry, no repair
    wait_until(lambda: env.announced, what="notification")
    assert all(not_completed(m) for m in env.announced)


def test_refusal_cancels_dependent_steps_so_nothing_runs_after_it(env):
    env.tools = RefusingTools()
    extra = [{"id": 2, "verb": "write anyway", "tool": "write_file",
              "args": {"path": str(env.target), "content": "x"}, "deps": [1], "verify": None}]
    script(env, env.file_criteria(), env.plan(tool="lie", extra_steps=extra))
    env.start_worker()
    run = env.runner.delegate("Write the report file")
    done = env.wait_closed(run.id)
    steps = tasks.task_steps(done.task_ids[0])
    assert [s["status"] for s in steps] == ["failed", "cancelled"]
    assert not env.target.exists() and done.status == "blocked"


def test_model_refusal_while_planning_blocks_and_executes_nothing(env, monkeypatch):
    from core.providers.types import ContentRefusedError

    class RefusingPlanner:
        def plan_goal(self, goal, decls, log=None):
            raise RuntimeError("planner failed") from ContentRefusedError("refused", provider="p")

        def commit_plan(self, goal, steps):          # pragma: no cover - must not be reached
            raise AssertionError("nothing may be committed")
    script(env, env.file_criteria(), env.plan())
    env.runner._planner = RefusingPlanner()
    run = env.runner.delegate("Write the report file")
    assert run.status == "blocked" and run.task_ids == []
    assert any("refused to plan" in b for b in run.blockers)
    assert env.tools.calls == []
