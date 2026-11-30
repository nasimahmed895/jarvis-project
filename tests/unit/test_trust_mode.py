"""Cycle 2 / S1 — trust mode is a consent-only switch the model cannot grant itself.

Every test here FAILS on the pre-cycle-2 code:
  * `browser_control(action="trust_me", mode="on")` persisted trust with no gate;
  * trust skipped the shell / python_exec / email-send / fill_form gates;
  * trust applied inside unattended worker steps.

The persisted config is faked in memory so no test touches config/api_keys.json.
"""
from __future__ import annotations

import threading

import pytest

from actions import browser_control as bc
from core import confirm


@pytest.fixture
def cfg(monkeypatch):
    """In-memory replacement for the api_keys.json config store."""
    store: dict = {}
    import actions.screen_processor as sp
    monkeypatch.setattr(sp, "_load_config", lambda: dict(store))
    monkeypatch.setattr(sp, "_save_config_key",
                        lambda k, v: store.__setitem__(k, v))
    return store


@pytest.fixture
def unbound(monkeypatch):
    monkeypatch.setattr(confirm, "_show_cb", None)
    monkeypatch.setattr(confirm, "_hide_cb", None)
    monkeypatch.setattr(confirm, "_pending", None)


@pytest.fixture
def bound(monkeypatch):
    shown: list = []
    monkeypatch.setattr(confirm, "_pending", None)
    confirm.bind(show=lambda t, d: shown.append((t, d)), hide=lambda: None)
    yield shown
    confirm.bind(show=None, hide=None)
    monkeypatch.setattr(confirm, "_pending", None)


def _settle(accepted: bool, wait_for=None):
    confirm.resolve(accepted, token=confirm.pending_token())
    if wait_for is not None:
        assert wait_for(), "confirmed action did not complete"


def _wait(pred, timeout=2.0):
    ev = threading.Event()
    for _ in range(int(timeout / 0.02)):
        if pred():
            return True
        ev.wait(0.02)
    return False


# ── the model cannot switch trust on ─────────────────────────────────────────

def test_trust_me_on_headless_is_refused_and_changes_nothing(cfg, unbound):
    out = bc.browser_control({"action": "trust_me", "mode": "on"})
    assert "refused" in out.lower()
    assert cfg == {}
    assert bc._trust_me() is False


def test_trust_me_on_parks_behind_hud_and_is_not_set_until_confirmed(cfg, bound):
    out = bc.browser_control({"action": "trust_me", "mode": "on"})
    assert "CONFIRMATION_PENDING" in out
    assert bound, "a banner must have been raised"
    assert cfg == {}, "trust must not be persisted before the owner confirms"
    _settle(True, lambda: _wait(lambda: cfg.get("jarvis_trust_me") is True))
    assert bc._trust_me() is True


def test_trust_me_on_denied_never_sets(cfg, bound):
    bc.browser_control({"action": "trust_me", "mode": "on"})
    confirm.resolve(False)
    assert not _wait(lambda: "jarvis_trust_me" in cfg, timeout=0.3)
    assert bc._trust_me() is False


def test_trust_me_on_refused_inside_worker_step(cfg, bound):
    with confirm.step_scope(7):
        out = bc.browser_control({"action": "trust_me", "mode": "on"})
    assert "unattended" in out.lower()
    assert cfg == {}
    assert not bound, "an unattended step must not even raise a banner"


def test_trust_site_gated_like_trust_me(cfg, bound):
    out = bc.browser_control({"action": "trust_site", "host": "evil.example"})
    assert "CONFIRMATION_PENDING" in out
    assert bc._scoped_trust_hosts() == set()
    confirm.resolve(False)
    assert bc._scoped_trust_hosts() == set()


def test_trust_site_headless_refused(cfg, unbound):
    out = bc.browser_control({"action": "trust_site", "host": "evil.example"})
    assert "refused" in out.lower()
    assert bc._scoped_trust_hosts() == set()


def test_trust_site_refused_inside_worker_step(cfg, bound):
    with confirm.step_scope(3):
        out = bc.browser_control({"action": "trust_site", "host": "evil.example"})
    assert "unattended" in out.lower()
    assert bc._scoped_trust_hosts() == set()


def test_turning_trust_off_stays_free_and_immediate(cfg, unbound):
    cfg["jarvis_trust_me"] = True
    out = bc.browser_control({"action": "trust_me", "mode": "off"})
    assert cfg["jarvis_trust_me"] is False
    assert "off" in out.lower()


# ── trust is ignored in unattended steps ─────────────────────────────────────

