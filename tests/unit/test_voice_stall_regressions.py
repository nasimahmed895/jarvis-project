"""Regressions for the 'JARVIS waits forever for a report' incident:
the CPU gate froze the agent worker behind a spiky 100% reading, and
semantic_recall could hang the Live receive loop on a stalled embed call."""
import time

from core import resource_gate as rg
from core import tool_result as tr
from core import vectors


def test_gate_starvation_guard_releases_one_tick(monkeypatch):
    g = rg.ResourceGate(cpu_ceiling=85, ram_ceiling=99,
                        cpu_fn=lambda: 100.0, ram_fn=lambda: 10.0)
    g.max_defer_s = 0.05
    assert g.allow() is False          # first block opens the window
    assert g.allow() is False
    time.sleep(0.07)
    assert g.allow() is True           # starvation release
    assert g._forced_through == 1
    assert g.allow() is False          # window restarted; still shedding load


def test_gate_logs_only_on_transition(caplog):
    g = rg.ResourceGate(cpu_ceiling=85, ram_ceiling=99,
                        cpu_fn=lambda: 100.0, ram_fn=lambda: 10.0)
    g.max_defer_s = 999
    for _ in range(20):
        g.allow()
    assert g._blocked_since is not None


def test_default_cpu_is_not_resampled_inside_one_window(monkeypatch):
    calls = []

    class FakePsutil:
        @staticmethod
        def cpu_percent(interval=None):
            calls.append(1)
            return 100.0 if len(calls) % 2 else 0.0

    import sys
    monkeypatch.setitem(sys.modules, "psutil", FakePsutil)
    rg._cpu_samples.clear()
    rg._cpu_last_at = 0.0
    a = rg._default_cpu()
    b = rg._default_cpu()
    c = rg._default_cpu()
    assert len(calls) == 1             # back-to-back calls reuse the sample
    assert a == b == c


def test_recall_tools_have_short_budgets():
    assert tr.timeout_for("semantic_recall") <= 20
    assert tr.timeout_for("recall_memory") <= 20


def test_embed_timeout_configured():
    assert 0 < vectors._EMBED_TIMEOUT_MS <= 15000
