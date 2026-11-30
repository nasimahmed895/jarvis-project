"""Adapter request/response parsing with mocked transports. No network."""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace as NS

import pytest

from core.providers import (
    AnthropicAdapter, AuthError, BadRequestError, ChatRequest, GeminiAdapter, Message,
    OpenAIAdapter, RateLimitError, UnavailableError,
)
from core.providers.base import classify_exception

pytestmark = pytest.mark.unit

KEY = "sk-test-0123456789abcdef"


def req(**kw):
    return ChatRequest([Message("user", "Hello"), Message("assistant", "Hi"),
                        Message("user", "Again")], system="Be terse.", max_tokens=50,
                       temperature=0.2, **kw)


# --------------------------------------------------------------- Anthropic
class FakeAnthropic:
    def __init__(self, result=None, exc=None):
        self.calls, self.result, self.exc = [], result, exc
        self.messages = NS(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        return self.result


def anth_result(text="Hello there"):
    return NS(content=[NS(type="text", text=text)], model="claude-sonnet-5-5",
              usage=NS(input_tokens=12, output_tokens=5))


def test_anthropic_request_and_response():
    client = FakeAnthropic(anth_result())
    a = AnthropicAdapter(env={"ANTHROPIC_API_KEY": KEY}.get, client_factory=lambda k: client)
    resp = a.chat(req(), timeout=7)
    kw = client.calls[0]
    assert kw["model"] == "claude-sonnet-5-5" and kw["system"] == "Be terse."
    assert kw["max_tokens"] == 50 and kw["timeout"] == 7 and kw["temperature"] == 0.2
    assert [m["role"] for m in kw["messages"]] == ["user", "assistant", "user"]
    assert (resp.text, resp.provider, resp.input_tokens, resp.output_tokens) == \
        ("Hello there", "anthropic", 12, 5)
    assert resp.cost_usd == pytest.approx((12 * 3.0 + 5 * 15.0) / 1e6)


def test_anthropic_json_mode_adds_hint_and_model_override():
    client = FakeAnthropic(anth_result("{}"))
    a = AnthropicAdapter(model="claude-x", env={"ANTHROPIC_API_KEY": KEY}.get,
                         client_factory=lambda k: client)
    a.chat(req(json_mode=True), 5)
    assert client.calls[0]["model"] == "claude-x"
    assert "JSON" in client.calls[0]["system"]


def test_anthropic_error_mapping_and_redaction(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)

    class E(Exception):
        def __init__(self, status, msg):
            super().__init__(msg)
            self.status_code = status

    for status, cls in [(401, AuthError), (429, RateLimitError), (400, BadRequestError),
                        (529, UnavailableError), (500, UnavailableError)]:
        client = FakeAnthropic(exc=E(status, f"bad key {KEY}"))
        a = AnthropicAdapter(client_factory=lambda k, c=client: c)
        with pytest.raises(cls) as ei:
            a.chat(req(), 5)
        assert KEY not in str(ei.value) and "REDACTED" in str(ei.value)


def test_missing_key_is_auth_error_and_not_configured():
    a = AnthropicAdapter(env={}.get, client_factory=lambda k: None)
    assert not a.is_configured()
    with pytest.raises(AuthError):
        a.chat(req(), 5)


def test_empty_response_is_retryable_unavailable():
    client = FakeAnthropic(NS(content=[], model="m", usage=None))
    a = AnthropicAdapter(env={"ANTHROPIC_API_KEY": KEY}.get, client_factory=lambda k: client)
    with pytest.raises(UnavailableError):
        a.chat(req(), 5)


# ------------------------------------------------------------------ OpenAI
class FakeHttp:
    def __init__(self, status=200, body=None, exc=None, text=""):
        self.calls, self.status, self.body, self.exc, self.text = [], status, body, exc, text

    def __call__(self, url, headers=None, json=None, timeout=None):
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        if self.exc:
            raise self.exc
        return NS(status_code=self.status, text=self.text, json=lambda: self.body)


OK_BODY = {"model": "gpt-4o-mini-2024", "choices": [{"message": {"content": "Hey"}}],
           "usage": {"prompt_tokens": 20, "completion_tokens": 3}}


def test_openai_request_and_response():
    http = FakeHttp(200, OK_BODY)
    a = OpenAIAdapter(env={"OPENAI_API_KEY": KEY}.get, http_post=http)
    resp = a.chat(req(), timeout=9)
    c = http.calls[0]
    assert c["url"] == "https://api.openai.com/v1/chat/completions" and c["timeout"] == 9
    assert c["headers"]["Authorization"] == f"Bearer {KEY}"
    p = c["json"]
    assert p["model"] == "gpt-4o-mini" and p["max_completion_tokens"] == 50
    assert [m["role"] for m in p["messages"]] == ["system", "user", "assistant", "user"]
    assert "response_format" not in p and p["temperature"] == 0.2
    assert (resp.text, resp.input_tokens, resp.output_tokens) == ("Hey", 20, 3)
    assert resp.cost_usd == pytest.approx((20 * 0.15 + 3 * 0.60) / 1e6)


def test_openai_json_mode_and_reasoning_model_has_no_temperature():
    http = FakeHttp(200, OK_BODY)
    a = OpenAIAdapter(model="o3-mini", env={"OPENAI_API_KEY": KEY}.get, http_post=http)
    a.chat(req(json_mode=True), 5)
    p = http.calls[0]["json"]
    assert p["response_format"] == {"type": "json_object"} and "temperature" not in p


@pytest.mark.parametrize("status,cls", [(401, AuthError), (429, RateLimitError),
                                        (400, BadRequestError), (503, UnavailableError)])
def test_openai_http_errors_mapped_and_redacted(status, cls):
    http = FakeHttp(status, {"error": {"message": f"Incorrect API key provided: {KEY}"}})
    a = OpenAIAdapter(env={"OPENAI_API_KEY": KEY}.get, http_post=http)
    with pytest.raises(cls) as ei:
        a.chat(req(), 5)
    assert KEY not in str(ei.value) and ei.value.status == status


def test_openai_transport_exception_and_malformed_body():
    class Timeout(Exception):
        pass
    a = OpenAIAdapter(env={"OPENAI_API_KEY": KEY}.get, http_post=FakeHttp(exc=Timeout("t/o")))
    with pytest.raises(UnavailableError):
        a.chat(req(), 5)
    a = OpenAIAdapter(env={"OPENAI_API_KEY": KEY}.get, http_post=FakeHttp(200, {"nope": 1}))
    with pytest.raises(UnavailableError, match="malformed"):
        a.chat(req(), 5)


def test_openai_default_transport_uses_requests_post(monkeypatch):
    import requests
    seen = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        seen.update(url=url, timeout=timeout)
        return NS(status_code=200, text="", json=lambda: OK_BODY)

    monkeypatch.setattr(requests, "post", fake_post)
    a = OpenAIAdapter(env={"OPENAI_API_KEY": KEY}.get)
    assert a.chat(req(), 4).text == "Hey" and seen["timeout"] == 4


# ------------------------------------------------------------------ Gemini
class FakeGenai:
    def __init__(self, resp=None, exc=None):
        self.calls, self.resp, self.exc = [], resp, exc
        self.models = NS(generate_content=self._gen)

    def _gen(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        return self.resp


def test_gemini_request_and_response():
    resp = NS(text="Bonjour", usage_metadata=NS(prompt_token_count=30,
                                                candidates_token_count=4,
                                                thoughts_token_count=6))
    client = FakeGenai(resp)
    seen = {}
    a = GeminiAdapter(env={"GEMINI_API_KEY": KEY}.get,
                      client_factory=lambda k, t: seen.update(key=k, t=t) or client)
    out = a.chat(req(json_mode=True), timeout=12)
    kw = client.calls[0]
    assert seen == {"key": KEY, "t": 12} and kw["model"] == "gemini-2.5-flash"
    assert [c["role"] for c in kw["contents"]] == ["user", "model", "user"]
    assert kw["config"]["system_instruction"] == "Be terse."
    assert kw["config"]["response_mime_type"] == "application/json"
    assert kw["config"]["max_output_tokens"] == 50
    assert (out.text, out.input_tokens, out.output_tokens) == ("Bonjour", 30, 10)


def test_gemini_error_mapping_and_redaction():
    class ApiErr(Exception):
        def __init__(self, code):
            super().__init__(f"https://g/v1?key={KEY} failed")
            self.code = code

    for code, cls in [(429, RateLimitError), (403, AuthError), (503, UnavailableError),
                      (400, BadRequestError)]:
        a = GeminiAdapter(env={"GEMINI_API_KEY": KEY}.get,
                          client_factory=lambda k, t, c=code: FakeGenai(exc=ApiErr(c)))
        with pytest.raises(cls) as ei:
            a.chat(req(), 5)
        assert KEY not in str(ei.value)


def test_gemini_tokens_estimated_when_usage_missing():
    client = FakeGenai(NS(text="x" * 40, usage_metadata=None))
    a = GeminiAdapter(env={"GEMINI_API_KEY": KEY}.get, client_factory=lambda k, t: client)
    out = a.chat(req(), 5)
    assert out.output_tokens == 10 and out.input_tokens >= 1


# ------------------------------------------------------------------ shared
def test_keys_come_from_environment_only(monkeypatch):
    for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    adapters = [AnthropicAdapter(client_factory=lambda k: None), OpenAIAdapter(),
                GeminiAdapter(client_factory=lambda k, t: None)]
    assert not any(a.is_configured() for a in adapters)
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    assert OpenAIAdapter().is_configured()


def test_unknown_model_priced_at_most_expensive_known_tier():
    a = OpenAIAdapter(model="gpt-future")
    assert a.price_for() == (2.50, 10.00)
    b = OpenAIAdapter(model="gpt-future", prices={"gpt-future": (1.0, 2.0)})
    assert b.price_for() == (1.0, 2.0)


def test_dated_model_variant_uses_prefix_price():
    a = OpenAIAdapter()
    assert a.price_for("gpt-4o-mini-2024-07-18") == (0.15, 0.60)
    assert a.price_for("gpt-4o-2024-08-06") == (2.50, 10.00)


def test_classify_exception_by_name_and_status():
    assert isinstance(classify_exception(TimeoutError("x"), "p"), UnavailableError)
    assert isinstance(classify_exception(ValueError("x"), "p"), UnavailableError)


def test_import_is_lazy():
    import subprocess
    code = ("import sys, core.providers;"
            "bad=[m for m in ('anthropic','google.genai','requests','openai') if m in sys.modules];"
            "print(bad)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         cwd=os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
    assert out.stdout.strip() == "[]", out.stdout + out.stderr


@pytest.mark.network
@pytest.mark.skipif(not os.environ.get("OPENAI_API_KEY"), reason="OPENAI_API_KEY not set")
def test_live_openai_smoke():
    out = OpenAIAdapter().chat(ChatRequest([Message("user", "Say ok")], max_tokens=5), 20)
    assert out.text
