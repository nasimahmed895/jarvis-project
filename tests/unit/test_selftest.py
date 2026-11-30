"""Phase 3 / P3-04: the headless self-test runs green in the test
environment and never reports a skipped check as ok."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]


def _mod():
    spec = importlib.util.spec_from_file_location("selftest", ROOT / "scripts" / "selftest.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_selftest_passes_without_side_effects(tmp_path):
    m = _mod()
    rep = m.run()
    bad = [r for r in rep["results"] if r["status"] == "failed"]
    assert rep["ok"], bad
    names = {r["check"] for r in rep["results"]}
    assert {"central_policy", "approval_gate_headless", "stores_roundtrip",
            "dashboard_app", "tool_registry"} <= names


def test_a_failing_check_fails_the_run(monkeypatch):
    m = _mod()
    monkeypatch.setattr(m, "CHECKS", [("boom", lambda ctx: 1 / 0)])
    rep = m.run()
    assert not rep["ok"] and rep["results"][0]["status"] == "failed"


def test_skip_is_not_ok(monkeypatch):
    m = _mod()

    def skip(ctx):
        raise m.Skip("not here")
    monkeypatch.setattr(m, "CHECKS", [("s", skip)])
    rep = m.run()
    assert rep["summary"] == {"ok": 0, "failed": 0, "skipped": 1}
