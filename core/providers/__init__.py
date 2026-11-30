"""
Provider-neutral multi-AI layer.

    from core.providers import build_default_router, ChatRequest, Message
    router = build_default_router()
    reply = router.chat(ChatRequest([Message("user", "hello")]), verify=True)

Importing this package is cheap: vendor SDKs are imported lazily inside the
adapters, and no network or file access happens at import time. API keys come
from ANTHROPIC_API_KEY / OPENAI_API_KEY / GEMINI_API_KEY only.
"""
from core.providers.anthropic_adapter import AnthropicAdapter
from core.providers.base import ProviderAdapter
from core.providers.config import ProviderConfig, load_config
from core.providers.gemini_adapter import GeminiAdapter
from core.providers.guards import BudgetGuard, CircuitBreaker, UsageLog
from core.providers.openai_adapter import OpenAIAdapter
from core.providers.redact import redact
from core.providers.router import ProviderRouter, build_default_router
from core.providers.store import ConversationStore
from core.providers.types import (
    AuthError, BadRequestError, BudgetExceeded, ContentRefusedError, ChatRequest, ChatResponse, Message,
    ProviderError, RateLimitError, UnavailableError, Verdict,
)

__all__ = [
    "AnthropicAdapter", "AuthError", "BadRequestError", "BudgetExceeded", "ContentRefusedError", "BudgetGuard",
    "ChatRequest", "ChatResponse", "CircuitBreaker", "ConversationStore", "GeminiAdapter",
    "Message", "OpenAIAdapter", "ProviderAdapter", "ProviderConfig", "ProviderError",
    "ProviderRouter", "RateLimitError", "UnavailableError", "UsageLog", "Verdict",
    "build_default_router", "load_config", "redact",
]
