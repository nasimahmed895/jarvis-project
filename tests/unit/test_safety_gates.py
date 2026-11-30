"""Safety hardening: fail-closed gates, vector delete cascade, grounded fix.

Nothing here sends, executes or touches the network or real memory data.
"""
from __future__ import annotations

import threading
from pathlib import Path

import pytest

from core import confirm


@pytest.fixture
def unbound(monkeypatch):
    monkeypatch.setattr(confirm, "_show_cb", None)
    monkeypatch.setattr(confirm, "_hide_cb", None)
    monkeypatch.setattr(confirm, "_pending", None)
    yield


@pytest.fixture
def bound(monkeypatch):
    """HUD bound; records banners shown."""
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(confirm, "_pending", None)
    confirm.bind(show=lambda t, d: shown.append((t, d)), hide=lambda: None)
    yield shown
    confirm.bind(show=None, hide=None)
    monkeypatch.setattr(confirm, "_pending", None)


def _resolve_and_wait(accepted: bool, done: threading.Event | None = None):
    confirm.resolve(accepted)
    if done is not None:
        assert done.wait(timeout=2)


# ── send_message ─────────────────────────────────────────────────────────────

@pytest.fixture
def sm(monkeypatch):
    from actions import send_message as mod
    monkeypatch.setattr(mod, "_PYAUTOGUI", True)
    sent: list[tuple] = []
    done = threading.Event()

    def fake_handler(receiver, text):
        sent.append((receiver, text))
        done.set()
        return f"Message sent to {receiver}."

    monkeypatch.setattr(mod, "_resolve_platform", lambda p: fake_handler)
    return mod, sent, done


def _msg(mod):
    return mod.send_message({"receiver": "Ann", "message_text": "hi",
                             "platform": "whatsapp"})


def test_send_message_fails_closed_when_unbound(sm, unbound):
    mod, sent, _ = sm
    out = _msg(mod)
    assert "refused" in out and "not sent" in out
    assert sent == []


def test_send_message_bound_waits_then_sends_on_confirm(sm, bound):
    mod, sent, done = sm
    out = _msg(mod)
    assert "CONFIRMATION_PENDING" in out
    assert sent == []                       # nothing sent before confirm
    assert bound and "Ann" in bound[0][0]
    _resolve_and_wait(True, done)
    assert sent == [("Ann", "hi")]


def test_send_message_bound_denied_never_sends(sm, bound):
    mod, sent, done = sm
    _msg(mod)
    confirm.resolve(False)
    assert not done.wait(timeout=0.3)
    assert sent == []


def test_send_message_trust_mode_does_not_bypass(sm, unbound, monkeypatch):
    mod, sent, _ = sm
    monkeypatch.setattr("actions.browser_control._trust_me", lambda: True)
    assert "refused" in _msg(mod)
    assert sent == []


# ── shell ────────────────────────────────────────────────────────────────────

def test_shell_fails_closed_when_unbound(unbound, monkeypatch):
    from actions import shell as mod
    monkeypatch.setattr(mod, "_trust", lambda: False)
    ran = []
    monkeypatch.setattr(mod, "_run_cmd", lambda *a, **k: ran.append(a) or "ran")
    out = mod.shell({"command": "echo hi"})
    assert "refused" in out
    assert ran == []


def test_shell_bound_confirm_and_deny(bound, monkeypatch):
    from actions import shell as mod
    monkeypatch.setattr(mod, "_trust", lambda: False)
    done = threading.Event()
    ran = []
    monkeypatch.setattr(mod, "_run_cmd",
                        lambda *a, **k: ran.append(a) or done.set() or "ran")
    assert "CONFIRMATION_PENDING" in mod.shell({"command": "echo hi"})
    assert ran == []
    _resolve_and_wait(True, done)
    assert len(ran) == 1
    # denied
    ran.clear(); done.clear()
    mod.shell({"command": "echo hi"})
    confirm.resolve(False)
    assert not done.wait(timeout=0.3) and ran == []


def test_shell_trust_mode_semantics_unchanged(unbound, monkeypatch):
    from actions import shell as mod
    monkeypatch.setattr(mod, "_trust", lambda: True)
    monkeypatch.setattr(mod, "_run_cmd", lambda *a, **k: "ran")
    assert mod.shell({"command": "echo hi"}) == "ran"


# ── python_exec ──────────────────────────────────────────────────────────────

