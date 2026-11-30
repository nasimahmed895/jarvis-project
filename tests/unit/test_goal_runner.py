"""GoalRunner edge cases (fake planner / observations; real GoalStore + tasks sqlite)."""
from __future__ import annotations

import threading

import pytest

from core import goal_runner as gr
from core import llm_seam, tasks
from core import planner as real_planner
from core import verification
from core.goal_runner import GoalRunner
from core.goal_store import GoalStore

pytestmark = pytest.mark.unit

DECLS = [{"name": "write_file", "description": "w"}, {"name": "goal", "description": "recursive"}]


class FakePlanner:
    """Stands in for core.planner: returns scripted steps, commits for real."""

    def __init__(self, steps=None, error=None, commit_error=None, terminal=None):
        self.steps, self.error, self.commit_error, self.terminal = steps, error, commit_error, terminal
        self.seen_decls = None

    def plan_goal(self, goal, declarations, log=None):
        self.seen_decls = [d["name"] for d in declarations]
        if self.error:
            raise self.error
        return self.steps

    def commit_plan(self, goal, steps):
        if self.commit_error:
            raise self.commit_error
        tid = real_planner.commit_plan(goal, steps)
        if self.terminal:                       # task is already over when delegate links it
            tasks.set_task_status(tid, self.terminal)
        return tid


def step(tool="write_file", i=1):
    return {"id": i, "verb": "do", "tool": tool, "args": {}, "deps": [], "verify": None}


@pytest.fixture
def rt(tmp_path):
    tasks.connect(tmp_path / "tasks.sqlite")
    store = GoalStore(tmp_path / "goals.sqlite")
    target = tmp_path / "out.txt"
    crit = [{"text": f"File {target} exists", "kind": "deterministic",
             "spec": {"kind": "file_exists", "path": str(target)}}]
    yield type("RT", (), {"store": store, "target": target, "crit": crit, "tmp": tmp_path})
    llm_seam.set_backend(None)
    store.close()


def runner(rt, planner=None, **kw):
    kw.setdefault("declarations_provider", lambda: list(DECLS))
    return GoalRunner(rt.store, planner=planner or FakePlanner([step()]), **kw)


# ---------------------------------------------------------------- delegate
def test_empty_and_oversize_goal_rejected(rt):
    r = runner(rt)
    with pytest.raises(ValueError):
        r.delegate("   ")
    with pytest.raises(ValueError):
        r.delegate("x" * (gr.MAX_GOAL_CHARS + 1))
    assert rt.store.list_runs() == []


def test_plain_string_criteria_become_judged_manual(rt):
    r = runner(rt)
    run = r.delegate("Save q3", criteria=["The saved note states the Q3 revenue is 4.2M"])
    assert run.status == "executing" and run.criteria_source == "manual"
    assert [c.kind for c in run.criteria] == ["judged"]


def test_goal_tool_never_offered_to_planner(rt):
    p = FakePlanner([step()])
    runner(rt, p).delegate("Save q3", criteria=rt.crit)
    assert p.seen_decls == ["write_file"]


def test_no_declarations_provider_blocks(rt):
    run = GoalRunner(rt.store, planner=FakePlanner([step()])).delegate("Save q3", criteria=rt.crit)
    assert run.status == "blocked" and run.task_ids == [] and tasks.list_tasks() == []


def test_declarations_provider_raising_blocks(rt):
    def boom():
        raise RuntimeError("x")
    run = GoalRunner(rt.store, planner=FakePlanner([step()]),
                     declarations_provider=boom).delegate("Save q3", criteria=rt.crit)
    assert run.status == "blocked" and any("catalogue" in b for b in run.blockers)


def test_plan_error_unknown_tool_blocks_with_missing_tool(rt):
    err = real_planner.PlanError("step 1 uses unknown tool 'fax'")
    run = runner(rt, FakePlanner(error=err)).delegate("Fax q3", criteria=rt.crit)
    assert run.status == "blocked" and run.feasibility.missing_tools == ["fax"]
    assert tasks.list_tasks() == []


