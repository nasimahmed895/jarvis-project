"""Phase 2 / P2-02 - contract suite over EVERY registered tool.

Parametrised over the live registry (61+ actions discovered from actions/,
11 native tools from main.py), so a new tool is covered automatically and a
removed one disappears. Nothing here executes a tool's side effect: handlers
are only called with inputs that must be rejected BEFORE any action (unknown
action, missing required arguments), under a fake OS/network environment.

Contracts (a tool is not "verified" because it returned something):
  C1 schema   - Gemini-valid: type OBJECT, every property typed, required ⊆ properties
  C2 classify - every declared action verb has an approval level and a policy decision
  C3 gated    - every LVL3 verb is ASK or DELEGATE (never ALLOW) under the central policy
  C4 refusals - rejection paths return text (never raise through the registry) and are
                never phrased as success
  C5 sources  - tools flagged as untrusted sources are enveloped by core.taint
"""
from __future__ import annotations

import ast
import os
import socket
from pathlib import Path

import pytest

from core import action_loader, approval, policy, taint

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]

_REG = action_loader.discover_actions(ROOT / "actions", logger=lambda m: None)
ACTIONS = sorted(_REG.names())
_GEMINI_TYPES = {"OBJECT", "STRING", "NUMBER", "INTEGER", "BOOLEAN", "ARRAY"}
_SUCCESS_WORDS = ("done", "success", "completed", "sent", "saved", "created", "deleted",
                  "message sent", "stored", "opened", "installed")


def _native():
    tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "TOOL_DECLARATIONS"
                                             for t in n.targets):
            return [ast.literal_eval(el) for el in n.value.elts if isinstance(el, ast.Dict)]
    return []


NATIVE = _native()


def _types_ok(schema, path="") -> list:
    bad = []
    if not isinstance(schema, dict):
        return [f"{path}: not a dict"]
    t = schema.get("type")
    if t is not None and str(t).upper() not in _GEMINI_TYPES:
        bad.append(f"{path}: type {t!r}")
    for k, v in (schema.get("properties") or {}).items():
        if not isinstance(v, dict) or "type" not in v:
            bad.append(f"{path}.{k}: untyped")
        else:
            bad += _types_ok(v, f"{path}.{k}")
    if "items" in schema:
        bad += _types_ok(schema["items"], f"{path}[]")
    return bad


def _verbs(params):
    a = ((params or {}).get("properties") or {}).get("action")
    return list(a["enum"]) if isinstance(a, dict) and isinstance(a.get("enum"), list) else [None]


@pytest.mark.parametrize("name", ACTIONS)
def test_c1_action_schema_is_valid(name):
    p = _REG._actions[name].parameters
    assert str(p.get("type", "")).upper() == "OBJECT"
    assert _types_ok(p) == [], name
    assert set(p.get("required") or []) <= set((p.get("properties") or {}).keys())


@pytest.mark.parametrize("decl", NATIVE, ids=[d["name"] for d in NATIVE])
def test_c1_native_schema_is_valid(decl):
    p = decl.get("parameters") or {"type": "OBJECT", "properties": {}}
    assert _types_ok(p) == [], decl["name"]


@pytest.mark.parametrize("name", ACTIONS)
def test_c2_c3_every_verb_classified_and_lvl3_gated(name):
    for verb in _verbs(_REG._actions[name].parameters):
        args = {"action": verb} if verb else {}
        c = approval.classify(name, args)
        assert c.level in (1, 2, 3)
        d = policy.evaluate(name, args, kind=policy.ACTION, attended=True)
        if c.level >= 3:
            assert d.action in (policy.ASK, policy.DELEGATE), (name, verb, d.action)


@pytest.fixture
def no_side_effects(monkeypatch):
    """Block network + subprocess + GUI input for handler calls."""
    import subprocess

    def _blocked(*a, **k):
        raise RuntimeError("side effects are blocked in contract tests")
    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "getaddrinfo", _blocked)
    monkeypatch.setattr(os, "posix_spawn", _blocked, raising=False)
    try:
        import pyperclip
        monkeypatch.setattr(pyperclip, "copy", _blocked)
    except Exception:
        pass
    try:
        import send2trash
        monkeypatch.setattr(send2trash, "send2trash", _blocked)
    except Exception:
        pass
    monkeypatch.setattr(subprocess, "Popen", _blocked)
    monkeypatch.setattr(subprocess, "run", _blocked)
    monkeypatch.setattr(os, "system", _blocked)
    try:
        import pyautogui
        for fn in ("click", "press", "hotkey", "write", "typewrite", "moveTo", "scroll",
                   "keyDown", "keyUp", "mouseDown", "mouseUp", "dragTo", "doubleClick",
                   "rightClick"):
            monkeypatch.setattr(pyautogui, fn, _blocked, raising=False)
    except Exception:
        pass


@pytest.mark.parametrize("name", ACTIONS)
def test_c4_unknown_action_is_rejected_not_success(name, no_side_effects):
    props = (_REG._actions[name].parameters or {}).get("properties") or {}
    if "action" not in props:
        pytest.skip("tool has no action parameter")
    out = _REG.run(name, {"action": "zz_not_a_real_action"}, {})
    assert isinstance(out, str) and out.strip()
    low = out.lower()
    assert not any(low.startswith(w) for w in _SUCCESS_WORDS), (name, out[:120])


@pytest.mark.parametrize("name", [n for n in ACTIONS if taint.is_untrusted_source(n, {})])
def test_c5_untrusted_sources_are_enveloped(name):
    out = taint.after_result(name, {}, "some outside text")
    assert out.startswith("[UNTRUSTED CONTENT from")
