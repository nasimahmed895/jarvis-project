"""Phase 4 / P4-01, P4-02, P4-03 - roles are enforced by the central policy
from the task record (never from model claims); modes narrow the live
conversation; role/mode changes need the owner."""
from __future__ import annotations

import pytest

from core import confirm, modes, policy, refusal, roles, tasks

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    tasks.connect(tmp_path / "tasks.sqlite")
    roles.connect(tmp_path / "roles.sqlite")
    monkeypatch.setattr(policy, "AUDIT_PATH", tmp_path / "audit.jsonl")
    monkeypatch.setattr(policy, "_POLICY_PATH", tmp_path / "p.json")
    monkeypatch.setattr(modes, "STATE_PATH", tmp_path / "mode.json")
    confirm.bind(show=None, hide=None)
    yield


# ------------------------------------------------------------------ roles
def test_builtin_roles_are_complete_and_never_hold_autonomy_tools():
    ids = {r.id for r in roles.list_roles()}
    assert {"business_manager", "research_analyst", "project_manager", "finance_analyst",
            "operations_assistant", "marketing_analyst", "report_generator"} <= ids
    for r in roles.BUILTIN.values():
        assert r.responsibilities and r.allowed_tools and r.output_schema and r.max_steps > 0
        assert not {t.split(".")[0] for t in r.allowed_tools} & roles.NEVER_ALLOWED
        for t in ("goal", "schedule", "team", "shell", "mcp__x__y"):
            assert not r.allows(t, t)


def test_custom_role_validation():
    with pytest.raises(ValueError):
        roles.validate_spec({"id": "x", "allowed_tools": ["todo"]})          # bad id
    with pytest.raises(ValueError):
        roles.validate_spec({"id": "sneaky", "allowed_tools": ["shell"]})
    with pytest.raises(ValueError):
        roles.validate_spec({"id": "sneaky2", "allowed_tools": ["team.delegate"]})
    with pytest.raises(ValueError):
        roles.validate_spec({"id": "business_manager", "allowed_tools": ["todo"]})
    r = roles.save_custom({"id": "notes_keeper", "allowed_tools": ["todo"], "max_level": 2})
    assert roles.get("notes_keeper") == r and not r.builtin


def test_role_denies_tools_outside_allowlist_and_above_level():
    fa = roles.get("finance_analyst")
    with roles.role_scope(fa):
        assert policy.evaluate("finance", {"action": "monthly_summary"}, kind="action",
                               attended=False).action == policy.ALLOW
        for tool, args in [("finance", {"action": "pay_bill"}), ("finance", {"action": "add_expense"}),
                           ("send_message", {}), ("file_controller", {"action": "write"})]:
            d = policy.evaluate(tool, args, kind="action", attended=False)
            assert d.action == policy.DENY and "finance_analyst" in d.reason, (tool, args)


def test_role_comes_from_the_task_record_and_cannot_be_changed():
    with roles.assign_on_create("research_analyst"):
        tid = tasks.create_task("research x")
    assert tasks.role_of(tid) == "research_analyst"
    tasks.set_role(tid, "business_manager")                  # an attempt to widen it
    assert tasks.role_of(tid) == "research_analyst"
    sid = tasks.add_step(tid, 1, "write", "file_controller", {"action": "write"}, [])
    with confirm.step_scope(sid):                            # worker context, no role_scope
        assert policy.evaluate("file_controller", {"action": "write"}, kind="action").action == policy.DENY
        assert policy.evaluate("web_search", {}, kind="action").action == policy.ALLOW


def test_unknown_role_on_a_task_fails_closed():
    with roles.assign_on_create("ghost_role"):
        tid = tasks.create_task("x")
    sid = tasks.add_step(tid, 1, "v", "web_search", {}, [])
    with confirm.step_scope(sid):
        assert policy.evaluate("web_search", {}, kind="action").action == policy.DENY


def test_role_filters_the_planner_view():
    decls = [{"name": n} for n in ("web_search", "shell", "finance", "goal", "todo")]
    names = [d["name"] for d in roles.filter_declarations(roles.get("research_analyst"), decls)]
    assert names == ["web_search"]
    names = [d["name"] for d in roles.filter_declarations(roles.get("finance_analyst"), decls)]
    assert names == ["finance"]


def test_role_tool_create_needs_owner_approval():
    from actions import role as role_tool
    out = role_tool.role({"action": "create", "spec": '{"id": "helper_one", "allowed_tools": ["todo"]}'})
    assert refusal.is_refusal(out)                           # no HUD: nothing created
    assert roles.get("helper_one") is None
    assert "Built-in" in role_tool.role({"action": "delete", "id": "business_manager"})


# ------------------------------------------------------------------ modes
def test_default_mode_is_personal_and_unchanged():
    assert modes.current().id == "personal"
    assert policy.evaluate("shell", {"command": "ls"}, kind="action", attended=True).action == policy.DELEGATE


def test_mode_narrows_the_live_conversation():
    modes.set_mode("research")
    d = policy.evaluate("shell", {"command": "ls"}, kind="action", attended=True)
    assert d.action == policy.DENY and "research mode" in d.reason
    assert policy.evaluate("web_search", {}, kind="action", attended=True).action == policy.ALLOW
    assert policy.evaluate("save_memory", {}, kind="native", attended=True).action != policy.DENY
    decls = [{"name": n} for n in ("shell", "web_search", "save_memory")]
    assert [d["name"] for d in modes.filter_declarations(decls)] == ["web_search", "save_memory"]


def test_mode_switch_needs_owner_approval():
    from actions import mode as mode_tool
    assert refusal.is_refusal(mode_tool.mode({"action": "set", "mode": "business"}))
    assert modes.current().id == "personal"
    assert "personal" in mode_tool.mode({"action": "get"})


def test_unattended_work_cannot_touch_roles_modes_or_team():
    for tool, args in [("team", {"action": "delegate"}), ("team", {"action": "tree_create"}),
                       ("role", {"action": "create"}), ("mode", {"action": "set"})]:
        assert policy.evaluate(tool, args, kind="action", attended=False).action == policy.DENY


# ----------------------------------------------------- Phase 4 review fixes
def test_every_role_tool_fits_the_role_level():
    from core import approval
    for r in roles.BUILTIN.values():
        for t in r.allowed_tools:
            tool, _, action = t.partition(".")
            lvl = approval.classify(tool, {"action": action} if action else {}).level
            assert lvl <= r.max_level, (r.id, t, lvl)


def test_delegated_work_keeps_the_owner_mode():
    modes.set_mode("research")
    tid = tasks.create_task("delegated from research mode")   # e.g. via agent/goal/team
    assert tasks.mode_of(tid) == "research"
    sid = tasks.add_step(tid, 1, "shell", "shell", {"command": "ls"}, [])
    with confirm.step_scope(sid):
        d = policy.evaluate("shell", {"command": "ls"}, kind="action")
        assert d.action == policy.DENY and "research mode" in d.reason


def test_role_lookup_failure_fails_closed(monkeypatch):
    monkeypatch.setattr(tasks, "role_of", lambda tid: (_ for _ in ()).throw(RuntimeError("db")))
    assert roles.role_for_task(5) is roles.DENY_ALL


def test_creating_an_existing_custom_role_is_refused():
    roles.save_custom({"id": "clerk_one", "allowed_tools": ["todo"]})
    with pytest.raises(ValueError):
        roles.save_custom({"id": "clerk_one", "allowed_tools": ["todo", "crm"]})
