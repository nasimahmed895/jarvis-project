"""Phase 1 / P1.6 - the emergency stop halts every source of action."""
from __future__ import annotations

import pytest

from core import confirm, killswitch, policy, refusal

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def ks(tmp_path, monkeypatch):
    monkeypatch.setattr(killswitch, "_FLAG_PATH", tmp_path / "ks.flag", raising=False)
    monkeypatch.setattr(policy, "AUDIT_PATH", tmp_path / "audit.jsonl")
    killswitch.reset()
    yield
    killswitch.reset()
    confirm.bind(show=None, hide=None)
    confirm._pending = None


def test_policy_denies_every_changing_action_but_keeps_read_only():
    killswitch.trigger("t")
    for tool, args, kind in [("file_controller", {"action": "write"}, "action"),
                             ("shell", {"command": "ls"}, "action"),
                             ("mcp__x__y", {}, "mcp"),
                             ("schedule", {"action": "add"}, "action")]:
        ok, text = policy.authorize(tool, args, kind=kind, source="test")
        assert ok is False and refusal.is_refusal(text) and "emergency stop" in text
    assert policy.authorize("web_search", {"query": "x"}, kind="action", source="test") == (True, None)
    killswitch.reset()
    assert policy.authorize("file_controller", {"action": "write"}, kind="action", source="t")[0]


def test_hud_accept_rejected_while_stopped():
    ran = []
    confirm.bind(show=lambda *a, **k: None, hide=lambda: None)
    confirm.request("k", "Delete", "", lambda: ran.append(1) or "x")
    tok = confirm.pending_token()
    killswitch.trigger("t")
    # Arming the stop clears the banner (fail closed, so no dead CONFIRM button
    # is left on screen); a late accept for it can never run anything.
    assert confirm.pending_token() == ""
    assert confirm.resolve(True, token=tok, provenance="native") is False
    assert ran == []


def test_dashboard_can_trigger_but_never_reset():
    dash = pytest.importorskip("dashboard.server")
    from fastapi.testclient import TestClient
    s = dash.DashboardServer()
    c = TestClient(s.app)
    key = s.new_key()
    tok = c.post("/login", json={"pin": key}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert c.post("/api/killswitch", json={"action": "trigger"}).status_code == 401
    assert c.post("/api/killswitch", headers=h, json={"action": "trigger"}).json()["active"] is True
    assert killswitch.is_active()
    assert c.post("/api/killswitch", headers=h, json={"action": "reset"}).status_code == 403
    assert killswitch.is_active()


def test_hud_has_stop_button_and_reset_needs_a_dialog():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "ui.py").read_text(encoding="utf-8")
    i = src.index("def _toggle_killswitch")
    body = src[i:i + 1500]
    assert "killswitch.trigger(\"HUD\")" in body and "QMessageBox.question" in body
    assert 'QKeySequence("Ctrl+Shift+K")' in src
