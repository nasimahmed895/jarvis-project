"""verify_goal: deterministic via worker._verify, independent judge, honesty rules."""
from __future__ import annotations

import json

import pytest

from core.goal_store import GoalStore
from core.goals import Criterion, GoalSpec
from core.verification import (
    parse_judgement, pick_judges, render_report, verify_goal, effective_status,
)
from tests.unit._providers_fakes import FakeAdapter, make_router

pytestmark = pytest.mark.unit


def judge_json(passed=True, evidence="the output quotes 4.2M", confidence=0.9):
    return json.dumps({"passed": passed, "evidence": evidence, "confidence": confidence})


def run_for(tmp_path, criteria, executor="a"):
    st = GoalStore(tmp_path / "g.sqlite")
    run = st.create(GoalSpec("goal", criteria), executor_provider=executor)
    return st, run


def two(script_a=(judge_json(),), script_b=(judge_json(),)):
    return make_router([FakeAdapter("a", script_a), FakeAdapter("b", script_b)],
                       order=["a", "b"])[0]


JUDGED = Criterion("c1", "The summary quotes the Q3 revenue figure", "judged")


# -------------------------------------------------------------- deterministic
def test_deterministic_file_exists_verified_with_evidence(tmp_path):
    f = tmp_path / "out.csv"; f.write_text("a,b")
    c = Criterion("c1", "Output file exists and is non-empty", "deterministic",
                  {"kind": "file_exists", "path": str(f), "non_empty": True})
    st, run = run_for(tmp_path, [c])
    out = verify_goal(run, store=st)
    r = out.results["c1"]
    assert r.status == "verified" and "exists" in r.evidence and r.verified_by == "code"
    assert out.status == "completed" and st.get(run.id).status == "completed"


def test_deterministic_failure_not_verified(tmp_path):
    c = Criterion("c1", "Output file exists on disk", "deterministic",
                  {"kind": "file_exists", "path": str(tmp_path / "missing")})
    st, run = run_for(tmp_path, [c])
    out = verify_goal(run, store=st)
    assert out.results["c1"].status == "failed" and out.status == "failed"
    assert st.get(run.id).status == "failed"


def test_unknown_deterministic_kind_is_unverified_not_pass(tmp_path):
    c = Criterion("c1", "Something odd is true", "deterministic", {"kind": "made_up"})
    st, run = run_for(tmp_path, [c])
    out = verify_goal(run, store=st)
    assert out.results["c1"].status == "unverified" and "unknown verifier kind" in out.results["c1"].evidence
    assert out.status != "completed"


def test_result_contains_uses_observations(tmp_path):
    c = Criterion("c1", "Output contains the invoice number INV-42", "deterministic",
                  {"kind": "result_contains", "text": "INV-42"})
    st, run = run_for(tmp_path, [c])
    assert verify_goal(run, observations="made INV-42").results["c1"].status == "verified"
    assert verify_goal(run, observations="nothing").results["c1"].status == "failed"


def test_url_changed_without_pre_url_unverified(tmp_path):
    c = Criterion("c1", "Browser navigated away from the start page", "deterministic", {"kind": "url_changed"})
    _, run = run_for(tmp_path, [c])
    assert verify_goal(run).results["c1"].status == "unverified"


def test_worker_verify_is_reused_not_copied(tmp_path, monkeypatch):
    called = {}

    def fake(spec, result, tool, args, pre_url=None):
        called["spec"] = spec
        return True, ""
    monkeypatch.setattr("core.worker._verify", fake)
    c = Criterion("c1", "Result is not empty at all", "deterministic", {"kind": "result_not_empty"})
    _, run = run_for(tmp_path, [c])
    assert verify_goal(run, observations="x").results["c1"].status == "verified"
    assert called["spec"] == {"kind": "result_not_empty"}


