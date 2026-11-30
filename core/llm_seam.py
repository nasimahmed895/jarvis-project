"""
LLM seam for the agent stack (planner, goal engine, verification).

One tiny interface, two interchangeable backends:

    call_json(prompt, *, tier="smart", system="", schema_hint=None) -> Any | None
    call_text(prompt, *, tier="smart", system="", ...)               -> str

  * default backend  - core.gemini, called exactly as the planner always did
                       (`as_json([system, user], tier=..., timeout_ms=...)`).
  * router backend   - core.providers.ProviderRouter, selected only when
                       config/providers.json has "use_router_for_agents": true.

Both return None / "" when the model is unavailable or the reply is not JSON;
they never raise for provider trouble, so callers can fall back honestly
("manual_required", "unverified") instead of inventing an answer.

Nothing here reads config/api_keys.json. The router backend takes keys from
environment variables only (see core/providers).
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional, Protocol

DEFAULT_TIMEOUT_MS = 30_000


class Backend(Protocol):
    def json(self, prompt, *, tier: str, system: str, schema_hint: Optional[str],
             timeout_ms: int) -> Any: ...

    def text(self, prompt, *, tier: str, system: str, timeout_ms: int) -> str: ...


# ---------------------------------------------------------------- helpers
def _with_hint(prompt: str, schema_hint: Optional[str]) -> str:
    if not schema_hint:
        return prompt
    return f"{prompt}\n\nReply with ONLY JSON matching this shape:\n{schema_hint}"


def parse_json_loose(raw: str) -> Any:
    """Parse JSON out of a reply that may be fenced or wrapped in prose.
    Returns None when nothing parses."""
    raw = (raw or "").strip()
    if not raw:
        return None
    if "{" in raw and "}" in raw:
        cand = raw[raw.find("{"): raw.rfind("}") + 1]
    elif "[" in raw and "]" in raw:
        cand = raw[raw.find("["): raw.rfind("]") + 1]
    else:
        return None
    try:
        return json.loads(cand)
    except ValueError:
        return None


def _is_content_refusal(exc: BaseException) -> bool:
    try:
        from core.providers.types import ContentRefusedError
        return isinstance(exc, ContentRefusedError)
    except Exception:
        return False


# --------------------------------------------------------------- backends
class GeminiBackend:
    """Existing behaviour: core.gemini, imported lazily at call time."""

    def _contents(self, prompt, system: str):
        if isinstance(prompt, (list, tuple)):
            parts = list(prompt)
        else:
            parts = [prompt]
        return ([system] if system else []) + parts

    def json(self, prompt, *, tier, system, schema_hint, timeout_ms):
        from core import gemini as _gem
        if schema_hint and isinstance(prompt, str):
            prompt = _with_hint(prompt, schema_hint)
        _gem.clear_refusal_flag()
        out = _gem.as_json(self._contents(prompt, system), tier=tier,
                           timeout_ms=timeout_ms, default=None)
        if out is None and _gem.last_reply_refused():
            from core.providers.types import ContentRefusedError
            raise ContentRefusedError("the model refused this request", provider="gemini")
        return out

    def text(self, prompt, *, tier, system, timeout_ms):
        from core import gemini as _gem
        return _gem.text(self._contents(prompt, system), tier=tier,
                         timeout_ms=timeout_ms, default="")


class RouterBackend:
    """core.providers router. `router` may be injected (tests); otherwise the
    default router is built lazily from config/providers.json + env keys."""

    def __init__(self, router=None) -> None:
        self._router = router

    @property
    def router(self):
        if self._router is None:
            # The SHARED app router (core.providers.runtime) resolves the
            # app's own Gemini key (keychain / config) as well as env keys; a
            # private env-only router could not see it (Phase 3 finding).
            try:
                from core.providers import runtime as _rt
                self._router = _rt.get_router()
            except Exception:
                self._router = None
            if self._router is None:
                from core.providers import build_default_router
                self._router = build_default_router()
        return self._router

    def _chat(self, prompt, tier, system, timeout_ms, json_mode) -> str:
        from core.providers import ChatRequest, Message
        if isinstance(prompt, (list, tuple)):
            prompt = "\n\n".join(str(p) for p in prompt)
        req = ChatRequest([Message("user", str(prompt))], system=system or "",
                          max_tokens=2048, temperature=0.2, json_mode=json_mode,
                          task_type="reasoning" if tier == "smart" else "fast")
        try:
            return self.router.chat(req, timeout=timeout_ms / 1000.0).text or ""
        except Exception as exc:   # ProviderError text is already redacted
            if _is_content_refusal(exc):
                raise              # a model refusal is not "no answer"
            print(f"[LLMSeam] router call failed: {type(exc).__name__}: {str(exc)[:160]}")
            return ""

    def json(self, prompt, *, tier, system, schema_hint, timeout_ms):
        if isinstance(prompt, str):
            prompt = _with_hint(prompt, schema_hint)
        return parse_json_loose(self._chat(prompt, tier, system, timeout_ms, True))

    def text(self, prompt, *, tier, system, timeout_ms):
        return self._chat(prompt, tier, system, timeout_ms, False).strip()


# ------------------------------------------------------------ selection
_override: Optional[Backend] = None
_gemini = GeminiBackend()
_router_backend: Optional[RouterBackend] = None


def set_backend(backend: Optional[Backend]) -> None:
    """Force a backend (tests). `None` restores config-based selection."""
    global _override
    _override = backend


def router_vendors() -> list:
    """Vendors the AUTOMATIC router may send planner/goal prompts to. Second
    providers count only when the owner deliberately stored their key in the
    keychain (scripts/set_provider_key.py) - an OPENAI/ANTHROPIC key that is
    merely exported in the shell for other work does not opt the owner in
    (Phase 3 review M2)."""
    out = []
    try:
        from core import secrets as _sec
        if _sec.resolve_gemini_key():
            out.append("gemini")
    except Exception:
        pass
    try:
        from core.providers import runtime as _rt
        for name, entry in (("anthropic", "anthropic_api_key"), ("openai", "openai_api_key")):
            if _rt._keychain_only(entry):
                out.append(name)
    except Exception:
        pass
    return out


def _keyed_provider_count() -> int:
    return len(router_vendors())


def router_enabled() -> bool:
    """Explicit config/providers.json use_router_for_agents wins; otherwise
    automatic: the router when two or more providers have a key."""
    try:
        from core.providers.config import load_config
        flag = load_config().use_router_for_agents
        if flag is not None:
            return bool(flag)
        return _keyed_provider_count() >= 2
    except Exception:
        return False


def get_backend() -> Backend:
    global _router_backend
    if _override is not None:
        return _override
    if router_enabled():
        if _router_backend is None:
            _router_backend = RouterBackend()
        return _router_backend
    return _gemini


# ------------------------------------------------------------- public API
def call_json(prompt, *, tier: str = "smart", system: str = "",
              schema_hint: Optional[str] = None,
              timeout_ms: int = DEFAULT_TIMEOUT_MS,
              raise_refusal: bool = False) -> Any:
    """Ask the model for JSON. Returns the parsed value, or None.
    With raise_refusal=True a model content refusal is raised as
    ContentRefusedError instead of looking like "no answer" (the planner
    uses this so a refused goal closes BLOCKED, not FAILED)."""
    try:
        return get_backend().json(prompt, tier=tier, system=system,
                                  schema_hint=schema_hint, timeout_ms=timeout_ms)
    except Exception as exc:
        if raise_refusal and _is_content_refusal(exc):
            raise
        print(f"[LLMSeam] json call failed: {type(exc).__name__}: {str(exc)[:160]}")
        return None


def call_text(prompt, *, tier: str = "smart", system: str = "",
              schema_hint: Optional[str] = None,
              timeout_ms: int = DEFAULT_TIMEOUT_MS) -> str:
    """Ask the model for text. Returns the reply, or ""."""
    try:
        if schema_hint and isinstance(prompt, str):
            prompt = _with_hint(prompt, schema_hint)
        return get_backend().text(prompt, tier=tier, system=system,
                                  timeout_ms=timeout_ms) or ""
    except Exception as exc:
        print(f"[LLMSeam] text call failed: {type(exc).__name__}: {str(exc)[:160]}")
        return ""
