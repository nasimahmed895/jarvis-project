"""
Process-wide wiring of the provider router for the goal engine.

    router_provider=runtime.get_router      # lazy, built once, thread-safe
    executor_provider_fn=runtime.executor_provider

Why this exists
  The goal engine verifies judged criteria with a model that is NOT the one
  that did the work. That needs a real ProviderRouter inside the running app.

Key handling (deliberate, narrow)
  Provider adapters read keys from environment variables only. The app's own
  Gemini key lives in the OS keychain / config/api_keys.json (core.gemini), so
  `app_env` lets the router see that ONE key in-process when GEMINI_API_KEY is
  not set. Nothing is written to the environment or to disk, and Anthropic /
  OpenAI keys are only ever read from the real environment.

The executor
  The agent that carries out delegated goals is the Gemini-driven app (live
  voice session + planner), so verification treats "gemini" as the executor
  and prefers any OTHER configured provider as judge. With only Gemini
  configured, judged criteria stay "same-provider" and the goal is capped at
  PARTIAL (core/verification.py) - honest, not silently self-approved.
"""
from __future__ import annotations

import os
import threading
from typing import Callable, Optional

EXECUTOR = "gemini"

_lock = threading.Lock()
_router = None
_env_fn: Optional[Callable[[str], Optional[str]]] = None


def app_env(gemini_key_fn: Optional[Callable[[], str]] = None):
    """An `env` callable for adapters: real environment first; for
    GEMINI_API_KEY only, fall back to the app's own key via `gemini_key_fn`."""
    def _get(name: str) -> Optional[str]:
        v = os.environ.get(name)
        if v:
            return v
        if name == "GEMINI_API_KEY" and gemini_key_fn is not None:
            try:
                return gemini_key_fn() or None
            except Exception:
                return None
        if name in _KEYCHAIN_NAMES:
            return _keychain_only(_KEYCHAIN_NAMES[name])
        return None
    return _get


# Second-provider keys (P1.5): environment first, then the OS KEYCHAIN only -
# never the plaintext config file. Set with `python3 scripts/set_provider_key.py`.
_KEYCHAIN_NAMES = {"ANTHROPIC_API_KEY": "anthropic_api_key",
                   "OPENAI_API_KEY": "openai_api_key"}


def _keychain_only(entry: str) -> Optional[str]:
    try:
        from core import secrets as _s
        kr = _s._try_keyring()
        if kr is None:
            return None
        v = kr.get_password(_s._SERVICE_NAME, _s._API_KEY_PREFIX + entry)
        return (v or "").strip() or None
    except Exception:
        return None


def configure(env: Optional[Callable[[str], Optional[str]]] = None) -> None:
    """Choose how keys are looked up (main.py passes `app_env(core.gemini.api_key)`)
    and drop any router built earlier."""
    global _env_fn, _router
    with _lock:
        _env_fn = env
        _router = None


def get_router():
    """The shared ProviderRouter, built on first use. Never raises: returns None
    if the provider layer cannot be built, which verification reports as
    'no judge provider is available' rather than crashing."""
    global _router
    with _lock:
        if _router is None:
            try:
                from core.providers import build_default_router
                _router = build_default_router(env=_env_fn)
            except Exception as exc:     # pragma: no cover - defensive
                print(f"[providers] router unavailable: {type(exc).__name__}: {str(exc)[:120]}")
                return None
        return _router


def set_router(router) -> None:
    """Install a ready-made router (tests, or a host that builds its own)."""
    global _router
    with _lock:
        _router = router


def executor_provider() -> str:
    return EXECUTOR


def reset() -> None:
    """Forget the router and key lookup (tests)."""
    global _router, _env_fn
    with _lock:
        _router = None
        _env_fn = None
