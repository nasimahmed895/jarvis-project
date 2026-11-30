"""A goal cannot be COMPLETED on tool-output-only evidence."""
import pytest

from core import goals
from core.goals import Criterion, CriterionResult, can_complete, completion_gap, is_weak_criterion


def _c(cid, kind, spec, text="x", required=True):
    return Criterion(id=cid, text=text, kind=kind, spec=spec, required=required)


def _ok(msg="seen"):
    return CriterionResult("verified", msg)


@pytest.mark.parametrize("spec,weak", [
    ({"kind": "result_not_empty"}, True),
    ({"kind": "result_contains", "text": "ok"}, True),
    ({"kind": "result_contains", "text": "Success."}, True),
    ({"kind": "result_contains", "text": "  "}, True),
    ({"kind": "result_contains", "text": "invoice INV-2041 paid"}, False),
    ({"kind": "file_exists", "path": "/tmp/a", "non_empty": True}, False),
    ({"kind": "url_contains", "text": "/thanks"}, False),
    ({"kind": "page_contains", "text": "Order confirmed"}, False),
    ({"kind": "exit_zero"}, False),
])
def test_weakness_classification(spec, weak):
    assert is_weak_criterion(_c("c1", "deterministic", spec)) is weak


def test_judged_is_not_weak():
    assert not is_weak_criterion(_c("c1", "judged", {}))


def test_only_weak_criteria_cannot_complete():
    cs = [_c("c1", "deterministic", {"kind": "result_not_empty"})]
    res = {"c1": _ok()}
    assert can_complete(cs, res) is False
    assert "outcome-anchored" in completion_gap(cs, res)
    assert goals.derive_status(cs, res) == "partial"


def test_weak_plus_anchored_completes():
    cs = [_c("c1", "deterministic", {"kind": "result_contains", "text": "ok"}),
          _c("c2", "deterministic", {"kind": "file_exists", "path": "/tmp/a"})]
    assert can_complete(cs, {"c1": _ok(), "c2": _ok()}) is True


def test_anchored_unverified_still_blocks():
    cs = [_c("c1", "deterministic", {"kind": "result_not_empty"}),
          _c("c2", "deterministic", {"kind": "file_exists", "path": "/tmp/a"})]
    assert can_complete(cs, {"c1": _ok()}) is False


def test_report_explains_downgrade():
    from core.goal_store import GoalStore
    from core import verification
    import tempfile, pathlib
    store = GoalStore(pathlib.Path(tempfile.mkdtemp()) / "g.sqlite")
    spec = goals.manual_spec("do the thing", [
        {"id": "c1", "text": "tool output mentions ok", "kind": "deterministic",
         "spec": {"kind": "result_contains", "text": "ok"}}])
    run = store.create(spec, executor_provider="gemini")
    verification.verify_goal(run, "gemini", None, observations="all ok", store=store)
    final = store.get(run.id)
    assert verification.effective_status(final) != "completed"
    rep = verification.render_report(final)
    assert "PARTIALLY COMPLETED" in rep and "outcome-anchored" in rep
