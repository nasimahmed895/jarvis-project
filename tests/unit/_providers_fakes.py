"""Shared fakes for the provider-layer tests. No network, no real clocks."""
from __future__ import annotations

from core.providers.base import ProviderAdapter
from core.providers.config import ProviderConfig
from core.providers.router import ProviderRouter
from core.providers.types import ChatRequest, ChatResponse, Message


class FakeClock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


class FakeAdapter(ProviderAdapter):
    """Plays back `script`: each item is a str (reply) or an exception to raise.
    The last item repeats once the script is exhausted."""
    env_var = "FAKE_KEY"

    def __init__(self, name, script=("ok",), caps=(), price=(1.0, 1.0), latency=100.0,
                 configured=True, model="m"):
        self.name = name
        self.capabilities = frozenset(caps)
        self.default_prices = {model: price}
        super().__init__(model=model)
        self.script = list(script)
        self.latency = latency
        self.configured = configured
        self.calls: list[ChatRequest] = []

    def is_configured(self) -> bool:
        return self.configured

    def chat(self, req, timeout):
        self.calls.append(req)
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, BaseException):
            raise item
        return self._finish(item, self.model, self.latency, 10, 10, req)


def make_req(text="hi", **kw) -> ChatRequest:
    return ChatRequest([Message("user", text)], **kw)


def make_router(adapters, clock=None, **cfg_kw):
    clock = clock or FakeClock()
    cfg = ProviderConfig(**cfg_kw)
    return ProviderRouter(adapters, cfg, clock=clock, wall_clock=clock,
                          usage_log_path=None, budget_path=None), clock


AGREE = '{"agrees": true, "issues": []}'
DISAGREE = '{"agrees": false, "issues": ["wrong date"]}'
