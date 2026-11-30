"""Phase 4 e2e - role-scoped delegated goals through the REAL goal runner,
worker, task/goal stores and central policy (the dispatcher applies
policy.authorize exactly as main._agent_dispatch does). Only the LLM backend
and the tools are fakes."""
from __future__ import annotations

import pytest

from core import goals, policy, roles, tasks
from core.refusal import RefusedError
from tests.e2e.test_goal_delegation import (  # noqa: F401
    DECLS, env, not_completed, script, wait_until,
)

pytestmark = pytest.mark.e2e


@pytest.fixture
def gated(env, tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "AUDIT_PATH", tmp_path / "audit.jsonl")
    roles.connect(tmp_path / "roles.sqlite")
    inner = env.tools

    async def dispatch(tool, args):
        ok, text = policy.authorize(tool, args, kind="action", source="worker")
        if not ok:
            raise RefusedError(text)
        return await inner(tool, args)
    env.tools = dispatch
    return env


def test_role_with_the_tool_completes(gated):
    roles.save_custom({"id": "report_writer", "allowed_tools": ["write_file"], "max_level": 2})
    script(gated, gated.file_criteria(), gated.plan())
    gated.start_worker()
    run = gated.runner.delegate("Write the report file", role="report_writer")
    done = gated.wait_closed(run.id)
    assert done.status == "completed" and gated.target.read_text() == "hello world"
    assert tasks.role_of(done.task_ids[0]) == "report_writer"


def test_planner_cannot_use_a_tool_outside_the_role(gated):
    script(gated, gated.file_criteria(), gated.plan())        # model insists on write_file
    run = gated.runner.delegate("Write the report file", role="research_analyst")
    assert run.status == "blocked" and run.task_ids == []
    assert not gated.target.exists()


def test_execution_is_denied_even_if_a_step_slips_past_the_planner(gated):
    with roles.assign_on_create("research_analyst"):
        tid = tasks.create_task("tampered plan")
    tasks.add_step(tid, 1, "write", "write_file",
                   {"path": str(gated.target), "content": "x"}, [])
    gated.start_worker()
    wait_until(lambda: tasks.get_task(tid)["status"] in ("failed", "done"), what="task end")
    step = tasks.task_steps(tid)[0]
    assert step["status"] == "failed" and step["error"].startswith("[REFUSED]")
    assert "research_analyst" in step["error"]
    assert not gated.target.exists()


def test_unknown_role_blocks_before_anything_runs(gated):
    run = gated.runner.delegate("Write the report file", role="ghost")
    assert run.status == "blocked" and any("unknown role" in b for b in run.blockers)
