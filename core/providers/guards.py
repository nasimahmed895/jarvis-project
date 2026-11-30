"""
Router safety state: circuit breaker, daily budget guard, usage log.

All three take injectable clocks and paths so tests are deterministic and
never touch real files or the real time.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from core.providers.redact import redact
from core.providers.types import (
    AuthError, BadRequestError, BudgetExceeded, ProviderError, RateLimitError,
)

_MAX_COOLDOWN = 3600.0

CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"


class CircuitBreaker:
    """Per-provider cooldown. closed -> open (after a failure) -> half_open
    (cooldown elapsed: exactly ONE probe call allowed) -> closed on success or
    back to open on failure."""

    def __init__(self, cooldowns: dict[str, float],
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._cool = cooldowns
        self._clock = clock
        self._state: dict[str, str] = {}
        self._until: dict[str, float] = {}
        self._probing: set[str] = set()
        self._lock = threading.Lock()

    def state(self, name: str) -> str:
        with self._lock:
            return self._peek(name)

    def _peek(self, name: str) -> str:
        st = self._state.get(name, CLOSED)
        if st == OPEN and self._clock() >= self._until.get(name, 0.0):
            return HALF_OPEN
        return st

    def peek_available(self, name: str) -> bool:
        """Non-mutating: would allow() succeed right now?"""
        with self._lock:
            st = self._peek(name)
            return st == CLOSED or (st == HALF_OPEN and name not in self._probing)

    def allow(self, name: str) -> bool:
        with self._lock:
            st = self._peek(name)
            if st == CLOSED:
                return True
            if st == HALF_OPEN and name not in self._probing:
                self._state[name] = HALF_OPEN
                self._probing.add(name)
                return True
            return False

    def record_success(self, name: str) -> None:
        with self._lock:
            self._state[name] = CLOSED
            self._probing.discard(name)

    def record_failure(self, name: str, err: ProviderError) -> None:
        """Open the circuit for the failure class; BadRequest only frees a probe."""
        if isinstance(err, BadRequestError):
            with self._lock:
                self._probing.discard(name)
            return
        if isinstance(err, RateLimitError):
            cool = err.retry_after if err.retry_after and err.retry_after > 0 \
                else self._cool.get("quota", 300.0)
        elif isinstance(err, AuthError):
            cool = self._cool.get("auth", 600.0)
        else:
            cool = self._cool.get("unavailable", 30.0)
        cool = min(cool, _MAX_COOLDOWN)
        with self._lock:
            self._state[name] = OPEN
            self._until[name] = self._clock() + cool
            self._probing.discard(name)

    def release(self, name: str) -> None:
        """Free a probe slot without judging the provider (e.g. budget abort)."""
        with self._lock:
            self._probing.discard(name)

    def retry_in(self, name: str) -> float:
        with self._lock:
            return max(0.0, self._until.get(name, 0.0) - self._clock())


class BudgetGuard:
    """Daily USD cap with persisted counters (survives restarts).

    cap None disables the guard; cap 0 blocks every call that costs anything.
    The check is made BEFORE the call, against a worst-case estimate."""

    def __init__(self, cap_usd: Optional[float], path: Optional[Path | str] = None,
                 wall_clock: Callable[[], float] = time.time) -> None:
        self.cap = cap_usd
        self.path = Path(path) if path is not None else None
        self._wall = wall_clock
        self._lock = threading.Lock()
        self._mem = {"date": self._today(), "spent": 0.0}

    def _today(self) -> str:
        return datetime.fromtimestamp(self._wall()).date().isoformat()

    def _load(self) -> dict:
        state = self._mem
        if self.path is not None and self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("spent"), (int, float)):
                    state = {"date": str(data.get("date", "")), "spent": float(data["spent"])}
            except (OSError, ValueError):
                pass   # corrupt counter file: fall back to in-memory state
        if state["date"] != self._today():
            state = {"date": self._today(), "spent": 0.0}
        self._mem = state
        return state

    def _save(self, state: dict) -> None:
        self._mem = state
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(state), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass   # accounting must not break chat; in-memory count still holds

    def spent_today(self) -> float:
        with self._lock:
            return self._load()["spent"]

    def check(self, estimated_usd: float, provider: Optional[str] = None) -> None:
        if self.cap is None:
            return
        with self._lock:
            spent = self._load()["spent"]
        if spent + estimated_usd > self.cap:
            raise BudgetExceeded(
                f"daily budget ${self.cap:.4f} would be exceeded "
                f"(spent ${spent:.4f} + estimated ${estimated_usd:.4f})",
                provider=provider)

    def record(self, cost_usd: float) -> None:
        with self._lock:
            state = self._load()
            state["spent"] = round(state["spent"] + max(0.0, cost_usd), 8)
            self._save(state)


class UsageLog:
    """Append-only JSONL: provider/model/latency/tokens/cost/status ONLY.
    Never prompts, never responses, never keys."""

    def __init__(self, path: Optional[Path | str],
                 wall_clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path) if path is not None else None
        self._wall = wall_clock
        self._lock = threading.Lock()

    def write(self, *, provider: str, model: str, status: str,
              latency_ms: float = 0.0, input_tokens: int = 0, output_tokens: int = 0,
              cost_usd: float = 0.0, task_type: str = "", mode: str = "",
              attempt: int = 1, error: str = "") -> None:
        if self.path is None:
            return
        row = {
            "ts": datetime.fromtimestamp(self._wall()).isoformat(timespec="seconds"),
            "provider": provider, "model": model, "status": status,
            "latency_ms": round(latency_ms, 1), "input_tokens": input_tokens,
            "output_tokens": output_tokens, "cost_usd": round(cost_usd, 8),
            "task_type": task_type, "mode": mode, "attempt": attempt,
            "error": redact(error)[:80],
        }
        try:
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row) + "\n")
        except OSError:
            pass   # logging must never break a call