# --------------------------------------------------------------------- judge
def test_judge_is_a_different_provider_than_executor(tmp_path):
    router = two()
    st, run = run_for(tmp_path, [JUDGED], executor="a")
    out = verify_goal(run, "a", router, observations="Q3 revenue was 4.2M", store=st)
    assert len(router.adapters["a"].calls) == 0 and len(router.adapters["b"].calls) == 1
    r = out.results["c1"]
    assert r.status == "verified" and r.verified_by == "independent-provider" and r.verifier == "judge:b"
    assert out.status == "completed" and not out.capped


def test_judge_flips_when_executor_is_the_other_provider(tmp_path):
    router = two()
    _, run = run_for(tmp_path, [JUDGED], executor="b")
    verify_goal(run, "b", router, observations="obs")
    assert len(router.adapters["a"].calls) == 1 and len(router.adapters["b"].calls) == 0


def test_judge_failure_falls_to_next_independent_never_the_executor(tmp_path):
    from core.providers.types import UnavailableError
    router = make_router([FakeAdapter("a", (judge_json(),)),
                          FakeAdapter("b", (UnavailableError("down"),)),
                          FakeAdapter("c", (judge_json(),))], order=["a", "b", "c"])[0]
    _, run = run_for(tmp_path, [JUDGED])
    out = verify_goal(run, "a", router, observations="obs")
    assert out.results["c1"].verifier == "judge:c" and len(router.adapters["a"].calls) == 0


@pytest.mark.parametrize("reply", ["not json", "{}", json.dumps({"passed": "yes", "evidence": "e", "confidence": 1}),
                                   json.dumps({"passed": True, "evidence": "e", "confidence": 5}),
                                   json.dumps({"passed": True, "evidence": "e", "confidence": True})])
def test_judge_garbage_is_unverified(tmp_path, reply):
    router = two(script_b=(reply,))
    _, run = run_for(tmp_path, [JUDGED])
    out = verify_goal(run, "a", router, observations="obs")
    assert out.results["c1"].status == "unverified" and out.status != "completed"


def test_judge_low_confidence_is_unverified(tmp_path):
    router = two(script_b=(judge_json(True, "maybe", 0.4),))
    _, run = run_for(tmp_path, [JUDGED])
    r = verify_goal(run, "a", router, observations="obs").results["c1"]
    assert r.status == "unverified" and "confidence" in r.evidence


def test_judge_pass_without_evidence_is_unverified(tmp_path):
    router = two(script_b=(judge_json(True, "", 0.99),))
    _, run = run_for(tmp_path, [JUDGED])
    assert verify_goal(run, "a", router, observations="obs").results["c1"].status == "unverified"


def test_judge_can_fail_a_criterion(tmp_path):
    router = two(script_b=(judge_json(False, "figure absent from summary", 0.95),))
    _, run = run_for(tmp_path, [JUDGED])
    out = verify_goal(run, "a", router, observations="obs")
    assert out.results["c1"].status == "failed" and out.status == "failed"


def test_no_observations_no_judge_call(tmp_path):
    router = two()
    _, run = run_for(tmp_path, [JUDGED])
    r = verify_goal(run, "a", router, observations="  ").results["c1"]
    assert r.status == "unverified" and not router.adapters["b"].calls


def test_no_router_unverified(tmp_path):
    _, run = run_for(tmp_path, [JUDGED])
    assert verify_goal(run, "a", None, observations="obs").results["c1"].status == "unverified"


def test_secrets_redacted_before_reaching_judge(tmp_path):
    router = two()
    _, run = run_for(tmp_path, [JUDGED])
    verify_goal(run, "a", router, observations="key sk-ABCDEF123456789 leaked")
    sent = router.adapters["b"].calls[0].messages[0].content
    assert "sk-ABCDEF123456789" not in sent and "[REDACTED]" in sent