def test_other_plan_error_is_failed_with_honest_text(rt):
    err = real_planner.PlanError("planner returned nothing")
    run = runner(rt, FakePlanner(error=err)).delegate("Save q3", criteria=rt.crit)
    assert run.status == "failed" and "planner returned nothing" in " ".join(run.blockers)
    assert tasks.list_tasks() == []
    assert "ATTEMPTED" in runner(rt).report(run.id)


def test_commit_failure_is_failed_not_executing(rt):
    run = runner(rt, FakePlanner([step()], commit_error=RuntimeError("db down"))
                 ).delegate("Save q3", criteria=rt.crit)
    assert run.status == "failed" and any("db down" in b for b in run.blockers)
    assert run.task_ids == []


def test_speak_step_is_not_a_missing_tool(rt):
    run = runner(rt, FakePlanner([step("speak")])).delegate("Explain", criteria=rt.crit)
    assert run.status == "executing"


def test_task_already_terminal_when_linked_is_finalised_by_delegate(rt):
    rt.target.write_text("x")
    n = []
    r = runner(rt, FakePlanner([step()], terminal="done"), notify=n.append)
    run = r.delegate("Save q3", criteria=rt.crit)
    assert run.status == "completed" and len(n) == 1


# ---------------------------------------------------------- on_task_terminal
def start(rt, **kw):
    r = runner(rt, **kw)
    run = r.delegate("Save q3", criteria=rt.crit)
    assert run.status == "executing"
    return r, run


def test_unknown_task_is_noop(rt):
    assert runner(rt).on_task_terminal(999, "done") is False


def test_failed_task_without_evidence_cannot_complete(rt):
    n = []
    r, run = start(rt, notify=n.append, observations_fn=lambda tid: "")
    assert r.on_task_terminal(run.task_ids[0], "failed") is True
    done = rt.store.get(run.id)
    assert done.status == "failed" and "the task ended as 'failed'" in " ".join(done.notes)
    assert "COMPLETED" not in n[0].replace("PARTIALLY COMPLETED", "")


def test_failed_task_but_proven_criterion_is_completed_on_evidence(rt):
    r, run = start(rt, observations_fn=lambda tid: "")
    rt.target.write_text("x")
    r.on_task_terminal(run.task_ids[0], "failed")
    assert rt.store.get(run.id).status == "completed"       # evidence, not task status, decides


def test_cancelled_task_is_cancelled_even_if_criteria_hold(rt):
    """Cycle 2: an owner cancel is never reported as COMPLETED, but the
    verified evidence is kept in the report."""
    r, run = start(rt, observations_fn=lambda tid: "")
    rt.target.write_text("x")
    r.on_task_terminal(run.task_ids[0], "cancelled")
    done = rt.store.get(run.id)
    assert done.status == "cancelled"
    assert done.results["c1"].status == "verified"
    rep = r.report(run.id)
    assert rep.startswith("# CANCELLED:") and "[VERIFIED] c1" in rep
    assert "COMPLETED" not in rep.replace("PARTIALLY COMPLETED", "")


def test_idempotent_and_notifies_once(rt):
    n = []
    r, run = start(rt, notify=n.append)
    tid = run.task_ids[0]
    assert r.on_task_terminal(tid, "done") is True
    snap = rt.store.get(run.id)
    assert r.on_task_terminal(tid, "done") is False
    assert r.on_task_terminal(tid, "failed") is False
    again = rt.store.get(run.id)
    assert (again.status, again.notes, again.updated_at) == (snap.status, snap.notes, snap.updated_at)
    assert len(n) == 1


def test_concurrent_terminal_calls_verify_once(rt):
    gate = threading.Event()
    calls = []

    def slow_obs(tid):
        calls.append(tid)
        gate.wait(2)
        return ""
    r, run = start(rt, observations_fn=slow_obs)
    tid = run.task_ids[0]
    results = []
    t1 = threading.Thread(target=lambda: results.append(r.on_task_terminal(tid, "done")))
    t1.start()
    while not calls:
        pass
    results.append(r.on_task_terminal(tid, "done"))        # second caller while first is mid-verify
    gate.set()
    t1.join(5)
    assert sorted(results) == [False, True] and len(calls) == 1


