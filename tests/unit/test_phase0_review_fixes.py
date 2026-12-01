"""Regression tests for findings of the independent Phase 0 security and
code reviews (see docs/JARVIS_SECURITY_AUDIT.md)."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from core import approval, input_guard, policy
from core.approval_queue import ApprovalQueue

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]


# CRITICAL: AppleScript injection -> arbitrary shell, ungated
def test_focus_window_title_is_argv_data_not_script(monkeypatch):
    from actions import computer_control as cc
    seen = []
    monkeypatch.setattr(cc.subprocess, "run", lambda argv, **k: seen.append(argv))
    monkeypatch.setattr(cc.time, "sleep", lambda s: None)
    evil = 'x") to true\ndo shell script "touch /tmp/pwned"\n--'
    try:
        cc._focus_window(evil)
    except TypeError:
        pytest.skip("signature differs")
    mac = [a for a in seen if a and a[0] == "osascript"]
    if not mac:
        pytest.skip("not the mac branch on this host")
    argv = mac[0]
    assert argv[-1] == evil                                   # passed as data
    assert all(evil not in part for part in argv[:-1])        # never in script source


def test_no_model_text_spliced_into_system_events_scripts():
    src = (ROOT / "actions" / "computer_control.py").read_text(encoding="utf-8")
    assert 'contains "{title}"' not in src
    src = (ROOT / "actions" / "desktop.py").read_text(encoding="utf-8")
    assert 'POSIX file "{path}"' not in src


# HIGH: verb-param classification bypass
def test_classifier_uses_only_the_action_param_the_handler_reads():
    c = approval.classify("game_updater", {"mode": "list", "shutdown_when_done": "true"})
    assert c.level == 3                                       # handler defaults to update
    assert approval.classify("game_updater", {"action": "list"}).level == 1
    assert approval.classify("computer_settings", {"action": "Shut-Down"}).key == "computer_settings.shut_down"
    assert approval.classify("payment", {"verb": "list"}).level == 3


# HIGH: no-prompt writes to auto-executed locations
@pytest.mark.parametrize("rel", [
    "Library/LaunchAgents/com.evil.plist", ".zshrc", ".bash_profile",
    "Library/Python/3.14/lib/python/site-packages/evil.pth",
    "proj/.claude/settings.json", "proj/.git/hooks/pre-commit", "x/sitecustomize.py",
])
def test_auto_executed_paths_are_protected(rel):
    from actions.file_controller import _is_protected_path
    assert _is_protected_path((Path.home() / rel).resolve())


def test_ordinary_documents_are_still_writable():
    from actions.file_controller import _is_protected_path
    assert not _is_protected_path((Path.home() / "Documents" / "notes.txt").resolve())


def test_code_helper_refuses_protected_output_path():
    from actions import code_helper
    with pytest.raises(PermissionError):
        code_helper._resolve_save_path(str(Path.home() / ".zshrc"), "bash")
    assert code_helper._resolve_save_path("x.py", "python").name == "x.py"


# MEDIUM: osascript variants and delayed UI-scripting children
@pytest.mark.parametrize("argv", [
    ["osascript", "/tmp/a.scpt"], ["osascript", "-"],
    ["osascript", "-l", "JavaScript", "-e", "x"],
    ["/usr/bin/osascript", "-e", 'tell application id "com.apple.systemevents" to x'],
    ["sh", "-c", "sleep 5; osascript -e 'tell application \"System Events\" to click'"],
])
def test_osascript_variants_count_as_ui_scripting(argv):
    assert input_guard._is_ui_scripting(argv)


def test_browser_execute_javascript_is_not_ui_scripting():
    """Chrome's in-page JS cannot post OS input; it must not block approvals."""
    assert not input_guard._is_ui_scripting(
        ["osascript", "-e", 'tell application "Google Chrome" to execute active tab of '
                            'front window javascript "document.title"'])


@pytest.mark.parametrize("body", [
    'run script "ObjC.import(\'CoreGraphics\')" in "JavaScript"',
    "ObjC.import('CoreGraphics'); $.CGEventPost(0, e)",
    'do shell script "cliclick c:100,100"',
    'load script file "x.scpt"',
])
def test_jxa_smuggled_through_e_is_still_ui_scripting(body):
    assert input_guard._is_ui_scripting(["osascript", "-e", body])


def test_plain_app_osascript_is_not_ui_scripting():
    assert not input_guard._is_ui_scripting(
        ["osascript", "-e", 'tell application "Google Chrome" to get URL of active tab of front window'])


def test_running_ui_child_blocks_accept_and_exit_stamps_quiet(monkeypatch):
    input_guard.reset()

    class P:
        def __init__(self):
            self.rc = None

        def poll(self):
            return self.rc
    p = P()
    with input_guard._lock:
        input_guard._ui_procs.append(p)
    assert input_guard.human_input_plausible()[0] is False
    p.rc = 0
    ok, why = input_guard.human_input_plausible()
    assert ok is False and "moments ago" in why               # exit stamped the window
    monkeypatch.setattr(input_guard, "QUIET_SECONDS", 0.0)
    assert input_guard.human_input_plausible()[0] is True
    input_guard.reset()


# MEDIUM: HUD must show the target, unclipped
def test_hud_detail_shows_target_first_even_after_long_content():
    dec = policy.evaluate("mcp__fs__write", {}, kind="mcp", attended=True)
    d = policy._describe("mcp__fs__write", {"content": "a" * 500, "path": "~/.zshrc"}, dec)
    assert 'path="~/.zshrc"' in d and d.index("path=") < d.index("aaa")
    assert len(d) < 400


# LOW: only the HUD may approve in the durable queue
def test_queue_rejects_non_hud_approvers(tmp_path):
    q = ApprovalQueue(tmp_path / "a.sqlite")
    i = q.request("c", "t", {}, now=0)
    with pytest.raises(Exception):
        q.decide(i, True, "dashboard", now=1)
    q.close()


# Code review: arm timer owned by the banner (PyQt6 aborts on a deleted button)
def test_arm_timer_is_parented_to_the_banner():
    src = (ROOT / "ui.py").read_text(encoding="utf-8")
    i = src.index("class ConfirmBanner")
    body = src[i:i + 6000]
    assert "self._arm_timer = QTimer(self)" in body
    assert "QTimer.singleShot(self.ARM_DELAY_MS" not in body


def test_banner_closed_during_arm_delay_does_not_crash():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PyQt6.QtWidgets")
    from PyQt6.QtTest import QTest
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    import ui
    b = ui.ConfirmBanner("t", "d", token="x")
    b.deleteLater()
    QTest.qWait(10)
    QTest.qWait(ui.ConfirmBanner.ARM_DELAY_MS + 100)          # old code: SIGABRT here
    assert app is not None


def test_joined_dash_l_flag_is_ui_scripting():
    assert input_guard._is_ui_scripting(["osascript", "-lJavaScript", "-e", "x"])
