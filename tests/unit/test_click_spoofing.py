"""Phase 0 / C4 - HUD approval click-spoofing protection.

Proves both halves of the acceptance criterion:
  * a simulated, JARVIS-generated click/keystroke cannot authorize an action
  * a legitimate human answer through the HUD still works
Core checks run against the real core.confirm + core.input_guard + a real
sqlite ApprovalQueue. The banner tests drive the real ConfirmBanner widget
on Qt's offscreen platform with real (QTest) mouse events."""
from __future__ import annotations

import os
import subprocess
import threading
import time

import pytest

from core import confirm, input_guard
from core.approval_queue import ApprovalQueue

pytestmark = pytest.mark.unit


@pytest.fixture
def q(tmp_path):
    qq = ApprovalQueue(tmp_path / "a.sqlite")
    yield qq
    qq.close()


@pytest.fixture
def hud(q, tmp_path, monkeypatch):
    from core import policy
    monkeypatch.setattr(policy, "AUDIT_PATH", tmp_path / "audit.jsonl")
    shown, outcomes = [], []
    confirm.use_queue(q)
    confirm.bind(show=lambda title, detail, token="": shown.append((title, token)),
                 hide=lambda: None)
    confirm.add_outcome_listener(outcomes.append)
    input_guard.reset()
    yield type("H", (), {"shown": shown, "outcomes": outcomes})
    confirm.remove_outcome_listener(outcomes.append)
    confirm.bind(show=None, hide=None)
    confirm.use_queue(confirm._UNSET)
    confirm._pending = None
    input_guard.reset()


