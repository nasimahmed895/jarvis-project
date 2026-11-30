"""adaptive_inflight table + ResourceGate.snapshot with injected readings."""
from __future__ import annotations

import pytest

from core.resource_gate import OPEN_GATE, ResourceGate, adaptive_inflight


@pytest.mark.parametrize("cpu,ram,expected", [
    (0, 0, 3), (59.9, 59.9, 3),
    (60, 10, 2), (10, 74.9, 2),
    (75, 10, 1), (10, 84.9, 1),
    (85, 10, 1), (10, 90, 1), (100, 100, 1),
    (30, 70, 2),                      # worse of the two decides
])
def test_default_table(cpu, ram, expected):
    assert adaptive_inflight(cpu, ram) == expected


def test_base_and_minimum():
    assert adaptive_inflight(0, 0, base=5) == 5
    assert adaptive_inflight(65, 0, base=5) == 4
    assert adaptive_inflight(80, 0, base=5) == 3
    assert adaptive_inflight(95, 0, base=5) == 1
    assert adaptive_inflight(95, 0, base=5, minimum=2) == 2
    assert adaptive_inflight(80, 0, base=3, minimum=2) == 2


def test_never_outside_bounds():
    for base in (1, 2, 3, 8):
        for minimum in (1, 2, 5):
            for p in range(0, 101, 5):
                v = adaptive_inflight(p, p, base=base, minimum=minimum)
                lo = min(minimum, base)
                assert lo <= v <= base


def test_degenerate_args_clamped():
    assert adaptive_inflight(0, 0, base=0) == 1
    assert adaptive_inflight(99, 99, base=3, minimum=0) == 1


@pytest.mark.parametrize("bad", [None, float("nan"), -5, "x"])
def test_garbage_readings_do_not_throttle(bad):
    assert adaptive_inflight(bad, bad) == 3


def test_snapshot_reports_readings_and_suggestion():
    g = ResourceGate(cpu_ceiling=85, ram_ceiling=90,
                     cpu_fn=lambda: 70.0, ram_fn=lambda: 40.0)
    s = g.snapshot()
    assert s["cpu_pct"] == 70.0 and s["ram_pct"] == 40.0
    assert s["open"] is True and s["suggested_inflight"] == 2
    assert g.suggested_inflight(base=4) == 3


def test_snapshot_closed_and_probe_failure_safe():
    def boom():
        raise RuntimeError("probe")
    g = ResourceGate(cpu_ceiling=50, cpu_fn=lambda: 90.0, ram_fn=boom)
    s = g.snapshot()
    assert s["open"] is False and s["ram_pct"] == 0.0
    assert g.last_blocked_reason is None       # snapshot is read-only


def test_open_gate_has_snapshot():
    assert OPEN_GATE.snapshot()["open"] is True
    assert OPEN_GATE.suggested_inflight() == 3
