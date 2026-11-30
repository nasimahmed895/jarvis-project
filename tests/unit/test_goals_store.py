"""GoalStore: persistence across reopen and the completed-needs-evidence rule."""
from __future__ import annotations

import pytest

from core.goal_store import GoalStore, GoalStoreError
from core.goals import Criterion, CriterionResult, Feasibility, GoalSpec

pytestmark = pytest.mark.unit


def spec():
    s = GoalSpec("write the report", [
        Criterion("c1", "File /tmp/r.md exists", "deterministic", {"kind": "file_exists", "path": "/tmp/r.md"}),
        Criterion("c2", "Report mentions the Q3 revenue figure", "judged"),
        Criterion("c3", "Optional appendix exists in the report", "judged", required=False)])
    s.blockers = ["needs approval"]
    s.feasibility = Feasibility(feasible=True, warnings=["w"], needs_approval=[{"step": "s", "level": 3}])
    return s


def ver(ev="saw it"):
    return CriterionResult("verified", ev, "code:file_exists", 5.0, "code")


def test_persistence_across_reopen(tmp_path):
    p = tmp_path / "g.sqlite"
    st = GoalStore(p)
    run = st.create(spec(), executor_provider="gemini")
    st.link_task(run.id, 7)
    st.set_status(run.id, "executing")
    st.record_result(run.id, "c1", ver())
    st.add_note(run.id, "hello")
    st.close()

    st2 = GoalStore(p)
    got = st2.get(run.id)
    assert got.goal == "write the report" and got.status == "executing"
    assert got.task_ids == [7] and got.executor_provider == "gemini"
    assert got.results["c1"].status == "verified" and got.results["c1"].evidence == "saw it"
    assert [c.id for c in got.criteria] == ["c1", "c2", "c3"] and got.criteria[2].required is False
    assert got.blockers == ["needs approval"] and got.feasibility.needs_approval[0]["level"] == 3
    assert got.notes == ["hello"]
    assert [r.id for r in st2.list_open()] == [run.id]
    assert st2.find_by_task(7).id == run.id


def test_completed_refused_without_evidence(tmp_path):
    st = GoalStore(tmp_path / "g.sqlite")
    run = st.create(spec())
    with pytest.raises(GoalStoreError):
        st.set_status(run.id, "completed")
    st.record_result(run.id, "c1", ver())
    with pytest.raises(GoalStoreError):          # c2 still unchecked
        st.set_status(run.id, "completed")
    st.record_result(run.id, "c2", CriterionResult("unverified", "judge unsure", "judge:x"))
    with pytest.raises(GoalStoreError):
        st.set_status(run.id, "completed")
    st.record_result(run.id, "c2", CriterionResult("verified", "", "judge:x"))   # blank evidence
    assert st.get(run.id).results["c2"].status == "unverified"
    with pytest.raises(GoalStoreError):
        st.set_status(run.id, "completed")
    st.record_result(run.id, "c2", ver("figure 4.2M quoted"))
    assert st.set_status(run.id, "completed").status == "completed"   # optional c3 not needed


def test_completed_demoted_if_evidence_later_fails(tmp_path):
    st = GoalStore(tmp_path / "g.sqlite")
    run = st.create(spec())
    st.record_result(run.id, "c1", ver()); st.record_result(run.id, "c2", ver())
    st.set_status(run.id, "completed")
    st.record_result(run.id, "c1", CriterionResult("failed", "file vanished", "code:file_exists"))
    assert st.get(run.id).status == "partial"


def test_no_criteria_can_never_complete(tmp_path):
    st = GoalStore(tmp_path / "g.sqlite")
    run = st.create(GoalSpec("g", [], criteria_source="manual_required"))
    with pytest.raises(GoalStoreError):
        st.set_status(run.id, "completed")


def test_validation_errors(tmp_path):
    st = GoalStore(tmp_path / "g.sqlite")
    run = st.create(spec())
    with pytest.raises(GoalStoreError):
        st.set_status(run.id, "bogus")
    with pytest.raises(GoalStoreError):
        st.record_result(run.id, "zz", ver())
    with pytest.raises(GoalStoreError):
        st.set_status(999, "blocked")
    assert st.get(999) is None


def test_list_and_link_idempotent(tmp_path):
    st = GoalStore(tmp_path / "g.sqlite")
    a, b = st.create(spec()), st.create(spec())
    st.link_task(a.id, 1); st.link_task(a.id, 1)
    assert st.get(a.id).task_ids == [1]
    st.set_status(b.id, "blocked")
    assert [r.id for r in st.list_runs(status="blocked")] == [b.id]
    assert [r.id for r in st.list_open()] == [a.id]


def test_default_path_is_gitignored_location():
    from core.goal_store import DEFAULT_PATH
    assert DEFAULT_PATH.parts[-2:] == ("memory", "goals.sqlite")
