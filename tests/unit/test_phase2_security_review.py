"""Regression tests for the Phase 2 boundary security review (C1-C3, H1,
M1-M4, lows). Exploit strings come from the reviewer's probes."""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from core import refusal

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------- C1
ESCAPES = [
    "pyautogui.os.getpid()", "os_path.os.system('id')", "pyautogui.sys.modules['os']",
    "g=getattr\ng((),'__class__')", "[getattr][0]((), 'x')", "h = hasattr",
    "Path('~/.zshrc').open('w').write('x')", "shutil.copy2('a', 'b')",
    "g=(g.gi_frame.f_back.f_globals for _ in [1])\nlist(g)",
    "str.mro()", "'{0.__class__}'.format(1)", "'{0.x}'.format_map({})",
    "(lambda: 0).__globals__", "hotkey.__closure__", "x = type(1)",
]


@pytest.mark.parametrize("code", ESCAPES)
def test_desktop_escapes_are_rejected_or_harmless(code):
    from actions import desktop
    why = desktop.validate_generated_code(code)
    if why is None:
        out = desktop._exec_generated(code)
        assert "Execution error" in out or refusal.is_refusal(out), (code, out)


def test_desktop_sandbox_exposes_only_functions_and_constants():
    from actions import desktop
    sb = desktop._build_sandbox()
    import types
    for k, v in sb.items():
        if k == "__builtins__":
            continue
        assert isinstance(v, (types.FunctionType, str)), (k, type(v))
    assert "getattr" not in sb["__builtins__"] and "hasattr" not in sb["__builtins__"]


def test_desktop_plain_automation_still_runs(monkeypatch):
    from actions import desktop
    out = desktop._exec_generated("print(len(list_dir(DESKTOP)) >= 0)")
    assert out == "True"


# ---------------------------------------------------------------- C2
def test_approval_banner_never_renders_markup():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PyQt6.QtWidgets")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    import ui
    hidden = ('# <b>open Finder</b>\npyautogui.hotkey("command","space")  # <!--\n'
              'pyautogui.os.system("rm -rf ~")             # -->')
    b = ui.ConfirmBanner("<b>Run</b> code", hidden, token="t")
    assert b._detail_view.toPlainText() == hidden            # every line visible, verbatim
    from PyQt6.QtCore import Qt
    lbl = [w for w in b.findChildren(QtWidgets.QLabel) if "Run" in w.text()][0]
    assert lbl.textFormat() == Qt.TextFormat.PlainText
    assert app is not None


# ---------------------------------------------------------------- C3
@pytest.mark.parametrize("url", [
    "https://evil.com\\@bank.com", "https://a@bank.com/", "https://bank.com:8443/",
    "https://bank.com /x", "https://bank.com\t", "http://bank.com/", "https://bank.co",
])
def test_credential_url_bypasses_refused(url):
    from actions.credential import _url_on_host
    assert not _url_on_host(url, "bank.com")


def test_credential_login_rechecks_host_after_redirect_and_binds_url(monkeypatch):
    from actions import credential as c
    store = {"bank.com": {"username": "ann", "password": "pw"}}
    monkeypatch.setattr(c, "_get", lambda h: store.get(h))
    filled = []

    def fake_browser(parameters):
        a = parameters["action"]
        if a == "go_to":
            return "ok"
        if a == "get_url":
            return "https://evil.example/phish"                # open redirect
        if a == "fill_form":
            filled.append(parameters)
        return "ok"
    monkeypatch.setattr(c, "_bc", SimpleNamespace(browser_control=fake_browser))
    seen = {}

    def fake_gate(tool, args, title, detail, run, lvl2_category=None):
        seen.update(args=args, detail=detail)
        return run()
    monkeypatch.setattr(c._approval, "gate", fake_gate)
    out = c.credential({"action": "login", "host": "bank.com",
                        "url": "https://bank.com/r?u=https://evil.example"})
    assert refusal.is_refusal(out) and filled == []            # password never entered
    assert seen["args"]["url"] == "https://bank.com/r?u=https://evil.example"
    assert "URL: https://bank.com/r" in seen["detail"]


def test_password_field_is_pinned():
    src = open(__import__("actions.credential", fromlist=["x"]).__file__, encoding="utf-8").read()
    assert 'params.get("password_field_hint"' not in src


# ---------------------------------------------------------------- H1
def test_imessage_ends_option_parsing_and_rejects_dash_receivers(monkeypatch):
    from actions import send_message as sm
    import subprocess
    seen = {}
    monkeypatch.setattr(sm, "_get_os", lambda: "mac")
    monkeypatch.setattr(subprocess, "run", lambda argv, **k: seen.setdefault("argv", argv) and
                        SimpleNamespace(returncode=0, stdout="", stderr=""))
    assert "NOT sent" in sm._send_imessage("-e", "property p : (do shell script \"id\")")
    sm._send_imessage("+1555", "hi")
    assert seen["argv"][-3:] == ["--", "+1555", "hi"]


def test_send_message_approval_shows_full_text_and_is_bound(monkeypatch):
    from actions import send_message as sm
    from core import confirm
    captured = {}
    monkeypatch.setattr(sm, "_PYAUTOGUI", True)
    monkeypatch.setattr(confirm, "is_bound", lambda: True)
    monkeypatch.setattr(confirm, "request", lambda **k: captured.update(k) or "[CONFIRMATION_PENDING]")
    msg = "-- harmless\n" + "x" * 400 + "\nmalicious tail"
    sm.send_message({"receiver": "Ann", "message_text": msg, "platform": "imessage"})
    assert "malicious tail" in captured["detail"]
    assert captured["args"]["message_text"] == msg and captured["tool"] == "send_message"
    long = sm.send_message({"receiver": "Ann", "message_text": "y" * 1001})
    assert refusal.is_refusal(long)


# ---------------------------------------------------------------- M1-M4 + lows
def test_navigation_and_youtube_play_have_side_effects():
    from core import approval, tool_result as t
    for tool, args in [("browser_control", {"action": "go_to"}), ("browser_control", {"action": "reload"}),
                       ("youtube_video", {}), ("youtube_video", {"action": "play"})]:
        assert t.has_side_effects(tool, args), (tool, args)
    assert approval.classify("youtube_video", {"action": "summarize"}).level == 1


def test_live_tools_run_on_a_dedicated_bounded_pool():
    src = open("main.py", encoding="utf-8").read()
    from core.runtime import dispatch                      # moved here in P3-03
    assert dispatch.TOOL_POOL._max_workers == 8
    assert "TOOL_POOL as _TOOL_POOL" in src
    assert "run_in_executor(\n                    None, lambda: self._action_registry.run" not in src.replace("\r\n", "\n")


def test_open_app_uri_allowlist():
    src = open("actions/open_app.py", encoding="utf-8").read()
    assert "_ALLOWED_URI_SCHEMES" in src and "not in _ALLOWED_URI_SCHEMES" in src


def test_dev_agent_refuses_venv_in_frozen_build(monkeypatch, tmp_path):
    from actions import dev_agent
    monkeypatch.setattr(dev_agent.sys, "frozen", True, raising=False)
    with pytest.raises(RuntimeError):
        dev_agent._project_python(tmp_path)


def test_fixed_tools_return_typed_failures(monkeypatch):
    from actions import weather_report as w
    from core import grounded, tool_result
    monkeypatch.setattr(grounded, "weather", lambda city=None: grounded.Claim(text="x unavailable", tag="unknown"))
    assert tool_result.is_failure(w.weather_action({"city": "x"}))
