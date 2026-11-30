"""
OpenAI adapter over plain HTTPS (`requests`) — the `openai` SDK is not a
dependency. Key: OPENAI_API_KEY only. Endpoint: /v1/chat/completions.

The transport is injectable (`http_post`) so tests never touch the network.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Optional

from core.providers.base import ProviderAdapter, classify_exception, error_for_status, with_json_hint
from core.providers.types import ChatRequest, ChatResponse, ContentRefusedError, UnavailableError

DEFAULT_BASE_URL = "https://api.openai.com/v1"

# Reasoning-family models reject a custom temperature.
_NO_TEMPERATURE_PREFIXES = ("o1", "o3", "o4", "gpt-5")


class OpenAIAdapter(ProviderAdapter):
    name = "openai"
    env_var = "OPENAI_API_KEY"
    default_model = "gpt-4o-mini"
    capabilities = frozenset({"fast", "cheap", "code", "vision"})
    default_prices = {
        "gpt-4o-mini": (0.15, 0.60),
        "gpt-4o": (2.50, 10.00),
    }

    def __init__(self, model: Optional[str] = None, prices=None, env=None,
                 http_post: Optional[Callable[..., Any]] = None,
                 base_url: str = DEFAULT_BASE_URL) -> None:
        super().__init__(model, prices, env)
        self._http_post = http_post
        self.base_url = base_url.rstrip("/")

    def _post(self, url: str, headers: dict, payload: dict, timeout: float) -> Any:
        if self._http_post is not None:
            return self._http_post(url, headers=headers, json=payload, timeout=timeout)
        import requests  # lazy
        return requests.post(url, headers=headers, json=payload, timeout=timeout)

    def build_payload(self, req: ChatRequest) -> dict:
        system = with_json_hint(req.system) if req.json_mode else req.system
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages += [{"role": m.role, "content": m.content} for m in req.messages]
        payload: dict = {
            "model": self.model,
            "messages": messages,
            "max_completion_tokens": req.max_tokens,
        }
        if not self.model.startswith(_NO_TEMPERATURE_PREFIXES):
            payload["temperature"] = req.temperature
        if req.json_mode:
            payload["response_format"] = {"type": "json_object"}
        return payload

    @staticmethod
    def _error_message(resp: Any) -> str:
        try:
            body = resp.json()
            msg = (body.get("error") or {}).get("message") or ""
        except Exception:  # noqa: BLE001
            msg = ""
        if not msg:
            msg = (getattr(resp, "text", "") or "")[:200]
        return f"HTTP {resp.status_code}: {msg}"[:300]

    def chat(self, req: ChatRequest, timeout: float) -> ChatResponse:
        key = self._require_key()
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        t0 = time.monotonic()
        try:
            resp = self._post(f"{self.base_url}/chat/completions", headers,
                              self.build_payload(req), timeout)
        except Exception as exc:  # noqa: BLE001
            raise classify_exception(exc, self.name) from None
        latency = (time.monotonic() - t0) * 1000
        status = getattr(resp, "status_code", 0)
        if not isinstance(status, int) or not 200 <= status < 300:
            raise error_for_status(status if isinstance(status, int) else None,
                                   self._error_message(resp), self.name, resp)
        try:
            body = resp.json()
            choice = body["choices"][0]
            if choice["message"].get("refusal") or choice.get("finish_reason") == "content_filter":
                raise ContentRefusedError("the model refused this request", provider=self.name)
            text = choice["message"].get("content") or ""
            usage = body.get("usage") or {}
            model = body.get("model") or self.model
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise UnavailableError("malformed response from OpenAI",
                                   provider=self.name) from None
        return self._finish(text, model if isinstance(model, str) else self.model,
                            latency, usage.get("prompt_tokens"),
                            usage.get("completion_tokens"), req)
