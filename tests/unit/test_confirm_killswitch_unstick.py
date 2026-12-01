"""CONFIRM during an emergency stop must close the banner, not strand it."""
import pytest

from core import confirm, killswitch


@pytest.fixture(autouse=True)
def _unbind_hud():
    yield
    confirm.bind(None, None)
    confirm.use_queue(confirm._UNSET)


def _bind(hidden):
    confirm.bind(lambda title, detail, token="": None, lambda_hide(hidden), log=lambda m: hidden.append(m))


def lambda_hide(buf):
    return lambda: buf.append("HIDE")


def test_accept_during_killswitch_cancels_and_hides(monkeypatch):
    buf = []
    ran = []
    confirm.bind(lambda t, d, token="": None, lambda_hide(buf), log=buf.append)
    confirm.request("k", "Access browser", "x", lambda: ran.append(1) or "ok")
    tok = confirm.pending_token()
    assert tok
    monkeypatch.setattr(confirm, "_killswitch_on", lambda: True)
    applied = confirm.resolve(True, "hud", token=tok, provenance="hardware")
    assert applied is True
    assert confirm.pending_token() == ""          # banner gone
    assert ran == []                               # nothing executed
    assert "HIDE" in buf
    assert any("Emergency stop is ON" in m for m in buf)


def test_arming_killswitch_clears_open_banner():
    buf = []
    killswitch.clear_listeners()
    confirm.bind(lambda t, d, token="": None, lambda_hide(buf), log=buf.append)
    confirm.request("k2", "Allow thing", "x", lambda: "ok")
    assert confirm.pending_token()
    killswitch.trigger("test")
    try:
        assert confirm.pending_token() == ""
    finally:
        killswitch.reset()
        killswitch.clear_listeners()
