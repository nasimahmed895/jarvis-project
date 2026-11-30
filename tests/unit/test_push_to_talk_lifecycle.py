"""Phase 0 / C5 - push-to-talk lifecycle.

The Windows poller is exercised with a fake `ctypes.windll` so the real
thread/stop logic runs on any OS. The macOS path (window chord) is pinned
statically in main.py/ui.py because the Qt app is not importable headless."""
from __future__ import annotations

import ast
import ctypes
import threading
import time
from pathlib import Path

import pytest

from core import hotkey

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]


class FakeUser32:
    def __init__(self):
        self.down = False
        self.block = threading.Event()      # when set, polls hang (slow driver)

    def GetAsyncKeyState(self, code):
        if self.block.is_set():
            time.sleep(1.5)
        return 0x8000 if self.down else 0


@pytest.fixture
def win(monkeypatch):
    u = FakeUser32()
    monkeypatch.setattr(hotkey, "_OS", "Windows")
    monkeypatch.setattr(ctypes, "windll", type("W", (), {"user32": u})(), raising=False)
    yield u


def _pollers():
    return [t for t in threading.enumerate() if t.name == "push-to-talk" and t.is_alive()]


def _wait(pred, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


def test_repeated_start_stop_cycles_leave_no_listener(win):
    events = []
    p = hotkey.PushToTalk(events.append)
    for _ in range(20):
        assert p.start() == "global"
        assert len(_pollers()) == 1
        p.stop()
    assert _wait(lambda: not _pollers())


def test_restart_without_stop_never_duplicates(win):
    p = hotkey.PushToTalk(lambda h: None)
    for _ in range(10):
        p.start()
    assert len(_pollers()) == 1
    p.stop()
    assert _wait(lambda: not _pollers())


def test_slow_old_poller_is_not_revived_by_restart(win):
    """Old join() times out; before the fix _stop.clear() revived it -> 2 pollers."""
    p = hotkey.PushToTalk(lambda h: None)
    p.start()
    win.block.set()                       # next poll hangs 1.5s > join timeout 1.0s
    time.sleep(0.1)
    p.start()                             # stop() times out on the old thread
    win.block.clear()
    # the old poller exits on its own stop flag; only the new one keeps running
    assert _wait(lambda: len(_pollers()) == 1, timeout=4)
    time.sleep(0.2)
    assert len(_pollers()) == 1
    p.stop()
    assert _wait(lambda: not _pollers(), timeout=4)


def test_press_release_reported_once_each(win):
    events = []
    p = hotkey.PushToTalk(events.append)
    p.start()
    win.down = True
    assert _wait(lambda: events == [True])
    win.down = False
    assert _wait(lambda: events == [True, False])
    p.stop()
    assert events == [True, False]


def test_stop_releases_a_held_chord(win):
    events = []
    p = hotkey.PushToTalk(events.append)
    p.start()
    win.down = True
    assert _wait(lambda: events == [True])
    p.stop()                              # mic must not stay latched open
    assert events[-1] is False and p.held is False


def test_non_windows_reports_window_scope_and_no_thread(monkeypatch):
    monkeypatch.setattr(hotkey, "_OS", "Darwin")
    p = hotkey.PushToTalk(lambda h: None)
    assert p.start() == "window" and not _pollers()
    p.stop()


# ---------------------------------------------------- macOS restore path
def _src(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_saved_ptt_restore_installs_window_chord():
    """main.py restores PTT at startup; with no global hook it must ask the UI
    to install the chord, else the mic gate drops every frame (macOS bug)."""
    src = _src("main.py")
    i = src.index("if get_push_to_talk_enabled():")
    block = src[i:i + 1200]
    assert "_scope = self.set_push_to_talk(True)" in block
    assert 'if _scope != "global":' in block and "ensure_ptt_shortcut" in block
    assert "self._ptt_enabled = False" in block           # failure never leaves mic gated


def test_ui_exposes_thread_safe_chord_installer_and_releases_objects():
    src = _src("ui.py")
    tree = ast.parse(src)
    names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    assert "ensure_ptt_shortcut" in names
    assert "_ptt_shortcut_sig = pyqtSignal(bool)" in src
    assert "self._ptt_shortcut_sig.connect(self._apply_ptt_shortcut)" in src
    i = src.index("def _apply_ptt_shortcut")
    body = src[i:i + 2500]
    assert "sc.deleteLater()" in body and "tm.deleteLater()" in body


def test_release_state_is_not_sleeping_without_wake_word():
    src = _src("main.py")
    i = src.index("def _on_ptt(self, held: bool)")
    body = src[i:i + 1400]
    assert '"SLEEPING" if asleep else "IDLE"' in body
