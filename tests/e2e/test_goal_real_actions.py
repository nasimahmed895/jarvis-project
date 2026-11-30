"""
Cycle 2 / G2 end-to-end through the REAL action handlers.

REAL TaskWorker + tasks/approval/goal sqlite stores + GoalRunner + verification,
and the REAL `finance`, `crm`, `browser_control` handlers dispatched through
the REAL ActionRegistry via `core.worker.run_in_thread` (the same path
main._agent_dispatch uses). Only the LLM backend and the judge providers are
fakes. Assertions are on the stored finance/CRM rows.
"""
from __future__ import annotations

import json
import time

import pytest

from core import confirm, goals, tasks
from core import crm as core_crm
from core import finance as core_fin
from core.action_loader import ActionRecord, ActionRegistry, _validate
from core.worker import run_in_thread
from tests.e2e.test_goal_delegation import (  # noqa: F401  (env is a fixture)
    DECLS, FakeTools, env, not_completed, script, wait_until,
)
from tests.unit._providers_fakes import FakeAdapter, make_router

pytestmark = pytest.mark.e2e

REAL_DECLS = [{"name": n, "description": f"{n} tool"} for n in
              ("finance", "crm", "browser_control", "probe")]


class ObservationJudge(FakeAdapter):
    """A judge that actually reads the OBSERVATIONS it is shown: it passes the
    criterion only if the observations contain `needle` (a real model would be
    expected to do the same), so a denied / failed step cannot be 'approved'."""

    def __init__(self, name, needle):
        super().__init__(name, ["unused"])
        self.needle = needle

    def chat(self, req, timeout):
        self.calls.append(req)
        obs = req.messages[-1].content.split("<<<OBSERVATIONS", 1)[-1]
        ok = self.needle.lower() in obs.lower()
        reply = json.dumps({"passed": ok, "confidence": 0.95,
                            "evidence": (f"observations contain {self.needle!r}" if ok
                                         else f"observations do not contain {self.needle!r}")})
        return self._finish(reply, self.model, self.latency, 10, 10, req)


class RealDispatch:
    """Async dispatcher over the real ActionRegistry (same call shape as
    main._agent_dispatch: blocking handler, run in a thread WITH context)."""

    def __init__(self, registry):
        self.registry, self.calls, self.seen = registry, [], {}

    async def __call__(self, tool, args):
        self.calls.append((tool, dict(args)))
        return await run_in_thread(
            lambda: self.registry.run(tool, dict(args), {"player": None, "speak": None}))


def build_registry(*modules):
    import actions.browser_control, actions.crm, actions.finance  # noqa: F401
    recs = {}
    for mod in modules:
        rec = _validate(mod, mod.__name__)
        assert rec.valid, rec.error
        recs[rec.name] = rec
    return ActionRegistry(recs, lambda m: None)


@pytest.fixture
def real(env, tmp_path, monkeypatch):
    import actions.browser_control as bc
    import actions.crm as act_crm
    import actions.finance as act_fin
    core_fin.connect(tmp_path / "fin.sqlite")
    core_crm.connect(tmp_path / "crm.sqlite")
    act_fin._CONNECTED = act_crm._CONNECTED = True

    seen = {}

    def probe(parameters=None):
        seen["trust_in_tool"] = bc._trust_me()
        seen["autonomous"] = confirm.in_autonomous_step()
        return "probed"
    probe_mod = type("M", (), {"TOOL": {"name": "probe", "description": "probe",
                                        "parameters": {"type": "OBJECT"}, "handler": probe}})
    reg = build_registry(act_fin, act_crm, bc, probe_mod)
    env.tools = RealDispatch(reg)
    env.seen = seen
    # in-memory trust config (never the real api_keys.json)
    cfg = {"jarvis_trust_me": True}
    import actions.screen_processor as sp
    monkeypatch.setattr(sp, "_load_config", lambda: dict(cfg))
    monkeypatch.setattr(sp, "_save_config_key", lambda k, v: cfg.__setitem__(k, v))
    env.cfg = cfg
    return env


def finance_plan(args, tool="finance"):
    return {"plan": [{"id": 1, "verb": "delete the expense", "tool": tool,
                      "args": args, "deps": [], "verify": None}]}


JUDGED = {"text": "The finance tool reported that expense 1 was deleted", "kind": "judged"}


def start_goal(real, plan, criteria, *, judge=True, needle="Deleted expense #1"):
    adapters = [FakeAdapter("gemini", ["EXECUTOR MUST NOT JUDGE"]),
                ObservationJudge("anthropic", needle)] if judge else [FakeAdapter("gemini", ["x"])]
    router, _ = make_router(adapters, order=[a.name for a in adapters])
    runner = real.make_runner(real.store, router_provider=lambda: router,
                              declarations_provider=lambda: list(REAL_DECLS),
                              executor_provider_fn=lambda: "gemini")
    real.runner = runner
    script(real, {"criteria": criteria}, plan)
    real.start_worker(listener=runner.on_task_terminal)
    run = runner.delegate("Delete the stale expense")
    return runner, run, adapters


def _park(run):
    tid = run.task_ids[0]
    wait_until(lambda: any(s["status"] == "awaiting_user" for s in tasks.task_steps(tid)),
               what="finance step to park")
    return tid