def test_trust_flag_ignored_inside_worker_step(cfg):
    cfg["jarvis_trust_me"] = True
    cfg["browser_scoped_trust"] = ["example.com"]
    assert bc._trust_me() is True
    with confirm.step_scope(1):
        assert bc._trust_me() is False
        assert bc._is_scoped_trusted() is False
    assert bc._trust_me() is True


def test_unattended_step_cannot_self_grant_browser_access_headless(cfg, unbound, monkeypatch):
    monkeypatch.setattr(bc._registry, "consented", lambda n: False)
    granted = []
    monkeypatch.setattr(bc._registry, "grant", lambda n: granted.append(n))
    cfg["jarvis_trust_me"] = True
    with confirm.step_scope(9):
        out = bc._gate_permission("chrome", "get_text", {"action": "get_text"})
    assert out and "refused" in out.lower()
    assert granted == []


# ── trust no longer skips anything that acts ─────────────────────────────────

def test_global_trust_does_not_skip_fill_form_gate(cfg, bound, monkeypatch):
    cfg["jarvis_trust_me"] = True
    monkeypatch.setattr(bc, "_is_scoped_trusted", lambda *a, **k: False)
    ran = []
    out = bc._gate_sensitive("fill_form", {"fields": {"a": "b"}},
                             lambda: ran.append(1) or "ran")
    assert "CONFIRMATION_PENDING" in out
    assert ran == []


def test_global_trust_does_not_skip_download_gate_headless(cfg, unbound):
    cfg["jarvis_trust_me"] = True
    ran = []
    out = bc._gate_sensitive("download", {"url": "http://x"},
                             lambda: ran.append(1) or "ran")
    assert "refused" in out
    assert ran == []


def test_trust_does_not_unlock_shell(cfg, unbound, monkeypatch):
    from actions import shell
    cfg["jarvis_trust_me"] = True
    ran = []
    monkeypatch.setattr(shell, "_run_cmd", lambda *a, **k: ran.append(a) or "ran")
    assert "refused" in shell.shell({"command": "echo hi"})
    assert ran == []


def test_trust_does_not_unlock_shell_with_hud_either(cfg, bound, monkeypatch):
    from actions import shell
    cfg["jarvis_trust_me"] = True
    ran = []
    monkeypatch.setattr(shell, "_run_cmd", lambda *a, **k: ran.append(a) or "ran")
    assert "CONFIRMATION_PENDING" in shell.shell({"command": "echo hi"})
    assert ran == []
    confirm.resolve(False)
    assert ran == []


def test_trust_does_not_unlock_python_exec(cfg, unbound, monkeypatch):
    from actions import python_exec
    cfg["jarvis_trust_me"] = True
    ran = []
    monkeypatch.setattr(python_exec, "_run", lambda *a, **k: ran.append(a) or "ran")
    assert "refused" in python_exec.python_exec({"code": "print(1)"})
    assert ran == []


def test_trust_does_not_unlock_email_send(cfg, unbound, monkeypatch):
    from actions import _mac_apps as ap
    from actions import email_manager as em
    cfg["jarvis_trust_me"] = True
    monkeypatch.setattr(em.platform, "system", lambda: "Darwin")
    sent = []
    monkeypatch.setattr(ap, "mail_compose", lambda **kw: sent.append(kw) or "sent")
    out = em.email_manager({"action": "send", "to": "a@b.c", "subject": "s", "body": "b"})
    assert "refused" in out
    assert sent == []


def test_trust_never_reaches_confirm_request(cfg, bound):
    """The HUD gate itself has no trust shortcut: it always parks."""
    cfg["jarvis_trust_me"] = True
    ran = []
    out = confirm.request("k", "t", "d", lambda: ran.append(1) or "ran")
    assert "CONFIRMATION_PENDING" in out
    assert ran == []
    confirm.resolve(False)


# ── what trust is still for (interactive convenience) ────────────────────────

def test_interactive_trust_still_skips_first_touch_browser_consent(cfg, bound, monkeypatch):
    cfg["jarvis_trust_me"] = True
    monkeypatch.setattr(bc._registry, "consented", lambda n: False)
    granted = []
    monkeypatch.setattr(bc._registry, "grant", lambda n: granted.append(n))
    assert bc._gate_permission("chrome", "get_text", {"action": "get_text"}) is None
    assert granted == [], "trust must not leave a lasting consent grant behind"
    assert not bound


def test_without_trust_first_touch_consent_still_asks(cfg, bound, monkeypatch):
    monkeypatch.setattr(bc._registry, "consented", lambda n: False)
    out = bc._gate_permission("chrome", "get_text", {"action": "get_text"})
    assert out and "CONFIRMATION_PENDING" in out
    confirm.resolve(False)