def test_verification_crash_leaves_run_open_and_retryable(rt, monkeypatch):
    r, run = start(rt)
    tid = run.task_ids[0]
    real = verification.verify_goal
    monkeypatch.setattr(verification, "verify_goal",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("judge exploded")))
    assert r.on_task_terminal(tid, "done") is False
    cur = rt.store.get(run.id)
    assert cur.status == "verifying" and any("judge exploded" in x for x in cur.notes)
    monkeypatch.setattr(verification, "verify_goal", real)
    rt.target.write_text("x")
    tasks.set_task_status(tid, "done")
    assert r.reconcile() == [run.id]                        # retried, not stuck forever
    assert rt.store.get(run.id).status == "completed"


def test_notify_exception_does_not_break_finalisation(rt):
    def bad(_m):
        raise RuntimeError("ui gone")
    r, run = start(rt, notify=bad)
    assert r.on_task_terminal(run.task_ids[0], "done") is True
    assert rt.store.get(run.id).status == "failed"


def test_observations_use_only_done_step_output_and_are_bounded_and_redacted(rt):
    t = tasks.create_task("g")
    a = tasks.add_step(t, 1, "one", "write_file", {}, [])
    b = tasks.add_step(t, 2, "two", "write_file", {}, [])
    tasks.set_step_status(a, "done", result="saved ok key=sk-ABCDEF123456789 " + "z" * 20000)
    tasks.set_step_status(b, "failed", result="FAKE SUCCESS TEXT", error="exit 2")
    text, notes = runner(rt)._collect(t, "failed")
    assert "FAKE SUCCESS TEXT" not in text            # output of a failed step is not evidence
    assert "sk-ABCDEF123456789" not in text and "[REDACTED]" in text
    assert len(text) <= gr.OBSERVATION_TOTAL_CHARS + 400
    assert notes and "failed: exit 2" in notes[0]


# --------------------------------------------------------------- reconcile
def test_reconcile_closes_run_that_never_got_a_task(rt):
    from core.goals import manual_spec
    run = rt.store.create(manual_spec("Save q3", rt.crit))      # status accepted, no task
    r = runner(rt)
    assert r.reconcile() == [run.id]
    done = rt.store.get(run.id)
    assert done.status == "failed" and "nothing was executed" in " ".join(done.notes)
    assert r.reconcile() == []


def test_reconcile_leaves_running_task_alone(rt):
    r, run = start(rt)
    assert r.reconcile() == []
    assert rt.store.get(run.id).status == "executing"


def test_reconcile_without_any_goal_db_creates_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(gr, "DEFAULT_PATH", tmp_path / "never" / "goals.sqlite")
    r = GoalRunner()
    assert r.reconcile() == [] and r._store is None
    assert not (tmp_path / "never").exists()


# -------------------------------------------------------------------- reads
def test_status_report_list_for_missing_and_existing(rt):
    r, run = start(rt)
    assert r.status(424242) is None and r.report(424242) is None
    st = r.status(run.id)
    assert st["status"] == "executing" and st["label"] == "ATTEMPTED"
    assert st["criteria"][0]["state"] == "unchecked" and st["task"]
    assert [g.id for g in r.list_runs()] == [run.id]
    assert not "COMPLETED" in r.report(run.id).replace("PARTIALLY COMPLETED", "")


def test_singleton_configure_get_reset(rt):
    gr.reset()
    assert gr.get_runner() is None
    r = gr.configure(rt.store, declarations_provider=lambda: [])
    assert gr.get_runner() is r
    gr.reset()
    assert gr.get_runner() is None


def test_delegate_async_runs_off_loop(rt):
    import asyncio
    r = runner(rt)
    run = asyncio.run(r.delegate_async("Save q3", rt.crit))
    assert run.status == "executing"
