"""LLM seam: default backend is core.gemini, router backend is opt-in, planner unchanged."""
from __future__ import annotations

import json

import pytest

from core import llm_seam
from core.providers.config import ProviderConfig, load_config, parse_config
from tests.unit._providers_fakes import FakeAdapter, make_router

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset_backend():
    llm_seam.set_backend(None)
    yield
    llm_seam.set_backend(None)


def _flag(monkeypatch, value):
    monkeypatch.setattr("core.providers.config.load_config",
                        lambda path=None: ProviderConfig(use_router_for_agents=value))


def test_flag_default_is_automatic_and_example_is_explicit_off():
    # Phase 3 / P3.8: unset = automatic (router when >= 2 providers have keys)
    assert ProviderConfig().use_router_for_agents is None
    assert parse_config({}).use_router_for_agents is None
    ex = load_config(load_config.__globals__["DEFAULT_CONFIG_PATH"].with_name("providers.example.json"))
    assert ex.use_router_for_agents is False and ex.warnings == []


def test_flag_parse_and_bad_value_warns():
    assert parse_config({"use_router_for_agents": True}).use_router_for_agents is True
    cfg = parse_config({"use_router_for_agents": "yes"})
    assert cfg.use_router_for_agents is None and any("use_router_for_agents" in w for w in cfg.warnings)


def test_default_backend_is_gemini_when_flag_off(monkeypatch):
    _flag(monkeypatch, False)
    assert isinstance(llm_seam.get_backend(), llm_seam.GeminiBackend)
    assert llm_seam.router_enabled() is False


def test_missing_config_file_means_gemini_with_a_single_provider(monkeypatch, tmp_path):
    monkeypatch.setattr("core.providers.config.DEFAULT_CONFIG_PATH", tmp_path / "nope.json")
    for v in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    assert isinstance(llm_seam.get_backend(), llm_seam.GeminiBackend)


def test_automatic_router_needs_a_deliberately_stored_second_key(monkeypatch, tmp_path):
    from core.providers import runtime
    monkeypatch.setattr("core.providers.config.DEFAULT_CONFIG_PATH", tmp_path / "nope.json")
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")          # merely exported: NOT consent
    monkeypatch.setattr(runtime, "_keychain_only", lambda entry: None)
    assert llm_seam.router_enabled() is False and llm_seam.router_vendors() == ["gemini"]
    monkeypatch.setattr(runtime, "_keychain_only",
                        lambda entry: "k" if entry == "anthropic_api_key" else None)
    monkeypatch.setattr(llm_seam, "_router_backend", None)
    assert llm_seam.router_enabled() is True
    assert llm_seam.router_vendors() == ["gemini", "anthropic"]
    _flag(monkeypatch, False)                               # explicit owner choice wins
    assert llm_seam.router_enabled() is False


def test_seam_router_is_the_shared_app_router(monkeypatch):
    from core.providers import runtime
    sentinel = object()
    monkeypatch.setattr(runtime, "get_router", lambda: sentinel)
    assert llm_seam.RouterBackend().router is sentinel


def test_flag_on_selects_router_backend(monkeypatch):
    _flag(monkeypatch, True)
    assert isinstance(llm_seam.get_backend(), llm_seam.RouterBackend)


def test_gemini_backend_calls_as_json_like_the_planner_did(monkeypatch):
    seen = {}

    def fake_as_json(contents, tier, timeout_ms, default):
        seen.update(contents=contents, tier=tier, timeout_ms=timeout_ms, default=default)
        return {"ok": 1}
    monkeypatch.setattr("core.gemini.as_json", fake_as_json)
    _flag(monkeypatch, False)
    out = llm_seam.call_json("USER", system="SYS", tier="smart", timeout_ms=30_000)
    assert out == {"ok": 1}
    assert seen == {"contents": ["SYS", "USER"], "tier": "smart",
                    "timeout_ms": 30_000, "default": None}


def test_gemini_backend_text(monkeypatch):
    monkeypatch.setattr("core.gemini.text", lambda contents, tier, timeout_ms, default: "hi")
    _flag(monkeypatch, False)
    assert llm_seam.call_text("x") == "hi"


def test_set_backend_override_and_errors_become_none():
    class Boom:
        def json(self, *a, **k): raise RuntimeError("down")
        def text(self, *a, **k): raise RuntimeError("down")
    llm_seam.set_backend(Boom())
    assert llm_seam.call_json("x") is None and llm_seam.call_text("x") == ""


def test_router_backend_parses_json_and_survives_failure():
    router, _ = make_router([FakeAdapter("a", ('```json\n{"x": 2}\n```',))], order=["a"])
    be = llm_seam.RouterBackend(router)
    llm_seam.set_backend(be)
    assert llm_seam.call_json("q", schema_hint='{"x": int}') == {"x": 2}
    assert "JSON matching" in router.adapters["a"].calls[0].messages[0].content
    assert router.adapters["a"].calls[0].json_mode is True
    bad, _ = make_router([FakeAdapter("a", ("not json",))], order=["a"])
    llm_seam.set_backend(llm_seam.RouterBackend(bad))
    assert llm_seam.call_json("q") is None
    none, _ = make_router([FakeAdapter("a", ("x",), configured=False)], order=["a"])
    llm_seam.set_backend(llm_seam.RouterBackend(none))
    assert llm_seam.call_json("q") is None and llm_seam.call_text("q") == ""


def test_parse_json_loose():
    assert llm_seam.parse_json_loose('noise [1,2] tail') == [1, 2]
    assert llm_seam.parse_json_loose("") is None and llm_seam.parse_json_loose("{bad") is None


# ----------------------------------------------------------------- planner
_PLAN = {"plan": [{"id": 1, "verb": "say hi", "tool": "speak", "args": {"text": "hi"}}]}


def test_planner_goes_through_seam_unchanged_with_flag_off(monkeypatch):
    from core import planner
    seen = {}

    def fake_as_json(contents, tier, timeout_ms, default):
        seen.update(contents=contents, tier=tier, timeout_ms=timeout_ms, default=default)
        return _PLAN
    monkeypatch.setattr("core.gemini.as_json", fake_as_json)
    _flag(monkeypatch, False)
    steps = planner.plan_goal("greet", [{"name": "speak", "description": "say"}])
    assert [s["tool"] for s in steps] == ["speak"]
    assert seen["tier"] == "smart" and seen["timeout_ms"] == 30_000 and seen["default"] is None
    assert len(seen["contents"]) == 2 and "planning brain" in seen["contents"][0]
    assert "GOAL: greet" in seen["contents"][1]


def test_planner_uses_injected_backend(monkeypatch):
    from core import planner

    class B:
        def json(self, prompt, *, tier, system, schema_hint, timeout_ms):
            self.args = (prompt, tier, system)
            return _PLAN
    b = B()
    llm_seam.set_backend(b)
    assert planner.plan_goal("greet", [{"name": "speak"}])[0]["tool"] == "speak"
    assert b.args[1] == "smart" and "GOAL: greet" in b.args[0]


def test_planner_raises_when_model_unavailable(monkeypatch):
    from core import planner
    monkeypatch.setattr("core.gemini.as_json", lambda *a, **k: None)
    _flag(monkeypatch, False)
    with pytest.raises(planner.PlanError):
        planner.plan_goal("greet", [{"name": "speak"}])
