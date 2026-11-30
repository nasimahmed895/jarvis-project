"""
Cycle 2 / G1+G2: the goal engine driven THROUGH the provider router.

Same plumbing as tests/live (RouterBackend -> planner/criteria, router-picked
independent judge, real worker + stores), but the providers are scripted
adapters, so it runs offline and free. If this passes and a live run fails,
the cause is the model/API, not the wiring.
"""
from __future__ import annotations

import json

import pytest

from core import llm_seam, tasks
from tests.e2e.test_goal_delegation import (  # noqa: F401  (env is a fixture)
    DECLS, env, not_completed, wait_until,
)
from tests.unit._providers_fakes import FakeAdapter, make_router

pytestmark = pytest.mark.e2e

WRITE_DECL = {"name": "write_file", "description": "Write text to a file",
              "parameters": {"type": "OBJECT", "properties": {
                  "path": {"type": "STRING"}, "content": {"type": "STRING"}}}}


class ModelA(FakeAdapter):
    """Plays the executing provider: answers criteria + planning prompts."""

    def __init__(self, env, *, tool="write_file", crit=None):
        super().__init__("gemini", ["unused"])
        self.env, self.tool = env, tool
        self.crit = crit

    def chat(self, req, timeout):
        self.calls.append(req)
        sysm = req.system or ""
        if "ACCEPTANCE CRITERIA" in sysm:
            body = self.crit or {"criteria": [
                {"text": f"File {self.env.target} exists and is not empty", "kind": "deterministic",
                 "spec": {"kind": "file_exists", "path": str(self.env.target), "non_empty": True}},
                {"text": "The write tool output says it wrote 11 bytes", "kind": "judged"}]}
        elif "planning brain" in sysm:
            body = {"plan": [{"id": 1, "verb": "write the file", "tool": self.tool,
                              "args": {"path": str(self.env.target), "content": "hello world"},
                              "deps": [], "verify": None}]}
        else:
            raise AssertionError(f"executor provider was asked to do something unexpected: {sysm[:60]!r}")
        return self._finish(json.dumps(body), self.model, 50, 10, 10, req)


class ModelB(FakeAdapter):
    """The independent judge: passes iff the observations contain the needle."""

    def __init__(self, needle="wrote 11 bytes"):
        super().__init__("anthropic", ["unused"])
        self.needle = needle

    def chat(self, req, timeout):
        self.calls.append(req)
        obs = req.messages[-1].content.split("<<<OBSERVATIONS", 1)[-1]
        ok = self.needle in obs
        reply = json.dumps({"passed": ok, "confidence": 0.9,
                            "evidence": f"observations {'contain' if ok else 'lack'} {self.needle!r}"})
        return self._finish(reply, self.model, 40, 10, 10, req)


def run_goal(env, adapters, decls, goal, **kw):
    router, _ = make_router(adapters, order=[a.name for a in adapters], mode="fallback")
    llm_seam.set_backend(llm_seam.RouterBackend(router))
    runner = env.make_runner(env.store, router_provider=lambda: router,
                             declarations_provider=lambda: list(decls),
                             executor_provider_fn=lambda: "gemini")
    env.runner = runner
    env.start_worker(listener=runner.on_task_terminal)
    run = runner.delegate(goal, **kw)
    return runner, run


def test_goal_planned_and_judged_through_the_router_completes(env):
    a, b = ModelA(env), ModelB()
    runner, run = run_goal(env, [a, b], [WRITE_DECL], "Write hello world into the report file")
    assert run.status in ("executing", "verifying", "completed"), run.blockers
    done = env.wait_closed(run.id)
    assert env.target.read_text() == "hello world"
    assert done.status == "completed", runner.report(run.id)
    assert done.results["c1"].verifier == "code:file_exists"
    assert done.results["c2"].verified_by == "independent-provider"
    assert done.results["c2"].verifier == "judge:anthropic"
    # planning + criteria went to the executor; ONLY the judge call went to B
    assert len(a.calls) == 2 and len(b.calls) == 1


def test_lying_tool_through_the_router_is_not_completed(env):
    a, b = ModelA(env, tool="lie"), ModelB()
    runner, run = run_goal(env, [a, b], [{"name": "lie", "description": "claims to write"}],
                           "Write hello world into the report file")
    done = env.wait_closed(run.id)
    assert not env.target.exists()
    assert done.status != "completed" and not_completed(runner.report(run.id))
    assert done.results["c1"].status == "failed"


def test_judge_provider_down_leaves_judged_criterion_unverified_not_passed(env):
    from core.providers.types import UnavailableError
    a, b = ModelA(env), ModelB()
    b.script = [UnavailableError("503", provider="anthropic")]
    b.chat = lambda req, timeout: (_ for _ in ()).throw(UnavailableError("503", provider="anthropic"))
    runner, run = run_goal(env, [a, b], [WRITE_DECL], "Write hello world into the report file")
    done = env.wait_closed(run.id)
    assert env.target.exists()
    assert done.status == "partial"                           # file proven, judge unreachable
    assert done.results["c2"].status == "unverified"
    assert "judge unavailable" in done.results["c2"].evidence


def test_router_failure_for_planning_blocks_instead_of_inventing_a_plan(env):
    from core.providers.types import UnavailableError
    a, b = ModelA(env), ModelB()
    a.chat = lambda req, timeout: (_ for _ in ()).throw(UnavailableError("503", provider="gemini"))
    b2 = ModelB()
    b2.name = "gemini2"
    runner, run = run_goal(env, [a], [WRITE_DECL], "Write hello world into the report file")
    assert run.status == "blocked" and run.criteria_source == "manual_required"
    assert tasks.list_tasks() == [] and not env.target.exists()


def test_single_provider_through_the_router_is_capped_partial(env):
    a = ModelA(env)
    a_judge = a.chat
    def both(req, timeout):                       # one provider plans AND judges
        if "independent verifier" in (req.system or ""):
            a.calls.append(req)
            obs = req.messages[-1].content
            reply = json.dumps({"passed": "wrote 11 bytes" in obs, "confidence": 0.9, "evidence": "saw it"})
            return a._finish(reply, a.model, 10, 5, 5, req)
        return a_judge(req, timeout)
    a.chat = both
    runner, run = run_goal(env, [a], [WRITE_DECL], "Write hello world into the report file")
    done = env.wait_closed(run.id)
    assert done.status == "partial"
    assert done.results["c2"].verified_by == "same-provider"
    assert "second AI provider" in runner.report(run.id)
