"""Phase 2 / P2-07 gap closure: dedicated tests for the two action tools
that had contract coverage only (credential, vision_analyze)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from core import confirm, policy, refusal

pytestmark = pytest.mark.unit


@pytest.fixture
def cred(monkeypatch):
    from actions import credential as c
    store = {}
    monkeypatch.setattr(c, "_put", lambda h, p: store.__setitem__(h, p) or True)
    monkeypatch.setattr(c, "_get", lambda h: store.get(h))
    monkeypatch.setattr(c, "_del", lambda h: store.pop(h, None))
    monkeypatch.setattr(c, "_list_hosts", lambda: sorted(store))
    return c, store


def test_save_list_export_never_expose_the_password(cred):
    c, store = cred
    out = c.credential({"action": "save", "host": "bank.example", "username": "ann",
                        "password": "hunter2"})
    assert "stored" in out and "hunter2" not in out
    assert "bank.example" in c.credential({"action": "list_hosts"})
    exp = json.loads(c.credential({"action": "export_safe"}))
    assert exp == [{"host": "bank.example", "username": "ann"}]
    assert "hunter2" not in json.dumps(exp)
    assert "forgotten" in c.credential({"action": "forget", "host": "bank.example"})
    assert store == {}


def test_login_refuses_a_url_on_another_host(cred):
    c, store = cred
    store["bank.example"] = {"username": "ann", "password": "hunter2"}
    for evil in ("https://evil.example/login", "https://bank.example.evil.example/",
                 "http://bank.example/login"):
        out = c.credential({"action": "login", "host": "bank.example", "url": evil})
        assert refusal.is_refusal(out), evil
    assert c._url_on_host("https://www.bank.example/login", "bank.example")


def test_login_is_lvl3_and_fails_closed_headless(cred):
    c, store = cred
    store["bank.example"] = {"username": "ann", "password": "hunter2"}
    from core import approval
    assert approval.classify("credential", {"action": "login"}).level == 3
    assert policy.evaluate("credential", {"action": "login"}, kind="action").action == policy.DELEGATE
    confirm.bind(show=None, hide=None)
    out = c.credential({"action": "login", "host": "bank.example"})
    assert refusal.is_refusal(out)                       # no HUD -> nothing typed anywhere


def test_credential_unknown_action(cred):
    c, _ = cred
    assert c.credential({"action": "steal"}).startswith("Unknown action")


def test_vision_analyze_validates_inputs(monkeypatch):
    from actions import vision_analyze as v
    assert "unknown mode" in v.vision_analyze({"mode": "x"})
    assert "unknown source" in v.vision_analyze({"source": "x"})
    assert "needs 'path'" in v.vision_analyze({"source": "file"})
    assert "file not found" in v.vision_analyze({"source": "file", "path": "/nope.png"})


def test_vision_analyze_formats_observation(monkeypatch, tmp_path):
    from actions import vision_analyze as v
    obs = SimpleNamespace(to_dict=lambda: {"caption": "a cat on a sofa", "confidence": 0.9,
                                           "source": "file", "objects": ["cat"]})
    monkeypatch.setattr(v._p, "load_image_file", lambda p: (b"x", "image/png"))
    monkeypatch.setattr(v._p, "analyze_image", lambda d, m, mode, question: obs)
    out = v.vision_analyze({"source": "file", "path": str(tmp_path / "a.png"), "mode": "describe"})
    assert "cat" in out
