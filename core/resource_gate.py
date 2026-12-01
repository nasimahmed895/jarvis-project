"""
core/resource_gate.py — CPU/RAM throttle for the agent worker (P1.4).

The worker dequeues ready steps on every tick. When the host is already
under load (heavy local model, full browser, concurrent user build) piling
more concurrent steps on top causes thrashing. `ResourceGate.allow()` is
the single boolean the worker checks before dequeue — False means defer
this tick without cancelling anything already inflight.

Decisions are made on `psutil.cpu_percent(interval=None)` (non-blocking;
first call after process start returns 0.0 so the gate is always open for
one bootstrap tick) and `psutil.virtual_memory().percent`. Both ceilings
are overridable via environment so an operator can tighten/loosen them
without a code change.

`adaptive_inflight()` is a pure helper that turns the same two readings into
a concurrency cap (shrinks under pressure, never below `minimum`) so an 8 GB
machine is not asked to run three heavy steps while swapping.

Env:
    JARVIS_CPU_CEILING  — percent above which to pause (default 85)
    JARVIS_RAM_CEILING  — percent above which to pause (default 90)
    JARVIS_GATE_MAX_DEFER_S — longest the gate may keep work waiting in one
                          unbroken stretch before it lets ONE tick through
                          (default 15). Load shedding must slow work down,
                          never freeze it: a task the user is waiting on
                          cannot sit pending for minutes behind a busy CPU.
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from typing import Callable

from core.logging_setup import get_logger

_log = get_logger(__name__)


def _env_float(name: str, default: float) -> float:
    try:
        v = os.environ.get(name, "")
        return float(v) if v else default
    except ValueError:
        return default


def adaptive_inflight(cpu_pct: float, ram_pct: float,
                      base: int = 3, minimum: int = 1) -> int:
    """Concurrency cap for the current load. Pure; no I/O.

    The cap is `base` while the host is comfortable and shrinks as either CPU
    or RAM (used %, i.e. psutil.virtual_memory().percent, which on macOS
    already accounts for reclaimable memory) climbs. The worse of the two
    readings decides. Result is always within [minimum, max(base, minimum)].

        pressure (max of cpu, ram)   cap
        < 60                         base
        60 .. <75                    base - 1
        75 .. <85                    base - 2
        >= 85 (or RAM >= 90)         minimum

    Garbage readings (None / NaN / negative) are treated as 0 so a broken
    probe never reduces concurrency below base.
    """
    base = max(int(base), 1)
    minimum = max(1, min(int(minimum), base))

    def _clean(v: object) -> float:
        try:
            f = float(v)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 0.0
        return f if f == f and f > 0 else 0.0   # NaN / negative -> 0

    cpu, ram = _clean(cpu_pct), _clean(ram_pct)
    pressure = max(cpu, ram)
    if pressure >= 85.0 or ram >= 90.0:
        cap = minimum
    elif pressure >= 75.0:
        cap = base - 2
    elif pressure >= 60.0:
        cap = base - 1
    else:
        cap = base
    return max(minimum, min(cap, base))


class ResourceGate:
    """Non-blocking CPU/RAM gate. A fresh instance keeps no history — the
    worker calls `allow()` once per tick and defers for a single tick when
    the gate closes.

    `cpu_fn` and `ram_fn` default to psutil probes but accept injection for
    tests. They must return a percentage (0.0–100.0)."""

    def __init__(self,
                 cpu_ceiling: float | None = None,
                 ram_ceiling: float | None = None,
                 cpu_fn: Callable[[], float] | None = None,
                 ram_fn: Callable[[], float] | None = None):
        self.cpu_ceiling = (cpu_ceiling if cpu_ceiling is not None
                            else _env_float("JARVIS_CPU_CEILING", 85.0))
        self.ram_ceiling = (ram_ceiling if ram_ceiling is not None
                            else _env_float("JARVIS_RAM_CEILING", 90.0))
        self._cpu_fn = cpu_fn or _default_cpu
        self._ram_fn = ram_fn or _default_ram
        self._last_blocked_reason: str | None = None
        self.max_defer_s = _env_float("JARVIS_GATE_MAX_DEFER_S", 15.0)
        self._blocked_since: float | None = None
        self._forced_through = 0

    def allow(self) -> bool:
        cpu = self._cpu_fn()
        ram = self._ram_fn()
        reason: str | None = None
        if cpu > self.cpu_ceiling:
            reason = f"cpu={cpu:.1f}%>{self.cpu_ceiling:.0f}%"
        elif ram > self.ram_ceiling:
            reason = f"ram={ram:.1f}%>{self.ram_ceiling:.0f}%"
        if reason is None:
            self._last_blocked_reason = None
            self._blocked_since = None
            return True
        now = time.monotonic()
        if self._blocked_since is None:
            self._blocked_since = now
            _log.info("resource_gate_blocked", extra={"reason": reason})
        elif now - self._blocked_since >= self.max_defer_s:
            # Starvation guard: deferred long enough. Let exactly one tick
            # through and restart the window, so a pegged CPU thins the
            # queue out instead of stopping it.
            self._blocked_since = now
            self._forced_through += 1
            self._last_blocked_reason = None
            _log.warning("resource_gate_starvation_release",
                         extra={"reason": reason, "max_defer_s": self.max_defer_s})
            return True
        self._last_blocked_reason = reason
        return False

    def snapshot(self) -> dict:
        """Diagnostic view of the current readings; never raises. Does not
        touch `last_blocked_reason`."""
        try:
            cpu = float(self._cpu_fn())
        except Exception:
            cpu = 0.0
        try:
            ram = float(self._ram_fn())
        except Exception:
            ram = 0.0
        return {
            "cpu_pct": cpu,
            "ram_pct": ram,
            "cpu_ceiling": self.cpu_ceiling,
            "ram_ceiling": self.ram_ceiling,
            "open": cpu <= self.cpu_ceiling and ram <= self.ram_ceiling,
            "last_blocked_reason": self._last_blocked_reason,
            "suggested_inflight": adaptive_inflight(cpu, ram),
        }

    def suggested_inflight(self, base: int = 3, minimum: int = 1) -> int:
        """`adaptive_inflight` over the live readings."""
        s = self.snapshot()
        return adaptive_inflight(s["cpu_pct"], s["ram_pct"], base, minimum)

    @property
    def last_blocked_reason(self) -> str | None:
        return self._last_blocked_reason


# psutil.cpu_percent(interval=None) measures the time since the PREVIOUS call
# anywhere in the process. The worker asks for it several times within one
# tick (suggested_inflight + allow), so each reading covered microseconds and
# came back as a spiky 0 or 100. Sample at most once per second and average
# the last few windows, so one busy instant cannot close the gate.
_CPU_MIN_INTERVAL_S = 1.0
_CPU_WINDOW = 5
_cpu_lock = threading.Lock()
_cpu_samples: deque[float] = deque(maxlen=_CPU_WINDOW)
_cpu_last_at = 0.0


def _default_cpu() -> float:
    global _cpu_last_at
    try:
        import psutil
        with _cpu_lock:
            now = time.monotonic()
            if not _cpu_samples or now - _cpu_last_at >= _CPU_MIN_INTERVAL_S:
                v = float(psutil.cpu_percent(interval=None))
                # The very first call after start is a meaningless 0.0.
                if _cpu_last_at or v:
                    _cpu_samples.append(v)
                _cpu_last_at = now
            return sum(_cpu_samples) / len(_cpu_samples) if _cpu_samples else 0.0
    except Exception:
        return 0.0


def _default_ram() -> float:
    try:
        import psutil
        return float(psutil.virtual_memory().percent)
    except Exception:
        return 0.0


# A sentinel always-open gate — used as the default inside TaskWorker so
# existing call sites that never heard of ResourceGate keep working.
class _OpenGate:
    cpu_ceiling = 100.0
    ram_ceiling = 100.0
    last_blocked_reason = None

    def allow(self) -> bool:
        return True

    def snapshot(self) -> dict:
        return {"cpu_pct": 0.0, "ram_pct": 0.0, "cpu_ceiling": 100.0,
                "ram_ceiling": 100.0, "open": True,
                "last_blocked_reason": None, "suggested_inflight": 3}

    def suggested_inflight(self, base: int = 3, minimum: int = 1) -> int:
        return max(base, minimum)


OPEN_GATE = _OpenGate()
