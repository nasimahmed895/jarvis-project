"""
ProviderAdapter — the one interface every vendor adapter implements.

An adapter owns exactly three things: how to authenticate (an environment
variable, never a file), how to translate a ChatRequest into the vendor's wire
format, and how to translate failures into the neutral error hierarchy. It does
NOT retry, rotate, budget or log — that is the router's job, so adapters stay
small, independent of each other, and trivially fakeable in tests.

Prices are USD per 1,000,000 tokens (input, output). They are an ESTIMATE used
for the budget guard and the usage log, not an invoice; every table can be
overridden from config/providers.json because vendors change prices.
"""
from __future__ import annotations

import re

import os
from abc import ABC, abstractmethod
from typing import Callable, Mapping, Optional

from core.providers.redact import redact
from core.providers.types import (
    AuthError, BadRequestError, ChatRequest, ChatResponse, ProviderError,
    RateLimitError, UnavailableError,
)

# Used only when a model has no known price AND the table is empty.
_FALLBACK_PRICE = (10.0, 50.0)

# ~4 characters per token is the standard rough estimate for English text.
_CHARS_PER_TOKEN = 4


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // _CHARS_PER_TOKEN)


def classify_exception(exc: BaseException, provider: str) -> ProviderError:
    """Map any SDK / transport exception to the neutral hierarchy.

    Works by duck-typing (`status_code` / `code` attributes and class names) so
    it needs no vendor import and behaves the same for all three SDKs.
    """
    if isinstance(exc, ProviderError):
        return exc
    status = getattr(exc, "status_code", None)
    if not isinstance(status, int):
        status = getattr(exc, "code", None)
    if not isinstance(status, int):
        status = None
    msg = f"{type(exc).__name__}: {exc}"[:300]
    return error_for_status(status, msg, provider, exc)


_RETRY_PATTERNS = (
    re.compile(r"retry[_ ]?delay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s", re.I),   # Gemini: retryDelay: '12s'
    re.compile(r"retry (?:in|after) (\d+(?:\.\d+)?)\s*(?:s|sec|seconds)\b", re.I),
)


def retry_after_from_text(text: str) -> Optional[float]:
    """Server-suggested wait in seconds from an error body (Gemini puts it in
    the error details, not a header). Bounded to 1 h; None when absent."""
    for pat in _RETRY_PATTERNS:
        m = pat.search(text or "")
        if m:
            try:
                return max(0.0, min(float(m.group(1)), 3600.0))
            except ValueError:
                return None
    return None


def error_for_status(status: Optional[int], message: str, provider: str,
                     exc: Optional[BaseException] = None) -> ProviderError:
    kw = {"provider": provider, "status": status}
    if status in (401, 403):
        return AuthError(message, **kw)
    if status == 429:
        retry_after = None
        headers = getattr(getattr(exc, "response", None), "headers", None)
        if headers:
            try:
                retry_after = float(headers.get("retry-after"))
            except (TypeError, ValueError):
                retry_after = None
        if retry_after is None:
            retry_after = retry_after_from_text(f"{message} {exc or ''}")
        return RateLimitError(message, retry_after=retry_after, **kw)
    if status in (400, 404, 413, 422):
        return BadRequestError(message, **kw)
    # 408, 5xx, 529 (overloaded), timeouts, connection resets, unknown failures.
    return UnavailableError(message, **kw)


class ProviderAdapter(ABC):
    """Base class for vendor adapters."""

    name: str = ""
    env_var: str = ""
    default_model: str = ""
    capabilities: frozenset = frozenset()
    # model id -> (input USD per 1M tokens, output USD per 1M tokens)
    default_prices: Mapping[str, tuple] = {}

    def __init__(self, model: Optional[str] = None,
                 prices: Optional[Mapping[str, tuple]] = None,
                 env: Optional[Callable[[str], Optional[str]]] = None) -> None:
        self.model = model or self.default_model
        self.prices: dict[str, tuple] = {**self.default_prices, **(prices or {})}
        self._env = env or os.environ.get

    # -- configuration -------------------------------------------------------
    def api_key(self) -> str:
        """The key from the environment ONLY. Never log or return it to callers."""
        return (self._env(self.env_var) or "").strip()

    def is_configured(self) -> bool:
        return bool(self.api_key()) and self._sdk_available()

    def _sdk_available(self) -> bool:
        return True

    # -- cost ----------------------------------------------------------------
    def price_for(self, model: Optional[str] = None) -> tuple:
        model = model or self.model
        if model in self.prices:
            return tuple(self.prices[model])
        # Vendors answer with dated variants ("gpt-4o-mini-2024-07-18"): price
        # them at the longest known model id that prefixes the reported one.
        for known in sorted(self.prices, key=len, reverse=True):
            if model.startswith(known):
                return tuple(self.prices[known])
        if self.prices:   # unknown model: assume the most expensive known tier
            return max(self.prices.values(), key=lambda p: p[0] + p[1])
        return _FALLBACK_PRICE

    def cost_usd(self, input_tokens: int, output_tokens: int,
                 model: Optional[str] = None) -> float:
        pin, pout = self.price_for(model)
        return (input_tokens * pin + output_tokens * pout) / 1_000_000

    def estimate_input_tokens(self, req: ChatRequest) -> int:
        chars = len(req.system) + sum(len(m.content) for m in req.messages)
        return estimate_tokens("x" * chars)

    def estimate_cost(self, req: ChatRequest) -> float:
        """Worst-case cost: estimated input plus the full max_tokens output."""
        return self.cost_usd(self.estimate_input_tokens(req), req.max_tokens)

    # -- the work ------------------------------------------------------------
    @abstractmethod
    def chat(self, req: ChatRequest, timeout: float) -> ChatResponse:
        """Perform one call. Raise only ProviderError subclasses.

        Redaction: messages must never contain the key; ProviderError redacts
        at construction, and adapters build messages from classify_exception.
        """

    def _require_key(self) -> str:
        key = self.api_key()
        if not key:
            raise AuthError(f"{self.env_var} is not set", provider=self.name)
        return key

    def _finish(self, text: str, model: str, latency_ms: float,
                in_tok: Optional[int], out_tok: Optional[int],
                req: ChatRequest) -> ChatResponse:
        if not text or not text.strip():
            raise UnavailableError("empty response from provider", provider=self.name)
        in_tok = in_tok if isinstance(in_tok, int) else self.estimate_input_tokens(req)
        out_tok = out_tok if isinstance(out_tok, int) else estimate_tokens(text)
        return ChatResponse(
            text=text, provider=self.name, model=model,
            latency_ms=round(latency_ms, 1),
            input_tokens=in_tok, output_tokens=out_tok,
            cost_usd=self.cost_usd(in_tok, out_tok, model),
        )


JSON_SYSTEM_HINT = "Respond with a single valid JSON object only, no prose and no code fences."


def with_json_hint(system: str) -> str:
    return f"{system}\n\n{JSON_SYSTEM_HINT}".strip()


__all__ = ["ProviderAdapter", "classify_exception", "error_for_status",
           "estimate_tokens", "with_json_hint", "redact"]