def test_python_exec_fails_closed_when_unbound(unbound, monkeypatch):
    from actions import python_exec as mod
    monkeypatch.setattr(mod, "_trust", lambda: False)
    ran = []
    monkeypatch.setattr(mod, "_run", lambda *a, **k: ran.append(a) or "ran")
    out = mod.python_exec({"code": "print(1)"})
    assert "refused" in out and ran == []


def test_python_exec_bound_confirm_and_deny(bound, monkeypatch):
    from actions import python_exec as mod
    monkeypatch.setattr(mod, "_trust", lambda: False)
    done = threading.Event()
    ran = []
    monkeypatch.setattr(mod, "_run",
                        lambda *a, **k: ran.append(a) or done.set() or "ran")
    assert "CONFIRMATION_PENDING" in mod.python_exec({"code": "print(1)"})
    assert ran == []
    _resolve_and_wait(True, done)
    assert len(ran) == 1
    ran.clear(); done.clear()
    mod.python_exec({"code": "print(2)"})
    confirm.resolve(False)
    assert not done.wait(timeout=0.3) and ran == []


# ── email_manager (send) ─────────────────────────────────────────────────────

@pytest.fixture
def mail(monkeypatch):
    from actions import email_manager as mod
    from actions import _mac_apps as ap
    monkeypatch.setattr(mod, "_trust", lambda: False)
    monkeypatch.setattr(mod.platform, "system", lambda: "Darwin")
    sent = []
    done = threading.Event()
    monkeypatch.setattr(
        ap, "mail_compose",
        lambda **kw: sent.append(kw) or done.set() or "sent")
    return mod, sent, done


def _mail(mod):
    return mod.email_manager({"action": "send", "to": "a@b.c",
                              "subject": "s", "body": "b"})


def test_email_send_fails_closed_when_unbound(mail, unbound):
    mod, sent, _ = mail
    out = _mail(mod)
    assert "refused" in out and sent == []


def test_email_send_bound_confirm_and_deny(mail, bound):
    mod, sent, done = mail
    assert "CONFIRMATION_PENDING" in _mail(mod)
    assert sent == []
    _resolve_and_wait(True, done)
    assert len(sent) == 1 and sent[0]["send"] is True
    sent.clear(); done.clear()
    _mail(mod)
    confirm.resolve(False)
    assert not done.wait(timeout=0.3) and sent == []


# ── approval: LVL3 never auto-runs headless ──────────────────────────────────

def test_approval_lvl3_never_autoruns_when_unbound(unbound, monkeypatch):
    from core import approval
    monkeypatch.setattr(approval, "classify",
                        lambda t, a: type("C", (), {"level": 3, "key": "k"})())
    ran = []
    out = approval.gate("x", {}, title="t", detail="d",
                        run=lambda: ran.append(1) or "ran")
    assert ran == []
    assert "not available" in out


# ── desktop generated code ───────────────────────────────────────────────────

@pytest.fixture
def desk(monkeypatch):
    from actions import desktop as mod
    ran = []
    done = threading.Event()
    monkeypatch.setattr(mod, "_exec_generated",
                        lambda code: ran.append(code) or done.set() or "ok")
    return mod, ran, done


def test_desktop_exec_fails_closed_when_unbound(desk, unbound):
    mod, ran, _ = desk
    assert "refused" in mod._execute_generated_code("print(1)")
    assert ran == []


def test_desktop_exec_bound_confirm_and_deny(desk, bound):
    mod, ran, done = desk
    assert "CONFIRMATION_PENDING" in mod._execute_generated_code("print(1)")
    assert ran == []
    _resolve_and_wait(True, done)
    assert ran == ["print(1)"]
    ran.clear(); done.clear()
    mod._execute_generated_code("print(2)")
    confirm.resolve(False)
    assert not done.wait(timeout=0.3) and ran == []


def test_desktop_unsafe_marker_still_refused(desk, bound):
    mod, ran, _ = desk
    assert "cannot be performed" in mod._execute_generated_code("UNSAFE")
    assert ran == []


# ── vectors delete / purge + forget cascade ──────────────────────────────────

@pytest.fixture
def vec(tmp_path, monkeypatch):
    from core import vectors
    monkeypatch.setattr(vectors, "_embed", lambda t: None)  # no network
    monkeypatch.setattr(vectors, "_DB", None)
    monkeypatch.setattr(vectors, "_DB_PATH", None)
    vectors.connect(tmp_path / "v.sqlite")
    yield vectors
    if vectors._DB is not None:
        vectors._DB.close()


