"""Cycle 2 / G1 — the real provider router is wired into goal verification."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from core import goals, verification
from core.goal_store import GoalRun
from core.providers import ProviderRouter, runtime
from tests.unit._providers_fakes import FakeAdapter, make_router

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    runtime.reset()
    yield
    runtime.reset()


def test_app_env_prefers_real_environment(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "env-key")
    assert runtime.app_env(lambda: "app-key")("GEMINI_API_KEY") == "env-key"


def test_app_env_bridges_only_the_gemini_key():
    env = runtime.app_env(lambda: "app-key")
    assert env("GEMINI_API_KEY") == "app-key"
    assert env("ANTHROPIC_API_KEY") is None            # never invented
    assert env("OPENAI_API_KEY") is None


def test_app_env_survives_a_broken_key_source():
    def boom():
        raise RuntimeError("keychain locked")
    assert runtime.app_env(boom)("GEMINI_API_KEY") is None


def test_app_env_never_writes_the_environment():
    import os
    runtime.app_env(lambda: "app-key")("GEMINI_API_KEY")
    assert "GEMINI_API_KEY" not in os.environ


def test_get_router_is_built_once_and_sees_the_app_gemini_key():
    pytest.importorskip("google.genai")
    runtime.configure(env=runtime.app_env(lambda: "app-key"))
    r1, r2 = runtime.get_router(), runtime.get_router()
    assert isinstance(r1, ProviderRouter) and r1 is r2
    st = r1.provider_status()
    assert set(st) == {"gemini", "anthropic", "openai"}
    assert st["gemini"]["configured"] is True          # SDK present + app key
    assert st["anthropic"]["configured"] is False      # no env key


def test_only_gemini_configured_means_no_independent_judge():
    pytest.importorskip("google.genai")
    runtime.configure(env=runtime.app_env(lambda: "app-key"))
    judges, independent = verification.pick_judges(runtime.get_router(), runtime.executor_provider())
    assert judges == ["gemini"] and independent is False


def test_second_provider_key_makes_judge_independent(monkeypatch):
    pytest.importorskip("google.genai")
    pytest.importorskip("anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    runtime.configure(env=runtime.app_env(lambda: "app-key"))
    judges, independent = verification.pick_judges(runtime.get_router(), runtime.executor_provider())
    assert independent is True and "gemini" not in judges and "anthropic" in judges


def test_executor_is_the_gemini_driven_app():
    assert runtime.executor_provider() == "gemini"


def _judged_run():
    c = goals.Criterion("c1", "The saved report states the Q3 revenue is 4.2M", "judged")
    return GoalRun(id=1, goal="g", status="verifying", criteria=[c],
                   executor_provider="gemini")


REPLY = json.dumps({"passed": True, "evidence": "report says Q3 revenue is 4.2M", "confidence": 0.95})


def test_installed_router_drives_independent_judgement_end_to_end():
    gem, ant = FakeAdapter("gemini", ["EXECUTOR MUST NOT JUDGE"]), FakeAdapter("anthropic", [REPLY])
    router, _ = make_router([gem, ant], order=["gemini", "anthropic"])
    runtime.set_router(router)
    run = _judged_run()
    # a judged-only goal has no outcome-anchored criterion, so it can never be "completed"
    out = verification.verify_goal(run, executor_provider=runtime.executor_provider(),
                                   router=runtime.get_router(),
                                   observations="Q3 revenue is 4.2M")
    assert gem.calls == [] and len(ant.calls) == 1
    r = out.results["c1"]
    assert r.status == "verified" and r.verified_by == "independent-provider"
    assert r.verifier == "judge:anthropic"


def test_single_provider_is_capped_without_owner_consent():
    gem = FakeAdapter("gemini", [REPLY])
    router, _ = make_router([gem], order=["gemini"])
    runtime.set_router(router)
    out = verification.verify_goal(_judged_run(), executor_provider="gemini",
                                   router=runtime.get_router(), observations="Q3 revenue is 4.2M")
    assert out.results["c1"].verified_by == "same-provider"
    assert out.capped is True and out.status == "partial"


# ---- main.py really passes the router (the wiring that was `None` before)
def test_main_wires_router_and_executor_into_the_goal_runner():
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "router_provider=None" not in src
    assert "router_provider=_gr_prov.get_router" in src
    assert "executor_provider_fn=_gr_prov.executor_provider" in src
    assert "_gr_prov.configure(env=_gr_prov.app_env(_gr_gem.api_key))" in src


def test_goal_runner_resolves_the_shared_router_lazily():
    from core.goal_runner import GoalRunner
    r, _ = make_router([FakeAdapter("a", ["x"])])
    runtime.set_router(r)
    gr = GoalRunner(None, router_provider=runtime.get_router,
                    executor_provider_fn=runtime.executor_provider)
    assert gr._router() is r
    assert gr._executor_provider() == "gemini"
