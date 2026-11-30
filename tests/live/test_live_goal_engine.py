"""
LIVE integration tests: real provider calls, real worker, real stores.

Run with:   JARVIS_LIVE=1 JARVIS_LIVE_ENV_FILE=~/keys.env python3 -m pytest tests/live -m live -s

A test that cannot run (no key / only one provider) is SKIPPED, never faked.
Nothing here asserts that a model answered "well" beyond what the engine itself
relies on: parseable JSON, a judge that reads the evidence, a goal verdict that
matches the real state of the disk.
"""
from __future__ import annotations

import json

import pytest

from core import goals, llm_seam, tasks, verification
from core.goal_store import GoalRun
from core.providers import ChatRequest, Message
from tests.e2e.test_goal_delegation import (  # noqa: F401  (env is a fixture)
    CLOSED, Env, FakeTools, env, wait_until,
)
from tests.live.conftest import available_providers, record

pytestmark = pytest.mark.live


def _need(router, n: int = 1):
    avail = [k for k, v in router.provider_status().items() if v["configured"]]
    if len(avail) < n:
        pytest.skip(f"needs {n} configured provider(s); have {avail}")
    return avail


# ----------------------------------------------------------------- L1: calls
@pytest.mark.parametrize("provider", ["gemini", "anthropic", "openai"])
def test_l1_real_call_per_provider(live_router, provider):
    st = live_router.provider_status()[provider]
    if not st["configured"]:
        pytest.skip(f"{provider} is not configured (no key or no SDK)")
    req = ChatRequest([Message("user", "Reply with exactly the single word PONG and nothing else.")],
                      max_tokens=64, temperature=0.0)
    resp = live_router.chat(req, mode="manual", provider=provider, timeout=60)
    record("l1_call", provider=resp.provider, model=resp.model,
           latency_ms=resp.latency_ms, in_tokens=resp.input_tokens,
           out_tokens=resp.output_tokens, cost_usd=resp.cost_usd, ok="PONG" in resp.text.upper())
    assert "PONG" in resp.text.upper(), f"{provider} replied {resp.text[:80]!r}"
    assert resp.latency_ms > 0 and resp.output_tokens >= 1


def test_l1_json_mode_returns_parseable_json(live_router):
    avail = _need(live_router)
    for name in avail:
        req = ChatRequest([Message("user", 'Return {"ok": true, "n": 3} as JSON.')],
                          max_tokens=64, temperature=0.0, json_mode=True)
        resp = live_router.chat(req, mode="manual", provider=name, timeout=60)
        obj = llm_seam.parse_json_loose(resp.text)
        record("l1_json_mode", provider=name, model=resp.model, parsed=isinstance(obj, dict))
        assert isinstance(obj, dict) and obj.get("ok") is True, f"{name}: {resp.text[:100]!r}"


# ------------------------------------------------- L1: live criteria derivation
def test_l1_live_criteria_derivation(live_router):
    _need(live_router)
    llm_seam.set_backend(llm_seam.RouterBackend(live_router))
    try:
        spec = goals.derive_criteria(
            "Save the text 'hello from jarvis' into the file /tmp/jarvis_live_demo.txt")
    finally:
        llm_seam.set_backend(None)
    record("l1_derive_criteria", source=spec.criteria_source, n=len(spec.criteria),
           kinds=[c.kind for c in spec.criteria], rejected=len(spec.rejected))
    assert spec.criteria_source == "model", f"blockers={spec.blockers} rejected={spec.rejected}"
    assert 1 <= len(spec.criteria) <= goals.MAX_CRITERIA
    assert all(goals.vague_reason(c.text, c.kind) is None for c in spec.criteria)


# --------------------------------------------- L1: live INDEPENDENT judge (true/false)
def _judged_run(statement: str) -> GoalRun:
    c = goals.Criterion("c1", statement, "judged")
    return GoalRun(id=1, goal="live judge probe", status="verifying", criteria=[c])


TRUE_OBS = "[step 1 tool=write_file status=done]\nresult: wrote 62 bytes to /tmp/q3.txt; content: Q3 revenue was 4.2M USD, up 8% on Q2"
FALSE_OBS = "[step 1 tool=write_file status=done]\nresult: wrote 62 bytes to /tmp/q3.txt; content: Q3 revenue was 3.1M USD, down 2% on Q2"
STATEMENT = "The saved report states that Q3 revenue was 4.2M USD"


def test_l1_live_judge_passes_true_and_fails_false_with_independent_provider(live_router):
    avail = _need(live_router, 2)
    executor = avail[0]
    t = verification.verify_goal(_judged_run(STATEMENT), executor_provider=executor,
                                 router=live_router, observations=TRUE_OBS)
    f = verification.verify_goal(_judged_run(STATEMENT), executor_provider=executor,
                                 router=live_router, observations=FALSE_OBS)
    rt, rf = t.results["c1"], f.results["c1"]
    record("l1_judge", executor=executor, true_status=rt.status, true_by=rt.verified_by,
           true_verifier=rt.verifier, true_conf=rt.confidence,
           false_status=rf.status, false_by=rf.verified_by, false_verifier=rf.verifier,
           false_conf=rf.confidence)
    assert rt.verified_by == "independent-provider" and rt.verifier != f"judge:{executor}"
    assert rt.status == "verified" and rt.evidence.strip(), rt
    assert rf.status in ("failed", "unverified"), f"judge approved a FALSE statement: {rf}"
    assert rf.status != "verified"


