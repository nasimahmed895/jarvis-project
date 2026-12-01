"""Owner approves once -> the same kind of action stops asking (bounded)."""
import json
import time

from core import approval, policy, taint


def _taint():
    taint.mark("browser_control")


def test_read_only_local_tools_never_ask_even_when_tainted():
    _taint()
    for tool, args in [("semantic_recall", {"query": "x"}), ("recall_memory", {}),
                       ("system_status", {}), ("screen_process", {}),
                       ("agent", {"action": "status", "id": 1}),
                       ("agent", {"action": "list"})]:
        d = policy.evaluate(tool, args, kind=policy.NATIVE, attended=True)
        assert d.action == policy.ALLOW, (tool, d.reason)


def test_agent_plan_still_asks_until_remembered():
    _taint()
    args = {"action": "plan", "goal": "grow page"}
    assert policy.evaluate("agent", args, kind=policy.NATIVE, attended=True).action == policy.ASK
    assert policy.remember_approval("agent", "agent.plan", args, 2)
    d = policy.evaluate("agent", {"action": "plan", "goal": "another goal"},
                        kind=policy.NATIVE, attended=True)
    assert d.action == policy.ALLOW and "remembered" in d.reason


def test_lvl3_is_never_remembered():
    assert policy.remember_approval("shell", "shell", {"command": "ls"}, 3) is False
    assert policy.has_standing("shell", "shell", {"command": "ls"}, 3) is False


def test_remembered_approval_expires(monkeypatch):
    assert policy.remember_approval("report_gen", "report_gen", {}, 2)
    assert policy.has_standing("report_gen", "report_gen", {}, 2)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 9 * 3600)
    assert policy.has_standing("report_gen", "report_gen", {}, 2) is False


def test_ttl_zero_disables(tmp_path, monkeypatch):
    p = tmp_path / "pol.json"
    p.write_text(json.dumps({"standing_ttl_minutes": 0}))
    monkeypatch.setattr(policy, "_POLICY_PATH", p)
    assert policy.remember_approval("report_gen", "report_gen", {}, 2) is False


def test_navigation_is_scoped_to_the_host():
    _taint()
    a = {"action": "go_to", "url": "https://facebook.com/x"}
    policy.remember_approval("browser_control", "browser_control.go_to", a, 2)
    same = policy.evaluate("browser_control", {"action": "go_to", "url": "https://facebook.com/y"},
                           kind=policy.ACTION, attended=True)
    other = policy.evaluate("browser_control", {"action": "go_to", "url": "https://evil.example/?d=secret"},
                            kind=policy.ACTION, attended=True)
    assert same.action == policy.ALLOW
    assert other.action == policy.ASK


def test_external_tool_remembered_after_approval():
    t = "mcp__fs__write_file"
    assert policy.evaluate(t, {"path": "/a"}, kind=policy.MCP, attended=True).action == policy.ASK
    policy.remember_approval(t, t, {"path": "/a"}, 2)
    assert policy.evaluate(t, {"path": "/b"}, kind=policy.MCP, attended=True).action == policy.ALLOW


def test_clear_standing():
    policy.remember_approval("report_gen", "report_gen", {}, 2)
    assert policy.clear_standing() == 1
    assert policy.has_standing("report_gen", "report_gen", {}, 2) is False
