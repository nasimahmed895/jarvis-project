"""Owner approves once -> the same kind of action stops asking (bounded,
scoped, and never for the dangerous cases the security review listed)."""
import json
import time

from core import approval, killswitch, policy, taint


def _taint():
    taint.mark("browser_control")


def _ev(tool, args, kind=policy.NATIVE, attended=True):
    return policy.evaluate(tool, args, kind=kind, attended=attended)


def test_read_only_local_tools_never_ask_even_when_tainted():
    _taint()
    for tool, args in [("semantic_recall", {"query": "x"}), ("recall_memory", {}),
                       ("system_status", {}), ("screen_process", {}),
                       ("agent", {"action": "status", "id": 1}),
                       ("agent", {"action": "list"})]:
        d = _ev(tool, args)
        assert d.action == policy.ALLOW, (tool, d.reason)


def test_agent_plan_asks_until_remembered():
    _taint()
    args = {"action": "plan", "goal": "grow page"}
    assert _ev("agent", args).action == policy.ASK
    assert policy.remember_approval(policy._standing_scope("agent", "agent.plan", args), 2)
    d = _ev("agent", {"action": "plan", "goal": "another goal"})
    assert d.action == policy.ALLOW and "remembered" in d.reason


def test_lvl3_is_never_remembered():
    assert policy.remember_approval("shell", 3) is False
    assert policy.has_standing("shell", 3) is False


def test_remembered_approval_expires(monkeypatch):
    assert policy.remember_approval("report_gen", 2)
    assert policy.has_standing("report_gen", 2)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 9 * 3600)
    assert policy.has_standing("report_gen", 2) is False


def test_ttl_zero_disables(tmp_path, monkeypatch):
    p = tmp_path / "pol.json"
    p.write_text(json.dumps({"standing_ttl_minutes": 0}))
    monkeypatch.setattr(policy, "_POLICY_PATH", p)
    assert policy.remember_approval("report_gen", 2) is False


def test_navigation_is_scoped_to_the_host():
    _taint()
    a = {"action": "go_to", "url": "https://facebook.com/x"}
    policy.remember_approval(policy._standing_scope("browser_control", "browser_control.go_to", a), 2)
    same = _ev("browser_control", {"action": "go_to", "url": "https://facebook.com/y"}, policy.ACTION)
    other = _ev("browser_control", {"action": "go_to", "url": "https://evil.example/?d=s"}, policy.ACTION)
    assert same.action == policy.ALLOW and other.action == policy.ASK


def test_external_tools_are_never_remembered():
    t = "mcp__mail__send_email"
    assert policy._standing_scope(t, t, {"to": "x"}, policy.MCP) is None
    assert _ev(t, {"to": "a"}, policy.MCP).action == policy.ASK


def test_clear_standing():
    policy.remember_approval("report_gen", 2)
    assert policy.clear_standing() == 1
    assert policy.has_standing("report_gen", 2) is False


def test_browser_interactions_share_one_approval_per_real_site(monkeypatch):
    monkeypatch.setattr(policy, "_active_browser_host", lambda: "www.facebook.com")
    _taint()
    click = {"action": "smart_click", "description": "Create post"}
    assert _ev("browser_control", click, policy.ACTION).action == policy.ASK
    policy.remember_approval(policy._standing_scope("browser_control", "browser_control.smart_click", click), 2)
    for a in ({"action": "smart_type", "text": "hi"}, {"action": "click", "text": "Post"},
              {"action": "scroll"}):
        assert _ev("browser_control", a, policy.ACTION).action == policy.ALLOW, a
    monkeypatch.setattr(policy, "_active_browser_host", lambda: "bank.example.com")
    assert _ev("browser_control", {"action": "smart_type", "text": "x"}, policy.ACTION).action == policy.ASK


def test_os_input_verbs_are_never_covered(monkeypatch):
    """Review H1: keystroke/shortcut/coord_click/press post real OS input."""
    monkeypatch.setattr(policy, "_active_browser_host", lambda: "www.facebook.com")
    _taint()
    policy.remember_approval("browser_control.interact@www.facebook.com", 2)
    for act in ("keystroke", "shortcut", "coord_click", "press"):
        assert policy._standing_scope("browser_control", f"browser_control.{act}",
                                      {"action": act}) is None, act


def test_model_supplied_url_cannot_borrow_another_sites_approval(monkeypatch):
    """Review H2: the host comes from the real tab, never from args."""
    monkeypatch.setattr(policy, "_active_browser_host", lambda: "evil.example")
    policy.remember_approval("browser_control.interact@www.facebook.com", 2)
    _taint()
    d = _ev("browser_control", {"action": "type", "text": "x", "url": "https://www.facebook.com"},
            policy.ACTION)
    assert d.action == policy.ASK


def test_unreadable_host_never_matches(monkeypatch):
    monkeypatch.setattr(policy, "_active_browser_host", lambda: "")
    assert policy._standing_scope("browser_control", "browser_control.click", {"action": "click"}) is None


def test_unattended_steps_never_use_remembered_approval():
    """Review M5."""
    _taint()
    policy.remember_approval("report_gen", 2)
    assert _ev("report_gen", {}, attended=False).action == policy.ASK


def test_file_writes_are_never_remembered():
    assert policy._standing_scope("file_controller", "file_controller.write",
                                  {"action": "write", "path": "~/.zshrc"}) is None


def test_emergency_stop_wipes_remembered_approvals():
    policy.remember_approval("report_gen", 2)
    killswitch.trigger("test")
    try:
        assert policy.has_standing("report_gen", 2) is False
        assert policy._standing_load() == {}
    finally:
        killswitch.reset()


def test_scope_is_fixed_before_the_hud_is_shown(monkeypatch):
    """Review M3: a redirect during the approved click must not move the
    remembered approval to a site the owner never saw."""
    from core import confirm
    tab = {"host": "www.facebook.com"}
    monkeypatch.setattr(policy, "_active_browser_host", lambda: tab["host"])
    _taint()
    shown = []
    confirm.bind(lambda t, d, token="": shown.append(d), lambda: None)

    def approved_click(g, a):
        tab["host"] = "evil.example"          # the click redirected the tab
        return "Clicked"
    try:
        ok, text = policy.authorize("browser_control", {"action": "click", "text": "Go"},
                                    kind=policy.ACTION, source="live",
                                    run_approved=approved_click)
        assert not ok and "facebook.com" in shown[-1]
        confirm.resolve(True, "hud", token=confirm.pending_token(), provenance="native")
        for _ in range(50):
            if policy._standing_load():
                break
            time.sleep(0.02)
        assert "browser_control.interact@www.facebook.com" in policy._standing_load()
        assert not any("evil" in k for k in policy._standing_load())
    finally:
        confirm.bind(None, None)
