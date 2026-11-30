"""assess_feasibility: deterministic, no LLM."""
from __future__ import annotations

import pytest

from core.goals import GoalSpec, assess_feasibility, manual_spec, Criterion

pytestmark = pytest.mark.unit


def spec_ok():
    return GoalSpec("g", [Criterion("c1", "File /tmp/x exists on disk", "judged")])


def test_missing_tool_is_blocker():
    spec = spec_ok()
    f = assess_feasibility(spec, ["web_search"], steps=[
        {"id": 1, "verb": "write file", "tool": "file_controller", "args": {"action": "write"}}])
    assert not f.feasible and f.missing_tools == ["file_controller"]
    assert any("file_controller" in b for b in spec.blockers) and spec.feasibility is f


def test_lvl3_step_flagged_needs_approval_but_feasible():
    f = assess_feasibility(spec_ok(), ["shell", "web_search"], steps=[
        {"id": 1, "verb": "run script", "tool": "shell", "args": {}},
        {"id": 2, "verb": "look up", "tool": "web_search", "args": {}}])
    assert f.feasible
    assert [a["level"] for a in f.needs_approval] == [3]
    assert any("LVL3" in w for w in f.warnings)


def test_lvl3_by_action_key():
    f = assess_feasibility(spec_ok(), ["file_controller"], steps=[
        {"id": 1, "verb": "delete", "tool": "file_controller", "args": {"action": "delete"}}])
    assert f.needs_approval[0]["level"] == 3


def test_lvl2_is_warning_lvl1_silent():
    f = assess_feasibility(spec_ok(), ["crm", "web_search"], steps=[
        {"id": 1, "verb": "a", "tool": "crm", "args": {}}, {"id": 2, "verb": "b", "tool": "web_search"}])
    assert [a["level"] for a in f.needs_approval] == [2] and f.feasible


def test_missing_permissions_block():
    f = assess_feasibility(spec_ok(), [], required_permissions=["accessibility", "files"],
                           granted_permissions=["files"])
    assert f.missing_permissions == ["accessibility"] and not f.feasible


def test_no_criteria_is_a_blocker():
    f = assess_feasibility(manual_spec("g", []), [])
    assert not f.feasible and any("no acceptance criteria" in b for b in f.blockers)


def test_injected_classifier_and_no_llm():
    class C:
        level, reason = 3, "custom"
    f = assess_feasibility(spec_ok(), ["x"], steps=[{"tool": "x"}], classify=lambda t, a: C())
    assert f.needs_approval[0]["reason"] == "custom"


def test_classifier_error_warns_not_crashes():
    def boom(t, a):
        raise RuntimeError
    f = assess_feasibility(spec_ok(), ["x"], steps=[{"tool": "x", "verb": "v"}], classify=boom)
    assert f.feasible and f.warnings