# ---------------------------------------------------------------- finance
def test_finance_delete_goal_runs_only_after_owner_approves_then_completes(real):
    eid = core_fin.add_expense(42.5, category="food", merchant="Cafe", date="2026-11-04")
    runner, run, adapters = start_goal(
        real, finance_plan({"action": "delete_expense", "id": eid}), [JUDGED])
    assert run.feasibility.needs_approval, "LVL3 finance step must be flagged before it starts"
    _park(run)

    time.sleep(1.2)                                           # worker sweeps: still parked
    assert core_fin.get_expense(eid) is not None              # NOT deleted yet
    assert real.store.get(run.id).status == "executing"
    assert not_completed(runner.report(run.id))

    confirm.resolve(True, token=confirm.pending_token())                                     # owner accepts on the HUD
    done = real.wait_closed(run.id)
    assert core_fin.get_expense(eid) is None                  # really deleted
    assert done.status == "completed"
    assert done.results["c1"].verified_by == "independent-provider"
    assert adapters[0].calls == [] and len(adapters[1].calls) == 1   # judge != executor
    assert runner.report(run.id).startswith("# COMPLETED:")


def test_finance_delete_goal_denied_keeps_data_and_is_not_completed(real):
    eid = core_fin.add_expense(42.5, category="food", merchant="Cafe", date="2026-11-04")
    runner, run, _ = start_goal(
        real, finance_plan({"action": "delete_expense", "id": eid}), [JUDGED])
    _park(run)
    confirm.resolve(False)
    done = real.wait_closed(run.id)
    assert core_fin.get_expense(eid) is not None              # data intact
    assert done.status == "blocked"
    rep = runner.report(run.id)
    assert not_completed(rep) and "user denied" in rep


def test_finance_delete_goal_cancelled_while_waiting_never_deletes(real):
    eid = core_fin.add_expense(42.5, category="food", merchant="Cafe", date="2026-11-04")
    runner, run, _ = start_goal(
        real, finance_plan({"action": "delete_expense", "id": eid}), [JUDGED])
    _park(run)
    done = runner.cancel(run.id)
    assert done.status == "cancelled"
    confirm.resolve(True, token=confirm.pending_token())                                     # late click
    time.sleep(0.6)
    assert core_fin.get_expense(eid) is not None
    assert real.store.get(run.id).status == "cancelled"


def test_finance_delete_goal_without_a_hud_does_not_delete_or_complete(real):
    confirm.bind(show=None, hide=None)
    confirm._show_cb = None                                   # headless: nobody can approve
    eid = core_fin.add_expense(42.5, category="food", merchant="Cafe", date="2026-11-04")
    runner, run, _ = start_goal(
        real, finance_plan({"action": "delete_expense", "id": eid}),
        [{"text": "The finance tool reported Deleted expense #1", "kind": "deterministic",
          "spec": {"kind": "result_contains", "text": "Deleted expense #1"}},
         JUDGED], judge=True)
    done = real.wait_closed(run.id)
    assert core_fin.get_expense(eid) is not None
    assert done.status != "completed"
    assert not_completed(runner.report(run.id))


def test_crm_delete_and_bill_payment_goals_are_gated_the_same_way(real):
    cid = core_crm.add_contact("Ada Lovelace", email="ada@example.com")
    runner, run, _ = start_goal(
        real, finance_plan({"action": "delete_contact", "id": cid}, tool="crm"),
        [{"text": "The CRM tool reported that contact 1 was deleted", "kind": "judged"}],
        needle="Deleted contact #1")
    _park(run)
    assert core_crm.get_contact(cid) is not None
    confirm.resolve(False)
    real.wait_closed(run.id)
    assert core_crm.get_contact(cid) is not None


# ------------------------------------------------- trust mode in unattended steps
def test_trust_mode_is_ignored_inside_a_real_worker_step(real):
    """The worker-step marker must reach the tool THREAD (run_in_thread)."""
    assert real.cfg["jarvis_trust_me"] is True
    import actions.browser_control as bc
    assert bc._trust_me() is True                             # interactive: trust applies
    runner, run, _ = start_goal(
        real, {"plan": [{"id": 1, "verb": "probe", "tool": "probe", "args": {},
                         "deps": [], "verify": None}]},
        [{"text": "The probe tool reported probed", "kind": "deterministic",
          "spec": {"kind": "result_contains", "text": "probed"}}], judge=False)
    real.wait_closed(run.id)
    assert real.seen == {"trust_in_tool": False, "autonomous": True}


def test_a_goal_step_cannot_turn_trust_mode_on(real, monkeypatch):
    import actions.browser_control as bc
    monkeypatch.setattr(bc, "_gate_permission", lambda *a, **k: None)   # consent satisfied
    real.cfg["jarvis_trust_me"] = False
    runner, run, _ = start_goal(
        real, {"plan": [{"id": 1, "verb": "enable trust", "tool": "browser_control",
                         "args": {"action": "trust_me", "mode": "on"},
                         "deps": [], "verify": None}]},
        [{"text": "The browser tool reported Trust mode on", "kind": "deterministic",
          "spec": {"kind": "result_contains", "text": "Trust mode on"}}], judge=False)
    done = real.wait_closed(run.id)
    assert real.cfg["jarvis_trust_me"] is False               # never persisted
    assert done.status != "completed"
    assert not_completed(runner.report(run.id))


def test_run_in_thread_propagates_the_step_context_unlike_run_in_executor():
    import asyncio

    async def main():
        loop = asyncio.get_running_loop()
        with confirm.step_scope(5):
            via_helper = await run_in_thread(confirm.in_autonomous_step)
            via_executor = await loop.run_in_executor(None, confirm.in_autonomous_step)
        return via_helper, via_executor
    assert asyncio.run(main()) == (True, False)


def test_main_dispatch_uses_run_in_thread_not_bare_executor():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "main.py").read_text(encoding="utf-8")
    start = src.index("async def _agent_dispatch")
    end = src.index("def plugin_say", start)
    body = src[start:end]
    assert "run_in_executor" not in body
    assert body.count("run_in_thread") >= 3
