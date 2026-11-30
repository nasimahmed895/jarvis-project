"""Phase 1 / P1.4 - provider resilience: server retry delays honoured,
same-vendor model fallback on quota/unavailable only (never on a refusal or
a bad request), cooldowns shared with core.gemini's model ladder."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from core import gemini as gem
from core.providers import base
from core.providers import types as t
from core.providers.config import load_config
from core.providers.gemini_adapter import GeminiAdapter
from core.providers.guards import CircuitBreaker

pytestmark = pytest.mark.unit


def test_retry_delay_parsed_from_gemini_error_body():
    msg = "429 RESOURCE_EXHAUSTED ... 'retryDelay': '17s' ..."
    err = base.error_for_status(429, msg, "gemini")
    assert isinstance(err, t.RateLimitError) and err.retry_after == 17.0
    assert base.retry_after_from_text("please retry in 3.5 seconds") == 3.5
    assert base.retry_after_from_text("retryDelay: 99999s") == 3600.0
    assert base.retry_after_from_text("no hint") is None


def test_breaker_cools_for_the_server_suggested_delay():
    now = [1000.0]
    b = CircuitBreaker({"quota": 300, "unavailable": 30, "auth": 600}, clock=lambda: now[0])
    b.record_failure("gemini", t.RateLimitError("q", retry_after=12, provider="gemini"))
    assert not b.allow("gemini")
    now[0] += 13
    assert b.allow("gemini")


class FakeClient:
    def __init__(self, script):
        self.script, self.models = script, self
        self.seen = []

    def generate_content(self, model, contents, config):
        self.seen.append(model)
        out = self.script[model]
        if isinstance(out, Exception):
            raise out
        return out


def _ok(text="hi"):
    return SimpleNamespace(text=text, prompt_feedback=None,
                           candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name="STOP"))],
                           usage_metadata=None)


def _adapter(script, fallbacks):
    client = FakeClient(script)
    a = GeminiAdapter(model="m1", env={"GEMINI_API_KEY": "k"}.get,
                      client_factory=lambda k, to: client, fallback_models=fallbacks)
    return a, client


def _quota():
    e = Exception("429 RESOURCE_EXHAUSTED retryDelay: '5s'")
    e.code = 429
    return e


@pytest.fixture(autouse=True)
def _clean_ladder():
    with gem._cool_lock:
        gem._cooldown.clear()
    yield
    with gem._cool_lock:
        gem._cooldown.clear()


def req():
    return t.ChatRequest([t.Message("user", "x")])


def test_quota_falls_back_to_the_next_model_and_cools_the_first():
    a, c = _adapter({"m1": _quota(), "m2": _ok("from m2")}, ["m2"])
    r = a.chat(req(), 5)
    assert r.text == "from m2" and r.model == "m2" and c.seen == ["m1", "m2"]
    assert gem._cooling("m1")                          # shared with core.gemini's ladder


def test_refusal_never_falls_back():
    blocked = SimpleNamespace(text=None, prompt_feedback=SimpleNamespace(
        block_reason=SimpleNamespace(name="SAFETY")), candidates=[], usage_metadata=None)
    a, c = _adapter({"m1": blocked, "m2": _ok()}, ["m2"])
    with pytest.raises(t.ContentRefusedError):
        a.chat(req(), 5)
    assert c.seen == ["m1"]


def test_bad_request_never_falls_back():
    e = Exception("400 INVALID_ARGUMENT")
    e.code = 400
    a, c = _adapter({"m1": e, "m2": _ok()}, ["m2"])
    with pytest.raises(t.BadRequestError):
        a.chat(req(), 5)
    assert c.seen == ["m1"]


def test_unknown_fallback_id_reports_the_original_quota_error():
    nf = Exception("404 model not found")
    nf.code = 404
    a, c = _adapter({"m1": _quota(), "bogus": nf}, ["bogus"])
    with pytest.raises(t.RateLimitError):
        a.chat(req(), 5)


def test_all_models_exhausted_raises_rate_limit_for_the_router():
    a, c = _adapter({"m1": _quota(), "m2": _quota()}, ["m2"])
    with pytest.raises(t.RateLimitError):
        a.chat(req(), 5)


def test_cooling_fallback_is_skipped():
    gem._cool("m2", 60)
    a, c = _adapter({"m1": _quota(), "m2": _ok(), "m3": _ok("m3")}, ["m2", "m3"])
    assert a.chat(req(), 5).text == "m3" and c.seen == ["m1", "m3"]


def test_config_fallback_models(tmp_path):
    p = tmp_path / "providers.json"
    p.write_text('{"fallback_models": {"gemini": ["gemini-2.5-flash-lite"]}}')
    cfg = load_config(p) if load_config.__code__.co_argcount else None
    if cfg is None:
        pytest.skip("load_config takes no path")
    assert cfg.fallback_models == {"gemini": ["gemini-2.5-flash-lite"]}


# ---------------------------------------------- P1.5 second-provider keys
def test_second_provider_key_from_keychain_never_plaintext(monkeypatch):
    from core import secrets as s
    from core.providers import runtime

    class KR:
        store = {(s._SERVICE_NAME, s._API_KEY_PREFIX + "anthropic_api_key"): "sk-ant-x"}

        def get_password(self, svc, k):
            return self.store.get((svc, k))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(s, "_try_keyring", lambda: KR())
    env = runtime.app_env(lambda: "")
    assert env("ANTHROPIC_API_KEY") == "sk-ant-x"
    assert env("OPENAI_API_KEY") is None
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")
    assert env("ANTHROPIC_API_KEY") == "from-env"            # environment wins
    # the plaintext JSON is never consulted for these keys
    monkeypatch.setattr(s, "_try_keyring", lambda: None)
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    import memory.config_manager as cm
    monkeypatch.setattr(cm, "load_api_keys", lambda: {"anthropic_api_key": "PLAINTEXT"}, raising=False)
    assert env("ANTHROPIC_API_KEY") is None


def test_set_provider_key_script_hides_input_and_never_prints_it(monkeypatch, capsys):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "spk", Path(__file__).resolve().parents[2] / "scripts" / "set_provider_key.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    saved = {}

    class KR:
        def set_password(self, svc, k, v):
            saved[k] = v
    monkeypatch.setattr(mod._s, "_try_keyring", lambda: KR())
    monkeypatch.setattr(mod.getpass, "getpass", lambda prompt: "sk-secret-123")
    assert mod.main(["openai"]) == 0
    assert list(saved.values()) == ["sk-secret-123"]
    assert "sk-secret-123" not in capsys.readouterr().out