def _wait(pred, t=2.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


def _raise(ran, title="Delete file"):
    confirm.request("k", title, "detail", lambda: ran.append(1) or "done")
    return confirm.pending_token()


class FakePyAutoGUI:
    """Stands in for the pyautogui module (no OS events are ever posted)."""

    def __init__(self):
        self.posted = []

    def click(self, *a, **k):
        self.posted.append(("click", a))

    def press(self, *a, **k):
        self.posted.append(("press", a))

    def hotkey(self, *a, **k):
        self.posted.append(("hotkey", a))


# --------------------------------------------- simulated AI click is refused
def test_ai_click_on_confirm_is_blocked_before_it_is_posted(hud):
    gui = FakePyAutoGUI()
    input_guard.install_pyautogui_guard(gui)
    ran = []
    _raise(ran)
    with pytest.raises(input_guard.AutomationBlocked):
        gui.click(640, 400)                 # model aims at the CONFIRM button
    with pytest.raises(input_guard.AutomationBlocked):
        gui.press("enter")
    assert gui.posted == [] and ran == []
    assert confirm.pending_title() == "Delete file"     # still waiting for a human


def test_accept_right_after_automation_is_rejected_and_stays_pending(hud):
    gui = FakePyAutoGUI()
    input_guard.install_pyautogui_guard(gui)
    gui.click(10, 10)                       # automation ran just before ...
    ran = []
    tok = _raise(ran)                       # ... the banner appeared
    assert confirm.resolve(True, token=tok, provenance="unknown") is False
    assert ran == [] and confirm.pending_token() == tok
    assert hud.outcomes == []


def test_click_with_synthetic_native_provenance_is_rejected(hud):
    ran = []
    tok = _raise(ran)
    assert confirm.resolve(True, token=tok, provenance="synthetic") is False
    time.sleep(0.05)
    assert ran == [] and confirm.pending_token() == tok


def test_programmatic_accept_without_banner_token_is_rejected(hud):
    ran = []
    _raise(ran)
    assert confirm.resolve(True) is False            # no token: not from the banner
    assert confirm.resolve(True, "dashboard", token=confirm.pending_token()) is False
    assert confirm.resolve(True, "user", token=confirm.pending_token()) is False
    time.sleep(0.05)
    assert ran == []


def test_osascript_ui_scripting_is_fenced(hud):
    ran = []
    _raise(ran)
    script = 'tell application "System Events" to click button "CONFIRM" of window 1'
    with pytest.raises(input_guard.AutomationBlocked):
        input_guard._GuardedPopen(["osascript", "-e", script])   # refused before spawn
    assert input_guard._is_ui_scripting(["osascript", "-e", 'tell application "System Events" to keystroke return'])
    assert not input_guard._is_ui_scripting(["osascript", "-e", 'tell application "Google Chrome" to get URL of tab 1'])
    assert input_guard._is_ui_scripting(["cliclick", "c:100,100"])


def test_subprocess_guard_is_transparent_for_ordinary_commands(hud, monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", subprocess.Popen)   # restore after test
    input_guard.install_subprocess_guard()
    _raise([])                                                    # even while pending
    out = subprocess.run(["echo", "ok"], capture_output=True, text=True)
    assert out.stdout.strip() == "ok"


def test_source_pid_classification():
    assert input_guard.classify_source_pid(os.getpid()) == "synthetic"
    assert input_guard.classify_source_pid(4242, me=1, children={4242}) == "synthetic"
    assert input_guard.classify_source_pid(0, me=1, children=set()) == "native"
    assert input_guard.classify_source_pid(99, me=1, children={5}) == "native"


def test_stale_banner_answer_cannot_approve_a_newer_request(hud):
    ran_a, ran_b = [], []
    tok_a = _raise(ran_a, "Delete A")
    _raise(ran_b, "Delete B")                         # A superseded by B
    assert confirm.resolve(True, token=tok_a, provenance="native") is False
    assert confirm.resolve(False, token=tok_a) is False  # stale cancel ignored too
    time.sleep(0.05)
    assert ran_a == ran_b == [] and confirm.pending_title() == "Delete B"


def test_automation_span_blocks_accept_until_quiet(hud, monkeypatch):
    ran = []
    tok = _raise(ran)
    with input_guard._lock:
        input_guard._active += 1                      # automation mid-flight
    try:
        assert confirm.resolve(True, token=tok, provenance="native") is False
    finally:
        with input_guard._lock:
            input_guard._active -= 1
    assert ran == []


def test_rejections_are_audited(hud):
    from core import policy
    _raise([])
    confirm.resolve(True, token=confirm.pending_token(), provenance="synthetic")
    raw = policy.AUDIT_PATH.read_text()
    assert '"approval_rejected"' in raw and "generated by JARVIS" in raw


# ---------------------------------------------- legitimate human still works
def test_human_accept_runs_the_action_once_and_records_hud(hud, q):
    ran = []
    tok = _raise(ran)
    aid = confirm.pending_approval_id()
    assert confirm.resolve(True, "hud", token=tok, provenance="native") is True
    assert _wait(lambda: ran == [1])
    row = q.get(aid)
    assert row["approver"] == "hud" and row["status"] == "consumed"
    assert confirm.resolve(True, "hud", token=tok, provenance="native") is False   # single use
    time.sleep(0.05)
    assert ran == [1]


def test_human_accept_works_after_quiet_window(hud, monkeypatch):
    gui = FakePyAutoGUI()
    input_guard.install_pyautogui_guard(gui)
    gui.click(1, 1)
    ran = []
    tok = _raise(ran)
    assert confirm.resolve(True, token=tok, provenance="native") is False
    monkeypatch.setattr(input_guard, "QUIET_SECONDS", 0.0)       # time has passed
    assert confirm.resolve(True, token=tok, provenance="native") is True
    assert _wait(lambda: ran == [1])


def test_human_cancel_always_works(hud):
    ran = []
    tok = _raise(ran)
    assert confirm.resolve(False, token=tok) is True
    assert _wait(lambda: [o["status"] for o in hud.outcomes] == ["denied"]) and ran == []


def test_automation_resumes_after_answer(hud):
    gui = FakePyAutoGUI()
    input_guard.install_pyautogui_guard(gui)
    tok = _raise([])
    confirm.resolve(False, token=tok)
    gui.click(5, 5)                                    # nothing pending any more
    assert gui.posted == [("click", (5, 5))]


def test_banner_receives_its_request_token(hud):
    _raise([])
    assert hud.shown[-1][1] == confirm.pending_token() != ""


def test_real_pyautogui_functions_are_wrapped_without_posting():
    pg = pytest.importorskip("pyautogui")
    input_guard.install_pyautogui_guard(pg)
    for name in ("click", "press", "hotkey", "write", "moveTo"):
        assert hasattr(getattr(pg, name), "__wrapped__"), name


# ------------------------------------------------ the real HUD banner widget
@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PyQt6.QtWidgets")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app


def _banner(qapp, token="tok123"):
    import ui
    b = ui.ConfirmBanner("Delete file", "detail", token=token)
    b.show()
    got = []
    b.answered.connect(lambda acc, tok, prov: got.append((acc, tok, prov)))
    return b, got


def test_banner_confirm_is_inert_during_arm_delay(qapp):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    b, got = _banner(qapp)
    QTest.mouseClick(b._yes, Qt.MouseButton.LeftButton)     # instant click
    assert got == [] and not b._yes.isEnabled()
    QTest.qWait(b.ARM_DELAY_MS + 150)
    assert b._yes.isEnabled()
    QTest.mouseClick(b._yes, Qt.MouseButton.LeftButton)
    assert got and got[0][0] is True and got[0][1] == "tok123"
    assert got[0][2] in ("native", "unknown")               # offscreen: no NSEvent


def test_banner_cancel_works_immediately_and_carries_token(qapp):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    b, got = _banner(qapp, "t2")
    QTest.mouseClick(b._no, Qt.MouseButton.LeftButton)
    assert got and got[0][:2] == (False, "t2")


def test_end_to_end_banner_click_through_confirm(qapp, hud):
    """Human path through the real widget into core.confirm."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    ran = []
    tok = _raise(ran)
    b, got = _banner(qapp, tok)
    b.answered.connect(lambda acc, t, prov: confirm.resolve(acc, "hud", token=t, provenance=prov))
    QTest.qWait(b.ARM_DELAY_MS + 150)
    QTest.mouseClick(b._yes, Qt.MouseButton.LeftButton)
    assert _wait(lambda: ran == [1])


def test_end_to_end_ai_click_through_banner_is_rejected(qapp, hud, monkeypatch):
    """Same widget, but the click is JARVIS's own: provenance says synthetic."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    monkeypatch.setattr(input_guard, "native_event_provenance", lambda: "synthetic")
    ran = []
    tok = _raise(ran)
    b, got = _banner(qapp, tok)
    b.answered.connect(lambda acc, t, prov: confirm.resolve(acc, "hud", token=t, provenance=prov))
    QTest.qWait(b.ARM_DELAY_MS + 150)
    QTest.mouseClick(b._yes, Qt.MouseButton.LeftButton)
    time.sleep(0.1)
    assert ran == [] and confirm.pending_token() == tok
