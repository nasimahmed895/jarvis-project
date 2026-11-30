"""
Live-model integration harness (cycle 2, L1/L2).

These tests call REAL provider APIs and cost money, so they run only when
  JARVIS_LIVE=1   AND   at least one of GEMINI_API_KEY / ANTHROPIC_API_KEY /
                        OPENAI_API_KEY is available.
Keys come from the environment, or from a dotenv-style file named by
  JARVIS_LIVE_ENV_FILE        (KEY=VALUE lines; keep it OUTSIDE the repo)
and are copied into this test process's os.environ only - never printed,
never written anywhere. Spend is capped by a router-level budget
(JARVIS_LIVE_BUDGET_USD, default 0.50). Every real call is recorded (provider,
model, latency, tokens, cost - no prompts, no keys) to
  JARVIS_LIVE_EVIDENCE   default .claude/project/reports/live_evidence.jsonl
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
KEYS = ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY")
EVIDENCE = Path(os.environ.get("JARVIS_LIVE_EVIDENCE",
                               ROOT / ".claude/project/reports/live_evidence.jsonl"))


def _load_env_file() -> None:
    path = os.environ.get("JARVIS_LIVE_ENV_FILE")
    if not path:
        return
    try:
        for line in Path(path).expanduser().read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip().removeprefix("export ").strip()
            v = v.strip().strip('"').strip("'")
            if k in KEYS and v and not os.environ.get(k):
                os.environ[k] = v
    except OSError:
        pass


_load_env_file()


def available_providers() -> list:
    from core.providers import build_default_router
    r = build_default_router()
    return [n for n, st in r.provider_status().items() if st["configured"]]


def pytest_collection_modifyitems(config, items):
    live_on = os.environ.get("JARVIS_LIVE") == "1"
    have = [k for k in KEYS if os.environ.get(k)]
    reason = None
    if not live_on:
        reason = "live tests disabled (set JARVIS_LIVE=1 to spend real API credit)"
    elif not have:
        reason = "no provider API key available (GEMINI_API_KEY / ANTHROPIC_API_KEY / OPENAI_API_KEY)"
    for item in items:
        if "tests/live" in str(item.fspath).replace("\\", "/"):
            item.add_marker(pytest.mark.live)
            if reason:
                item.add_marker(pytest.mark.skip(reason=reason))


def record(event: str, **fields) -> None:
    """Append one evidence line. Never include prompts or keys."""
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event, **fields}
    with EVIDENCE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, default=str) + "\n")


@pytest.fixture(scope="session")
def live_router(tmp_path_factory):
    from core.providers import ProviderConfig, build_default_router
    base = tmp_path_factory.mktemp("live")
    cfg = ProviderConfig(daily_budget_usd=float(os.environ.get("JARVIS_LIVE_BUDGET_USD", "0.50")),
                         max_attempts=2)
    router = build_default_router(cfg, usage_log_path=base / "usage.jsonl",
                                  budget_path=base / "budget.json")
    router._live_usage_path = base / "usage.jsonl"
    yield router
    # copy per-call usage (no prompts) into the evidence log
    try:
        for ln in (base / "usage.jsonl").read_text(encoding="utf-8").splitlines():
            record("provider_call", **json.loads(ln))
    except OSError:
        pass
    record("session_spend", spent_usd=round(router.spent_today(), 6))
