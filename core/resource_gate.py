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
"""
from __future__ import annotations

import os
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

    def allow(self) -> bool:
        cpu = self._cpu_fn()
        ram = self._ram_fn()
        if cpu > self.cpu_ceiling:
            self._last_blocked_reason = f"cpu={cpu:.1f}%>{self.cpu_ceiling:.0f}%"
            _log.info("resource_gate_blocked", extra={"reason": self._last_blocked_reason})
            return False
        if ram > self.ram_ceiling:
            self._last_blocked_reason = f"ram={ram:.1f}%>{self.ram_ceiling:.0f}%"
            _log.info("resource_gate_blocked", extra={"reason": self._last_blocked_reason})
            return False
        self._last_blocked_reason = None
        return True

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


def _default_cpu() -> float:
    try:
        import psutil
        return float(psutil.cpu_percent(interval=None))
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
