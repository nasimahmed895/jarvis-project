"""
Gemini adapter over the `google-genai` SDK. Key: GEMINI_API_KEY only.

This is deliberately separate from core/gemini.py (the live voice-session path,
which has its own key lookup and ladder). The provider layer is for text chat
that can be routed to any vendor; it never reads config/api_keys.json.
The SDK is imported lazily.
"""
from __future__ import annotations

import importlib.util
import time
from typing import Any, Callable, Optional

from core.providers.base import ProviderAdapter, classify_exception
from core.providers.types import (ChatRequest, ChatResponse, ContentRefusedError,
                                  RateLimitError, UnavailableError)


def _ladder_cool(model: str, err) -> None:
    """Tell core.gemini's model ladder this model is resting (quota: the
    server's retry delay or the ladder default; unavailable: short)."""
    try:
        from core import gemini as _g
        if isinstance(err, RateLimitError):
            secs = err.retry_after if err.retry_after else _g._COOLDOWN_SECONDS
        else:
            secs = _g._UNAVAILABLE_SECONDS
        _g._cool(model, float(secs))
    except Exception:
        pass


def _ladder_cooling(model: str) -> bool:
    try:
        from core import gemini as _g
        return _g._cooling(model)
    except Exception:
        return False

# Candidate finish reasons that mean "the model/safety system declined".
_GEMINI_REFUSAL_FINISH = frozenset({"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST",
                                    "SPII", "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT"})


def _gemini_refused(resp) -> bool:
    """Prompt blocked, or the (first) candidate stopped for safety."""
    try:
        fb = getattr(resp, "prompt_feedback", None)
        br = getattr(fb, "block_reason", None) if fb is not None else None
        if br:
            name = getattr(br, "name", None) or str(br).split(".")[-1]
            if "UNSPECIFIED" not in str(name).upper():
                return True
        cands = getattr(resp, "candidates", None) or []
        if cands:
            fr = getattr(cands[0], "finish_reason", None)
            name = getattr(fr, "name", None) or (str(fr).split(".")[-1] if fr else "")
            return name.upper() in _GEMINI_REFUSAL_FINISH
    except Exception:
        return False
    return False


class GeminiAdapter(ProviderAdapter):
    name = "gemini"
    env_var = "GEMINI_API_KEY"
    default_model = "gemini-2.5-flash"
    capabilities = frozenset({"fast", "cheap", "long_context", "vision", "code"})
    default_prices = {
        "gemini-2.5-flash": (0.30, 2.50),
        "gemini-2.5-flash-lite": (0.10, 0.40),
        "gemini-2.5-pro": (1.25, 10.00),
    }

    def __init__(self, model: Optional[str] = None, prices=None, env=None,
                 client_factory: Optional[Callable[[str, float], Any]] = None,
                 fallback_models: Optional[list] = None) -> None:
        super().__init__(model, prices, env)
        self._client_factory = client_factory
        # Same-vendor model fallback (P1.4) for quota/unavailable ONLY. Ids
        # here are NOT live-verified; a wrong id fails as a BadRequest and the
        # original error is reported.
        self.fallback_models = [m for m in (fallback_models or []) if m and m != self.model]

    def _sdk_available(self) -> bool:
        return self._client_factory is not None or \
            importlib.util.find_spec("google.genai") is not None

    def _make_client(self, key: str, timeout: float) -> Any:
        if self._client_factory is not None:
            return self._client_factory(key, timeout)
        from google import genai  # lazy: heavy import
        from google.genai import types as gt
        return genai.Client(api_key=key,
                            http_options=gt.HttpOptions(timeout=int(timeout * 1000)))

    def _build_call(self, req: ChatRequest) -> tuple:
        """Return (contents, config) as plain dicts, which the SDK accepts."""
        contents = [{"role": "model" if m.role == "assistant" else "user",
                     "parts": [{"text": m.content}]} for m in req.messages]
        config: dict = {"max_output_tokens": req.max_tokens,
                        "temperature": req.temperature}
        if req.system:
            config["system_instruction"] = req.system
        if req.json_mode:
            config["response_mime_type"] = "application/json"
        return contents, config

    def chat(self, req: ChatRequest, timeout: float) -> ChatResponse:
        key = self._require_key()
        contents, config = self._build_call(req)
        t0 = time.monotonic()
        first_err: Optional[Exception] = None
        resp = None
        used = self.model
        for model in [self.model] + self.fallback_models:
            if model != self.model and _ladder_cooling(model):
                continue
            try:
                client = self._make_client(key, timeout)
                resp = client.models.generate_content(
                    model=model, contents=contents, config=config)
                used = model
                break
            except Exception as exc:  # noqa: BLE001
                err = classify_exception(exc, self.name)
                if isinstance(err, (RateLimitError, UnavailableError)):
                    _ladder_cool(model, err)      # share with core.gemini's ladder
                    first_err = first_err or err
                    continue                       # next model of the SAME vendor
                if first_err is not None:
                    raise first_err from None      # e.g. fallback id unknown: report the real cause
                raise err from None
        if resp is None:
            raise first_err  # type: ignore[misc]
        if _gemini_refused(resp):
            raise ContentRefusedError("the model refused this request", provider=self.name)
        try:
            text = resp.text or ""
        except Exception as exc:  # noqa: BLE001
            raise classify_exception(exc, self.name) from None
        latency = (time.monotonic() - t0) * 1000
        usage = getattr(resp, "usage_metadata", None)
        out_tok = getattr(usage, "candidates_token_count", None)
        thoughts = getattr(usage, "thoughts_token_count", None)
        if isinstance(thoughts, int):   # thinking tokens are billed as output
            out_tok = (out_tok if isinstance(out_tok, int) else 0) + thoughts
        return self._finish(text, used, latency,
                            getattr(usage, "prompt_token_count", None), out_tok, req)
