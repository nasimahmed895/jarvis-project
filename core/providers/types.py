"""
Provider-neutral value types and the error hierarchy.

Nothing here knows about any vendor SDK. Adapters translate to and from these
types; the router and the conversation store only ever see these types, which
is what lets one conversation move between providers without losing context.

Error semantics (consumed by the router):
    RateLimitError    retryable   quota / 429 — circuit opens for minutes
    UnavailableError  retryable   5xx / timeout / network — circuit opens briefly
    AuthError         not retry   bad or missing key — provider is skipped
    BadRequestError   not retry   the request itself is wrong — raised at once
    BudgetExceeded    not retry   the daily USD cap would be crossed
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from core.providers.redact import redact

VALID_ROLES = ("user", "assistant")


@dataclass(frozen=True)
class Message:
    """One turn. `role` is "user" or "assistant"; the system prompt is separate."""
    role: str
    content: str

    def __post_init__(self) -> None:
        if self.role not in VALID_ROLES:
            raise ValueError(f"role must be one of {VALID_ROLES}, got {self.role!r}")
        if not isinstance(self.content, str):
            raise TypeError("content must be a string")


@dataclass
class ChatRequest:
    messages: list[Message]
    system: str = ""
    max_tokens: int = 1024
    temperature: float = 0.7
    json_mode: bool = False
    task_type: str = "general"

    def __post_init__(self) -> None:
        if not self.messages:
            raise ValueError("ChatRequest needs at least one message")
        if self.max_tokens < 1:
            raise ValueError("max_tokens must be >= 1")
        if not 0.0 <= self.temperature <= 2.0:
            raise ValueError("temperature must be within 0..2")


@dataclass
class Verdict:
    """Outcome of a cross-verification. `agrees` is None when unverified."""
    status: str                      # "agree" | "disagree" | "unverified"
    agrees: Optional[bool] = None
    issues: list[str] = field(default_factory=list)
    reviewer: Optional[str] = None   # provider name that reviewed
    reviewer_model: Optional[str] = None


@dataclass
class ChatResponse:
    text: str
    provider: str
    model: str
    latency_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    attempts: int = 1
    verdict: Optional[Verdict] = None   # set only when verify=True was requested


class ProviderError(Exception):
    """Base error. The message is redacted at construction: it is safe to log."""
    default_retryable = False

    def __init__(self, message: str = "", *, retryable: Optional[bool] = None,
                 provider: Optional[str] = None, status: Optional[int] = None,
                 retry_after: Optional[float] = None) -> None:
        self.message = redact(message)
        super().__init__(self.message)
        self.retryable = self.default_retryable if retryable is None else retryable
        self.provider = provider
        self.status = status
        self.retry_after = retry_after
        self.errors: list["ProviderError"] = []   # set when several providers failed


class RateLimitError(ProviderError):
    default_retryable = True


class UnavailableError(ProviderError):
    default_retryable = True


class AuthError(ProviderError):
    default_retryable = False


class BadRequestError(ProviderError):
    default_retryable = False


class ContentRefusedError(BadRequestError):
    """The MODEL declined the request (safety stop / refusal), as opposed to
    the provider being unavailable. It is a BadRequestError so the router
    raises it immediately: falling back to another vendor would be shopping
    for a model that agrees, i.e. bypassing the refusal (Phase 1 / P1.1).
    It also does not open the circuit breaker: the provider is healthy."""
    default_retryable = False


class BudgetExceeded(ProviderError):
    default_retryable = False
