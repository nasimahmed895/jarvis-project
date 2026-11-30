"""actions/goal.py: loader contract, unconfigured runner, input validation, approval levels."""
from __future__ import annotations

import json

import pytest

from actions import goal as goal_action
from core import action_loader, approval, tasks
from core import goal_runner as gr
from core.goal_store import GoalStore

pytestmark = pytest.mark.unit

CRIT = [{"text": "File /tmp/jarvis-x/out.txt exists", "kind": "deterministic",
         "spec": {"kind": "file_exists", "path": "/tmp/jarvis-x/out.txt"}}]


class Planner:
    def plan_goal(self, goal, declarations, log=None):
        return [{"id": 1, "verb": "do", "tool": "write_file", "args": {}, "deps": [], "verify": None}]

    def commit_plan(self, goal, steps):
        from core import planner
        return planner.commit_plan(goal, steps)


@pytest.fixture(autouse=True)
def _reset():
    gr.reset()
    yield
    gr.reset()


@pytest.fixture
def configured(tmp_path):
    tasks.connect(tmp_path / "tasks.sqlite")
    store = GoalStore(tmp_path / "goals.sqlite")
    gr.configure(store, planner=Planner(),
                 declarations_provider=lambda: [{"name": "write_file", "description": "w"}])
    yield store
    store.close()


def run(**p):
    return goal_action.goal(p)


def test_tool_dict_passes_loader_validation():
    rec = action_loader._validate(goal_action, "goal.py")
    assert rec.valid, rec.error
    assert rec.name == "goal" and rec.parameters["type"] == "OBJECT"
    d = rec.description.lower()
    assert "multi-step" in d and "verified" in d and "never tell the owner" in d
    assert "report" in d and "completed" in d


def test_discovered_by_the_real_actions_directory():
    from pathlib import Path
    reg = action_loader.discover_actions(Path(goal_action.__file__).parent, logger=lambda m: None)
    assert reg.has("goal")


def test_unconfigured_runner_returns_clear_message_for_every_action():
    for a in ("delegate", "status", "report", "list"):
        out = run(action=a, goal="x", id=1)
        assert "not configured" in out and "Nothing was started" in out


def test_unknown_action_and_junk_parameters_never_raise():
    assert "unknown action" in run(action="explode")
    assert "unknown action" in goal_action.goal(None)
    assert "unknown action" in goal_action.goal({"action": 5})


def test_delegate_validation(configured):
    assert "provide a 'goal'" in run(action="delegate")
    assert "provide a 'goal'" in run(action="delegate", goal=123)
    assert "JSON list" in run(action="delegate", goal="g", criteria="{not json")
    assert "JSON list" in run(action="delegate", goal="g", criteria='{"a": 1}')
    assert "object or a string" in run(action="delegate", goal="g", criteria="[1, 2]")
    assert "too long" in run(action="delegate", goal="g", criteria="[" + "x" * 5000)
    assert "too long" in run(action="delegate", goal="g" * 3000)
    assert configured.list_runs() == [] and tasks.list_tasks() == []


def test_delegate_with_criteria_json_starts_and_warns_not_done(configured):
    out = run(action="delegate", goal="Write the out file", criteria=json.dumps(CRIT))
    assert "accepted and running" in out and "NOT done yet" in out and "COMPLETED" in out
    (g,) = configured.list_runs()
    assert g.status == "executing"


def test_delegate_blocked_reports_blocker(configured):
    out = run(action="delegate", goal="Write the out file", criteria=json.dumps(["it works"]))
    assert "BLOCKED" in out and "nothing was executed" in out.lower()


def test_status_report_list(configured):
    run(action="delegate", goal="Write the out file", criteria=json.dumps(CRIT))
    (g,) = configured.list_runs()
    st = run(action="status", id=g.id)
    assert "ATTEMPTED" in st and "[UNCHECKED] c1" in st and "do not claim completion" in st
    assert "# ATTEMPTED" in run(action="report", id=g.id)
    assert f"#{g.id} [ATTEMPTED]" in run(action="list")
    assert "No goal run #999" in run(action="status", id=999)
    assert "positive integer" in run(action="status", id="abc")
    assert "positive integer" in run(action="report", id=-3)
    assert "positive integer" in run(action="status", id=True)


def test_list_empty(configured):
    assert "No goals" in run(action="list")


def test_approval_levels_read_only_lvl1_delegate_lvl2():
    for a in ("status", "report", "list"):
        assert approval.classify("goal", {"action": a}).level == 1
    assert approval.classify("goal", {"action": "delegate"}).level == 2
    assert approval.classify("goal", {}).level == 2
    assert approval.classify("goal", {"action": "anything_else"}).level == 2


def test_delegate_reply_when_the_task_finished_before_delegate_returned():
    """A fast task can already be 'verifying' / 'completed' when delegate()
    returns; the owner must not be told the goal 'could not be started'."""
    from types import SimpleNamespace as NS
    import actions.goal as ga
    base = dict(id=7, task_ids=[3], criteria=[], feasibility=None, blockers=[],
                goal="g", results={})
    for status in ("verifying", "executing"):
        out = ga._do_delegate(NS(delegate=lambda g, c, s=status: NS(status=s, **base)), {"goal": "x y z"})
        assert "accepted and running" in out and "could not be started" not in out
    for status in ("completed", "partial", "cancelled"):
        run = NS(status=status, **base)
        out = ga._do_delegate(NS(delegate=lambda g, c, r=run: r), {"goal": "x y z"})
        assert "already finished" in out and "could not be started" not in out
