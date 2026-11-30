"""
Anthropic adapter (Claude) over the official `anthropic` SDK.

The SDK is imported lazily inside the adapter so `import core.providers` stays
cheap and never fails on a machine without it. Key: ANTHROPIC_API_KEY only.
SDK-side retries are switched off (max_retries=0): the router owns retry policy.
"""
from __future__ import annotations

import importlib.util
import time
from typing import Any, Callable, Optional

from core.providers.base import ProviderAdapter, classify_exception, with_json_hint
from core.providers.types import ChatRequest, ChatResponse, ContentRefusedError, UnavailableError


class AnthropicAdapter(ProviderAdapter):
    name = "anthropic"
    env_var = "ANTHROPIC_API_KEY"
    default_model = "claude-sonnet-5-5"
    capabilities = frozenset({"reasoning", "code", "long_context", "vision"})
    # UNVERIFIED estimates (USD / 1M tokens); override in config "prices".
    default_prices = {
        "claude-sonnet-5-5": (3.0, 15.0),
    }

    def __init__(self, model: Optional[str] = None, prices=None, env=None,
                 client_factory: Optional[Callable[[str], Any]] = None) -> None:
        super().__init__(model, prices, env)
        self._client_factory = client_factory
        self._client: Any = None
        self._client_key = ""

    def _sdk_available(self) -> bool:
        return self._client_factory is not None or \
            importlib.util.find_spec("anthropic") is not None

    def _get_client(self, key: str) -> Any:
        if self._client is None or self._client_key != key:
            if self._client_factory is not None:
                self._client = self._client_factory(key)
            else:
                import anthropic  # lazy: heavy import
                self._client = anthropic.Anthropic(api_key=key, max_retries=0)
            self._client_key = key
        return self._client

    def build_params(self, req: ChatRequest) -> dict:
        system = with_json_hint(req.system) if req.json_mode else req.system
        params: dict = {
            "model": self.model,
            "max_tokens": req.max_tokens,
            "temperature": req.temperature,
            "messages": [{"role": m.role, "content": m.content} for m in req.messages],
        }
        if system:
            params["system"] = system
        return params

    def chat(self, req: ChatRequest, timeout: float) -> ChatResponse:
        key = self._require_key()
        params = self.build_params(req)
        t0 = time.monotonic()
        try:
            resp = self._get_client(key).messages.create(timeout=timeout, **params)
        except Exception as exc:  # noqa: BLE001 - translated, never swallowed
            raise classify_exception(exc, self.name) from None
        latency = (time.monotonic() - t0) * 1000
        if getattr(resp, "stop_reason", None) == "refusal":
            raise ContentRefusedError("the model refused this request", provider=self.name)
        text = "".join(getattr(b, "text", "") or "" for b in (resp.content or [])
                       if getattr(b, "type", "text") == "text")
        usage = getattr(resp, "usage", None)
        model = getattr(resp, "model", None) or self.model
        if not isinstance(model, str):
            model = self.model
        return self._finish(text, model, latency,
                            getattr(usage, "input_tokens", None),
                            getattr(usage, "output_tokens", None), req)