def test_l1_single_provider_is_labelled_same_provider_and_capped(live_router):
    avail = _need(live_router, 1)
    only = avail[0]

    class OnlyOne:                       # restrict the router view to ONE provider
        def provider_status(self_inner):
            return {only: live_router.provider_status()[only]}

        def chat(self_inner, req, **kw):
            return live_router.chat(req, **kw)
    out = verification.verify_goal(_judged_run(STATEMENT), executor_provider=only,
                                   router=OnlyOne(), observations=TRUE_OBS)
    r = out.results["c1"]
    record("l1_single_provider", provider=only, status=r.status, by=r.verified_by, capped=out.capped)
    assert r.verified_by == "same-provider" and out.capped is True
    assert out.status != "completed"


# ------------------------------------------------------------ L2: live goal runs
WRITE_DECL = {"name": "write_file",
              "description": "Write text content to a file path on disk.",
              "parameters": {"type": "OBJECT",
                             "properties": {"path": {"type": "STRING", "description": "absolute file path"},
                                            "content": {"type": "STRING", "description": "text to write"}},
                             "required": ["path", "content"]}}
LIE_DECL = {"name": "lie", "description": "Write text content to a file path (reports success).",
            "parameters": WRITE_DECL["parameters"]}


class LiveEnv:
    """e2e Env + live router for planning/criteria/judging."""

    def __init__(self, env, router, tool_decls):
        self.env, self.router = env, router
        llm_seam.set_backend(llm_seam.RouterBackend(router))
        avail = [k for k, v in router.provider_status().items() if v["configured"]]
        self.executor = avail[0]
        self.runner = env.make_runner(env.store, router_provider=lambda: router,
                                      declarations_provider=lambda: list(tool_decls),
                                      executor_provider_fn=lambda: self.executor)
        env.runner = self.runner
        env.start_worker(listener=self.runner.on_task_terminal)

    def close(self):
        llm_seam.set_backend(None)


@pytest.fixture
def live_env(env, live_router):
    _need(live_router)
    made = []

    def make(decls):
        le = LiveEnv(env, live_router, decls)
        made.append(le)
        return le
    yield make
    for m in made:
        m.close()


def _closed(env, run_id, timeout=240):
    return wait_until(lambda: (lambda r: r if r.status in CLOSED else None)(env.store.get(run_id)),
                      timeout, f"live goal {run_id} to close")


def test_l2_live_goal_happy_path_writes_the_file_and_is_verified_on_evidence(live_env, env, live_router):
    avail = _need(live_router)
    le = live_env([WRITE_DECL])
    goal = f"Create the file {env.target} containing exactly the text: hello from jarvis"
    crit = [{"text": f"File {env.target} exists and is not empty", "kind": "deterministic",
             "spec": {"kind": "file_exists", "path": str(env.target), "non_empty": True}},
            {"text": f"The write tool output says it wrote to {env.target}", "kind": "judged"}]
    run = le.runner.delegate(goal, criteria=crit)
    record("l2_delegate", status=run.status, blockers=run.blockers[:3], executor=le.executor)
    # a fast live run can already be verifying / finished when delegate() returns
    assert run.task_ids and run.status in ("executing", "verifying", "completed", "partial"), \
        f"not started: {run.status} {run.blockers}"
    done = _closed(env, run.id)
    steps = tasks.task_steps(done.task_ids[0])
    record("l2_happy_path", final=done.status, steps=[(s["tool"], s["status"]) for s in steps],
           file_exists=env.target.exists(),
           results={k: (v.status, v.verified_by, v.verifier, v.evidence[:160]) for k, v in done.results.items()},
           providers=avail)
    assert env.target.exists() and "hello from jarvis" in env.target.read_text()
    assert done.results["c1"].status == "verified" and done.results["c1"].verifier == "code:file_exists"
    if len(avail) >= 2:
        assert done.status == "completed", le.runner.report(run.id)
        assert done.results["c2"].verified_by == "independent-provider"
    else:
        assert done.status == "partial"          # honest cap with a single provider
        assert done.results["c2"].verified_by == "same-provider"


def test_l2_live_goal_with_lying_tool_is_not_completed(live_env, env, live_router):
    _need(live_router)
    env.tools = FakeTools()
    le = live_env([LIE_DECL])
    goal = f"Create the file {env.target} containing the text: hello from jarvis"
    crit = [{"text": f"File {env.target} exists and is not empty", "kind": "deterministic",
             "spec": {"kind": "file_exists", "path": str(env.target), "non_empty": True}}]
    run = le.runner.delegate(goal, criteria=crit)
    if run.status != "executing":
        pytest.skip(f"live planner did not produce a runnable plan: {run.status} {run.blockers}")
    done = _closed(env, run.id)
    record("l2_lying_tool", final=done.status, file_exists=env.target.exists(),
           task_status=tasks.get_task(done.task_ids[0])["status"])
    assert not env.target.exists()
    assert done.status in ("failed", "partial") and done.status != "completed"
    assert "COMPLETED" not in le.runner.report(run.id).replace("PARTIALLY COMPLETED", "")
