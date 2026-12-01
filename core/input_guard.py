"""
core/input_guard.py - keep JARVIS's own automation away from its approval HUD
(Phase 0 / C4).

THE THREAT
    JARVIS can move the mouse and press keys (computer_control,
    computer_settings, send_message, desktop ... via pyautogui, and AppleScript
    "System Events" UI scripting through osascript). A synthetic OS click on the
    HUD's CONFIRM button arrives in Qt exactly like a human click, so "the
    button was clicked" proves nothing about who approved.

LAYERS (each independent; core/confirm.resolve checks them on every accept)
    1. Fence: while an approval is pending, JARVIS-originated input is refused
       before it is posted (pyautogui functions and osascript UI scripting are
       wrapped by install()). The model cannot click the banner it raised.
    2. Quiet window: every synthetic input is time-stamped; an accept that
       arrives within QUIET_SECONDS of one, or while an automation() block is
       active, is rejected (the human simply clicks again).
    3. Provenance (macOS): the event that produced the click is read from
       NSApp.currentEvent(); if its CGEvent source PID is this process or one
       of its children, it is synthetic and rejected. Hardware events never
       carry our PID, so this cannot reject a real human click.

    What this does NOT cover: arbitrary in-process code (a malicious plugin
    can call anything). Such code is outside the model's reach: python_exec
    and shell are themselves LVL3-gated.
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import threading
import time
from typing import Optional

QUIET_SECONDS = 1.5

_lock = threading.Lock()
_last_synthetic = 0.0
_active = 0
_installed = {"pyautogui": False, "subprocess": False}
_blocked_count = 0
_ui_procs: list = []            # live UI-scripting children (osascript ...)

# pyautogui entry points that post input events.
_PYAUTOGUI_FUNCS = (
    "click", "doubleClick", "tripleClick", "rightClick", "middleClick",
    "leftClick", "mouseDown", "mouseUp", "moveTo", "moveRel", "move",
    "dragTo", "dragRel", "drag", "scroll", "hscroll", "vscroll",
    "press", "keyDown", "keyUp", "hotkey", "typewrite", "write",
)


class AutomationBlocked(RuntimeError):
    """Raised instead of posting input while an approval is on the HUD."""


# ---------------------------------------------------------------- bookkeeping
def approval_pending() -> bool:
    try:
        from core import confirm
        return bool(confirm.pending_title())
    except Exception:
        return False


def note_synthetic(what: str = "") -> None:
    global _last_synthetic
    with _lock:
        _last_synthetic = time.monotonic()


def check_and_note(what: str) -> None:
    """Call before posting any synthetic input. Raises AutomationBlocked while
    an approval is pending; otherwise stamps the quiet window."""
    global _blocked_count
    if approval_pending():
        with _lock:
            _blocked_count += 1
        _audit("automation_blocked", what=what)
        raise AutomationBlocked(
            "Automated input is paused while a confirmation is waiting on screen; "
            "only the owner can answer it.")
    note_synthetic(what)


@contextlib.contextmanager
def automation(what: str = ""):
    """Mark a span of automated input (e.g. a multi-step UI macro)."""
    global _active
    check_and_note(what)
    with _lock:
        _active += 1
    try:
        yield
    finally:
        with _lock:
            _active -= 1
        note_synthetic(what)


def human_input_plausible(now: Optional[float] = None) -> tuple:
    """(ok, reason). False while automation runs or just after it ran."""
    t = time.monotonic() if now is None else now
    if _ui_scripting_running():
        return False, "a UI-scripting process started by JARVIS is still running"
    with _lock:
        if _active > 0:
            return False, "automation is running"
        if _last_synthetic and t - _last_synthetic < QUIET_SECONDS:
            return False, "automated input happened moments ago"
    return True, "ok"


def blocked_count() -> int:
    with _lock:
        return _blocked_count


def reset() -> None:
    """Tests only: forget timestamps and counters (wrappers stay installed)."""
    global _last_synthetic, _active, _blocked_count
    with _lock:
        _last_synthetic, _active, _blocked_count = 0.0, 0, 0


# ------------------------------------------------------------------- wrappers
def install_pyautogui_guard(module=None) -> bool:
    """Wrap pyautogui's input functions (idempotent). Callers that do
    `import pyautogui; pyautogui.click(...)` resolve the attribute at call
    time, so every existing call site is covered."""
    if module is None:
        try:
            import pyautogui as module  # type: ignore
        except Exception:
            return False
    if getattr(module, "_jarvis_input_guard", False):
        _installed["pyautogui"] = True
        return True
    for name in _PYAUTOGUI_FUNCS:
        fn = getattr(module, name, None)
        if fn is None or not callable(fn):
            continue

        def make(fn=fn, name=name):
            def guarded(*a, **k):
                check_and_note(f"pyautogui.{name}")
                try:
                    return fn(*a, **k)
                finally:
                    note_synthetic(f"pyautogui.{name}")
            guarded.__wrapped__ = fn
            guarded.__name__ = name
            return guarded
        setattr(module, name, make())
    module._jarvis_input_guard = True
    _installed["pyautogui"] = True
    return True


def _ui_scripting_running() -> bool:
    """True while any UI-scripting child is alive. A child seen to have
    exited stamps the quiet window at that moment (its last input may have
    landed just now), so a delayed `sleep 5; click` cannot slip through."""
    alive = False
    with _lock:
        keep = []
        for p in _ui_procs:
            try:
                running = p.poll() is None
            except Exception:
                running = False
            if running:
                alive = True
                keep.append(p)
        exited = len(_ui_procs) - len(keep)
        _ui_procs[:] = keep
    if exited:
        note_synthetic("ui-scripting-exit")
    return alive


def _is_ui_scripting(args) -> bool:
    """osascript that can drive the UI, or a known input-synthesis CLI.
    Conservative: osascript running a script FILE, stdin, or JavaScript (JXA
    can post CGEvents) is treated as UI scripting, as is any System Events
    reference (by name or bundle id)."""
    try:
        argv = list(args) if isinstance(args, (list, tuple)) else [str(args)]
    except Exception:
        return False
    if not argv:
        return False
    head = os.path.basename(str(argv[0])).lower()
    if head in ("cliclick", "xdotool"):
        return True
    if head != "osascript":
        joined = " ".join(str(a) for a in argv).lower()
        return "osascript" in joined and "system events" in joined
    rest = [str(a) for a in argv[1:]]
    body = " ".join(rest).lower()
    if "system events" in body or "com.apple.systemevents" in body:
        return True
    if any(a.startswith("-l") for a in rest):
        return True                     # JXA (-l JavaScript / -lJavaScript): $.CGEventPost etc.
    if ("run script" in body or "do shell script" in body or "objc.import" in body
            or "cgevent" in body or "load script" in body):
        return True                     # nested interpreters / shells can post input unseen
    # NOTE: a browser's own `execute javascript` (tell application "Google
    # Chrome" ... execute ... javascript "...") is NOT OS input. It runs inside
    # the web page's sandbox and cannot reach the HUD. Counting it as UI
    # scripting stamped the quiet window on every page read/click, so the
    # owner's real CONFIRM clicks were rejected again and again.
    if "-e" not in rest:
        return True                     # script file or stdin: cannot inspect
    return False


class _GuardedPopen(subprocess.Popen):          # type: ignore[misc]
    def __init__(self, args, *a, **k):
        ui = _is_ui_scripting(args)
        if ui:
            check_and_note("osascript-ui")
        super().__init__(args, *a, **k)
        if ui:
            with _lock:
                _ui_procs.append(self)


def install_subprocess_guard() -> bool:
    """subprocess.run/call/check_output build `Popen` from the module global,
    so replacing it covers every osascript call site in the actions."""
    if subprocess.Popen is not _GuardedPopen:
        subprocess.Popen = _GuardedPopen      # type: ignore[misc]
    _installed["subprocess"] = True
    return True


def install() -> dict:
    """Install every guard that applies on this machine. Returns what was
    installed so startup can report it honestly."""
    install_pyautogui_guard()
    install_subprocess_guard()
    return dict(_installed)


def installed() -> dict:
    return dict(_installed)


# ------------------------------------------------------------ provenance (mac)
def _children_of_self() -> set:
    try:
        import psutil  # type: ignore
        return {c.pid for c in psutil.Process(os.getpid()).children(recursive=True)}
    except Exception:
        return set()


def native_event_provenance() -> str:
    """'synthetic' when the input event being dispatched right now was posted
    by this process (or a child), 'native' when it came from elsewhere, and
    'unknown' when it cannot be read (non-mac, no pyobjc, no current event).
    Call it from inside the Qt slot that handles the click."""
    try:
        import AppKit  # type: ignore
        import Quartz  # type: ignore
        ev = AppKit.NSApplication.sharedApplication().currentEvent()
        if ev is None:
            return "unknown"
        cg = ev.CGEvent()
        if cg is None:
            return "unknown"
        pid = int(Quartz.CGEventGetIntegerValueField(cg, Quartz.kCGEventSourceUnixProcessID))
    except Exception:
        return "unknown"
    return classify_source_pid(pid)


def classify_source_pid(pid: int, *, me: Optional[int] = None,
                        children: Optional[set] = None) -> str:
    me = os.getpid() if me is None else me
    if pid == me:
        return "synthetic"
    if pid and pid in (children if children is not None else _children_of_self()):
        return "synthetic"
    return "native"


def _audit(event: str, **fields) -> None:
    try:
        from core import policy
        policy.audit(event, **fields)
    except Exception:
        pass