def test_vectors_delete_removes_only_matching_rows(vec):
    vec.add("memory", "notes/pet: dog", source_id="notes/pet")
    vec.add("memory", "notes/car: red", source_id="notes/car")
    vec.add("journal", "pet journal", source_id="notes/pet")
    assert vec.delete("memory", "notes/pet") == 1
    assert vec.count() == 2
    assert vec.search("dog") == []
    assert vec.delete("memory", "notes/pet") == 0


def test_vectors_delete_by_text_and_purge(vec):
    vec.add("memory", "legacy fact")
    vec.add("memory", "other")
    vec.add("lessons", "lesson")
    assert vec.delete_by_text("memory", "legacy fact") == 1
    assert vec.purge("memory") == 1
    assert vec.count() == 1
    assert vec.purge() == 1
    assert vec.count() == 0


def _patch_memory(monkeypatch, mm, store):
    monkeypatch.setattr(mm, "load_memory", lambda: store)
    monkeypatch.setattr(mm, "save_memory", lambda m: None)


def test_forget_cascades_to_vector_index(vec, monkeypatch):
    from memory import memory_manager as mm
    _patch_memory(monkeypatch, mm, {"notes": {"pet": {"value": "dog"}}})
    vec.add("memory", "notes/pet: dog", source_id="notes/pet")
    assert vec.search("dog")
    assert mm.forget("pet", "notes") == "Forgotten: notes/pet"
    assert vec.search("dog") == []


def test_forget_survives_vector_failure(monkeypatch):
    from core import vectors
    from memory import memory_manager as mm
    _patch_memory(monkeypatch, mm, {"notes": {"pet": {"value": "dog"}}})

    def boom(*a, **k):
        raise RuntimeError("db gone")
    monkeypatch.setattr(vectors, "delete", boom)
    assert mm.forget("pet", "notes") == "Forgotten: notes/pet"


def test_forget_survives_unconnected_vectors(monkeypatch):
    from core import vectors
    from memory import memory_manager as mm
    _patch_memory(monkeypatch, mm, {"notes": {"pet": {"value": "dog"}}})
    monkeypatch.setattr(vectors, "_DB", None)   # assert in delete -> caught
    assert mm.forget("pet", "notes") == "Forgotten: notes/pet"


# ── grounded www. prefix ─────────────────────────────────────────────────────

def test_fact_check_www_prefix_is_not_char_stripped(monkeypatch):
    from core import grounded
    # lstrip("www.") would collapse wow.com -> "ow.com" and merge it with
    # ow.com, wrongly reporting one domain instead of two.
    monkeypatch.setattr(grounded, "_search_sources", lambda q, **k: [
        {"url": "https://wow.com/a"}, {"url": "https://ow.com/b"}])
    c = grounded.fact_check("x")
    assert c.tag == "verified" and "2 distinct" in c.text


def test_fact_check_www_prefix_still_stripped(monkeypatch):
    from core import grounded
    monkeypatch.setattr(grounded, "_search_sources", lambda q, **k: [
        {"url": "https://www.example.com/a"}, {"url": "https://example.com/b"}])
    c = grounded.fact_check("x")
    assert c.tag == "estimated" and "1 distinct" in c.text


# ── browser _gate_sensitive ──────────────────────────────────────────────────

def test_browser_gate_sensitive_fails_closed_when_unbound(unbound, monkeypatch):
    from actions import browser_control as bc
    monkeypatch.setattr(bc, "_trust_me", lambda: False)
    monkeypatch.setattr(bc, "_is_scoped_trusted", lambda *a, **k: False)
    ran = []
    out = bc._gate_sensitive("fill_form", {}, lambda: ran.append(1) or "ran")
    assert "refused" in out and ran == []


def test_browser_gate_sensitive_bound_defers_to_hud(bound, monkeypatch):
    from actions import browser_control as bc
    monkeypatch.setattr(bc, "_trust_me", lambda: False)
    monkeypatch.setattr(bc, "_is_scoped_trusted", lambda *a, **k: False)
    ran = []
    out = bc._gate_sensitive("download", {"url": "u"}, lambda: ran.append(1) or "ran")
    assert "CONFIRMATION_PENDING" in out and ran == []
    confirm.resolve(False)
    assert ran == []
