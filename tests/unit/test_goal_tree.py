"""Phase 4 / P4-05 - goal trees: DAG validation, dependency order, bounded
concurrency, skip-on-failure, cancellation, runtime limits, honest status."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from core import goal_tree as gt
from core import roles

pytestmark = pytest.mark.unit


class FakeRunner:
    """delegate() records calls; runs stay 'executing' until finish()."""

    def __init__(self):
        self.runs, self.calls, self.cancelled = {}, [], []

    def delegate(self, goal, criteria=None, role=None):
        rid = len(self.runs) + 1
        run = SimpleNamespace(id=rid, status="executing", goal=goal, role=role,
                              criteria=[], results={})
        self.runs[rid] = run
        self.calls.append((goal, role))
        return run

    def finish(self, rid, status):
        self.runs[rid].status = status
        gt.on_run_closed(self.runs[rid])

    def cancel(self, rid, wait=None):
        self.cancelled.append(rid)


@pytest.fixture
def fr(tmp_path, monkeypatch):
    gt.connect(tmp_path / "tree.sqlite")
    r = FakeRunner()
    gt.set_runner_provider(lambda: r)
    from core import verification
    monkeypatch.setattr(verification, "effective_status", lambda run: run.status)
    yield r
    gt.set_runner_provider(None)


N = lambda key, deps=(), role="research_analyst": {"key": key, "role": role, "goal": f"do {key}",
                                                   "deps": list(deps)}


def test_validation_rejects_bad_trees(fr):
    for nodes in ([], [N("a"), N("a")], [N("a", ["b"])], [N("a", ["b"]), N("b", ["a"])],
                  [N("a", role="ghost")], [N(str(i)) for i in range(gt.MAX_NODES + 1)],
                  [{"key": "a", "role": "research_analyst", "goal": ""}]):
        with pytest.raises(ValueError):
            gt.validate(nodes)


def test_dependency_order_and_completion(fr):
    tid = gt.create_tree("market brief", [N("research"), N("analyse", ["research"], "finance_analyst"),
                                          N("report", ["analyse"], "report_generator")])
    gt.advance(tid)
    assert [c[1] for c in fr.calls] == ["research_analyst"]            # only the root started
    fr.finish(1, "completed")
    assert fr.calls[-1] == ("do analyse", "finance_analyst")
    fr.finish(2, "completed")
    fr.finish(3, "completed")
    st = gt.status(tid)
    assert st["status"] == "completed" and st["progress"] == "3/3 completed"


def test_concurrency_is_bounded(fr):
    tid = gt.create_tree("wide", [N(f"n{i}") for i in range(5)])
    gt.advance(tid)
    assert len(fr.calls) == gt.MAX_CONCURRENT
    fr.finish(1, "completed")
    assert len(fr.calls) == gt.MAX_CONCURRENT + 1


def test_failed_dependency_skips_dependents_and_tree_is_not_completed(fr):
    tid = gt.create_tree("t", [N("a"), N("b", ["a"]), N("c", ["b"]), N("d")])
    gt.advance(tid)
    fr.finish(1, "failed")                                               # a fails
    fr.finish(2, "completed")                                            # d completes
    st = gt.status(tid)
    by = {n["key"]: n["status"] for n in st["nodes"]}
    assert by == {"a": "failed", "b": "skipped", "c": "skipped", "d": "completed"}
    assert st["status"] == "partial"
    assert len(fr.calls) == 2                                            # b, c never ran


def test_partial_dependency_also_skips(fr):
    tid = gt.create_tree("t", [N("a"), N("b", ["a"])])
    gt.advance(tid)
    fr.finish(1, "partial")
    assert {n["key"]: n["status"] for n in gt.status(tid)["nodes"]}["b"] == "skipped"


def test_cancel_stops_running_and_pending(fr):
    tid = gt.create_tree("t", [N("a"), N("b", ["a"])])
    gt.advance(tid)
    st = gt.cancel(tid)
    assert fr.cancelled == [1] and st["status"] == "cancelled"
    assert all(n["status"] == "cancelled" for n in st["nodes"])


def test_runtime_limit_cancels_a_stuck_node(fr):
    tid = gt.create_tree("t", [N("a")])
    gt.advance(tid)
    limit = roles.get("research_analyst").max_runtime_s
    assert gt.sweep(now=time.time() + limit + 5) == 1
    assert fr.cancelled == [1] and gt.status(tid)["status"] == "cancelled"


def test_blocked_node_closes_immediately_and_tree_is_blocked(fr):
    def blocked(goal, criteria=None, role=None):
        return SimpleNamespace(id=99, status="blocked", criteria=[], results={})
    fr.delegate = blocked
    tid = gt.create_tree("t", [N("a"), N("b", ["a"])])
    gt.advance(tid)
    st = gt.status(tid)
    assert st["status"] == "blocked" and [n["status"] for n in st["nodes"]] == ["blocked", "skipped"]


def test_active_tree_cap(fr):
    for i in range(gt.MAX_ACTIVE_TREES):
        gt.create_tree(f"t{i}", [N("a")])
    with pytest.raises(ValueError):
        gt.create_tree("one too many", [N("a")])


def test_team_tool_is_owner_only_and_reports_honestly(fr):
    from actions import team
    out = team.team({"action": "tree_create", "title": "x",
                     "nodes": '[{"key":"a","role":"research_analyst","goal":"find x"}]'})
    assert "Nothing is complete until" in out and "[running] a" in out
    assert "cycle" in team.team({"action": "tree_create", "nodes":
                                 '[{"key":"a","role":"research_analyst","goal":"g","deps":["b"]},'
                                 '{"key":"b","role":"research_analyst","goal":"g","deps":["a"]}]'})


def test_templates_are_valid_trees(fr):
    for name in ("research_report", "business_review"):
        nodes = gt.validate(gt.template(name, "electric bikes"))
        assert all(roles.get(n["role"]) for n in nodes)
    with pytest.raises(ValueError):
        gt.template("research_report", "")
    from actions import team
    out = team.team({"action": "tree_template", "template": "research_report", "goal": "solar panels"})
    assert "[running] research" in out and "[pending] analysis" in out