# ------------------------------------------------------ single-provider cap
def test_single_provider_caps_at_partial_and_says_so(tmp_path):
    router = make_router([FakeAdapter("a", (judge_json(),))], order=["a"])[0]
    st, run = run_for(tmp_path, [JUDGED])
    out = verify_goal(run, "a", router, observations="obs", store=st)
    r = out.results["c1"]
    assert r.status == "verified" and r.verified_by == "same-provider"
    assert out.status == "partial" and out.capped and any("independent" in n for n in out.notes)
    saved = st.get(run.id)
    assert saved.status == "partial" and saved.notes
    rep = render_report(saved)
    assert "PARTIALLY COMPLETED" in rep and "same-provider" in rep and "second AI provider" in rep


def test_single_provider_allowed_by_owner_flag(tmp_path):
    router = make_router([FakeAdapter("a", (judge_json(),))], order=["a"])[0]
    _, run = run_for(tmp_path, [JUDGED])
    out = verify_goal(run, "a", router, observations="obs", allow_single_provider=True)
    assert out.status == "completed" and not out.capped
    assert out.results["c1"].verified_by == "same-provider" and out.notes   # still disclosed


def test_unknown_executor_is_not_claimed_independent(tmp_path):
    router = two()
    _, run = run_for(tmp_path, [JUDGED], executor=None)
    out = verify_goal(run, None, router, observations="obs")
    assert out.results["c1"].verified_by == "same-provider" and out.status == "partial"


def test_pick_judges():
    router = two()
    assert pick_judges(router, "a") == (["b"], True)
    assert pick_judges(router, None) == (["a", "b"], False)
    assert pick_judges(None, "a") == ([], False)
    solo = make_router([FakeAdapter("a")], order=["a"])[0]
    assert pick_judges(solo, "a") == (["a"], False)


def test_parse_judgement_strict():
    assert parse_judgement('noise {"passed": false, "evidence": "e", "confidence": 0.5} tail')["passed"] is False
    assert parse_judgement('{"passed": true, "evidence": "e"}') is None


def test_mixed_criteria_partial(tmp_path):
    f = tmp_path / "x"; f.write_text("1")
    det = Criterion("c1", "File exists at the path", "deterministic", {"kind": "file_exists", "path": str(f)})
    router = two(script_b=("not json",))
    st, run = run_for(tmp_path, [det, JUDGED.__class__("c2", JUDGED.text, "judged")])
    out = verify_goal(run, "a", router, observations="obs", store=st)
    assert out.status == "partial" and st.get(run.id).status == "partial"


# -------------------------------------------------------------------- report
def test_report_completed_lists_evidence(tmp_path):
    f = tmp_path / "x"; f.write_text("1")
    det = Criterion("c1", "File exists at the path", "deterministic", {"kind": "file_exists", "path": str(f)})
    st, run = run_for(tmp_path, [det])
    verify_goal(run, store=st)
    rep = render_report(st.get(run.id))
    assert rep.startswith("# COMPLETED") and "[VERIFIED] c1" in rep and "exists" in rep


def test_report_vocabulary(tmp_path):
    st, run = run_for(tmp_path, [JUDGED])
    assert "NOT PERFORMED" in render_report(st.get(run.id))
    st.set_status(run.id, "executing")
    assert "ATTEMPTED" in render_report(st.get(run.id))
    st.set_blockers(run.id, ["tool 'x' missing"])
    st.set_status(run.id, "blocked")
    rep = render_report(st.get(run.id))
    assert rep.startswith("# BLOCKED") and "tool 'x' missing" in rep and "[UNVERIFIED] c1" in rep
    assert "Unresolved" in rep and "Needed from you" in rep


def test_report_never_says_completed_without_evidence(tmp_path):
    st, run = run_for(tmp_path, [JUDGED])
    run.status = "completed"            # forged in memory, bypassing the store
    assert effective_status(run) == "failed"
    rep = render_report(run)
    assert "COMPLETED" not in rep.split("\n")[0] and "downgraded" in rep


def test_report_manual_required_asks_owner(tmp_path):
    st = GoalStore(tmp_path / "g.sqlite")
    run = st.create(GoalSpec("g", [], criteria_source="manual_required"))
    rep = render_report(run)
    assert "NOT PERFORMED" in rep and "how you will judge" in rep
