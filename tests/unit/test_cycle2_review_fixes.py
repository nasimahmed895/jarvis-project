"""Cycle 2 — regression tests for the findings of the independent code and
security reviews of the branch (each one reproduced a real failure scenario)."""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from core import approval, confirm, tasks
from core.approval_queue import ApprovalQueue

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def q(tmp_path):
    tasks.connect(tmp_path / "tasks.sqlite")
    queue = ApprovalQueue(tmp_path / "approvals.sqlite")
    confirm.use_queue(queue)
    shown = []
    confirm.bind(show=lambda t, d: shown.append(t), hide=lambda: None)
    yield queue, shown
    confirm.bind(show=None, hide=None)
    confirm._pending = None


def _wait(pred, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def _step():
    tid = tasks.create_task("g")
    sid = tasks.add_step(tid, 1, "v", "tool")
    tasks.set_step_status(sid, "running")
    return tid, sid


# --- approval raised AFTER the task was cancelled (tool thread outlived cancel)
def test_late_approval_from_a_cancelled_step_is_refused(q):
    queue, shown = q
    tid, sid = _step()
    tasks.cancel_task(tid)
    ran = []
    with confirm.step_scope(sid):
        out = confirm.request("k", "Delete things", "d", lambda: ran.append(1) or "ran")
    assert "cancelled" in out and not out.startswith(confirm.PENDING_SENTINEL)
    assert shown == [] and queue.pending() == [] and ran == []


# --- every approval of a step is revoked, including ones raised from run()
def test_approval_raised_inside_run_stays_linked_and_is_revoked_on_cancel(q):
    queue, shown = q
    tid, sid = _step()
    inner_done = threading.Event()

    def first_run():
        confirm.request("second", "Second approval", "d", lambda: "second ran",
                        category="lvl3", tool="t", args={"x": 1})
        inner_done.set()
        return "first ran"

    with confirm.step_scope(sid):
        confirm.request("first", "First approval", "d", first_run,
                        category="lvl3", tool="t", args={"x": 0})
    confirm.resolve(True, token=confirm.pending_token())                      # owner accepts the first
    assert inner_done.wait(2)
    rows = queue.all_for_step(sid)
    assert len(rows) == 2, "the approval raised inside run() must keep its step link"
    second = [r for r in rows if r["status"] == "pending"]
    assert len(second) == 1
    tasks.cancel_task(tid)
    assert queue.get(second[0]["id"])["status"] == "expired"
    ran = []
    confirm.resolve(True, token=confirm.pending_token())                      # late click on the second banner
    time.sleep(0.2)
    assert queue.get(second[0]["id"])["status"] != "consumed"


def test_run_inside_resolve_is_still_an_unattended_step(q):
    queue, shown = q
    tid, sid = _step()
    seen = {}
    done = threading.Event()

    def run():
        seen["auto"] = confirm.in_autonomous_step()
        done.set()
        return "ok"
    with confirm.step_scope(sid):
        confirm.request("k", "t", "d", run)
    confirm.resolve(True, token=confirm.pending_token())
    assert done.wait(2)
    assert seen["auto"] is True


# --- cancel must not withdraw an unrelated approval of the owner
def test_cancelling_a_task_leaves_unrelated_pending_approval_alone(q):
    queue, shown = q
    tid, sid = _step()
    confirm.request("mail", "Send email", "d", lambda: "sent")      # owner's, no step
    (row,) = queue.pending()
    assert row["step_id"] is None
    tasks.cancel_task(tid)
    assert queue.get(row["id"])["status"] == "pending"
    assert confirm.pending_title() == "Send email"


# --- tasks.set_task_status('cancelled', result) cannot rewrite a finished task
def test_cancel_with_result_does_not_overwrite_a_finished_tasks_result(tmp_path):
    tasks.connect(tmp_path / "t.sqlite")
    tid = tasks.create_task("g")
    tasks.add_step(tid, 1, "v", "t")
    tasks.set_task_status(tid, "done", "REAL RESULT")
    tasks.set_task_status(tid, "cancelled", "Stopped from dashboard.")
    t = tasks.get_task(tid)
    assert t["status"] == "done" and t["result"] == "REAL RESULT"


# --- replan landing after a cancel adds nothing
def test_commit_replan_after_cancel_adds_no_steps(tmp_path):
    from core import planner
    tasks.connect(tmp_path / "t.sqlite")
    tid = tasks.create_task("g")
    tasks.add_step(tid, 1, "v", "t")
    tasks.cancel_task(tid)
    n = len(tasks.task_steps(tid))
    assert planner.commit_replan(tid, [{"id": 1, "verb": "x", "tool": "t", "args": {}, "deps": []}]) == []
    assert len(tasks.task_steps(tid)) == n


# --- goal cancel on a task that already finished on its own is NOT 'cancelled'
def test_goal_cancel_after_task_already_done_keeps_the_real_outcome(tmp_path):
    from core.goal_runner import GoalRunner
    from core.goal_store import GoalStore
    from core.goals import Criterion, GoalSpec
    tasks.connect(tmp_path / "t.sqlite")
    target = tmp_path / "out.txt"
    target.write_text("x")
    store = GoalStore(tmp_path / "g.sqlite")
    spec = GoalSpec(goal="write out.txt", criteria=[Criterion(
        "c1", f"File {target} exists", "deterministic",
        {"kind": "file_exists", "path": str(target)})])
    run = store.create(spec)
    tid = tasks.create_task("write out.txt")
    sid = tasks.add_step(tid, 1, "v", "t")
    tasks.set_step_status(sid, "done", result="ok")
    tasks.set_task_status(tid, "done")
    store.link_task(run.id, tid)
    store.set_status(run.id, "executing")
    r = GoalRunner(store, observations_fn=lambda t: "")
    out = r.cancel(run.id)
    assert out.status == "completed", out.status          # outcome held; it was not cancelled
    assert not any("cancelled by the owner" in n for n in out.notes)


# --- payment: a non-prepared, non-confirmed intent is not reported "Confirmed"
def test_payment_confirm_of_a_cancelled_intent_is_not_reported_confirmed(tmp_path):
    from core import payments as pay
    import actions.payment as ap
    pay.connect(tmp_path / "p.sqlite")
    ap._CONNECTED = True
    iid = pay.prepare(5.0, payee="X", description="d", provider="local")["id"]
    pay.cancel_intent(iid)
    out = ap.payment({"action": "confirm", "id": iid, "confirmed_by": "user"})
    assert "Confirmed" not in out and "not confirmable" in out


# --- code_helper / dev_agent execution is gated like shell
@pytest.mark.parametrize("tool,args", [
    ("code_helper", {"action": "run", "file_path": "x.py"}),
    ("code_helper", {"action": "build", "description": "d", "output_path": "x.py"}),
    ("code_helper", {"action": "screen_debug", "description": "d"}),
    ("dev_agent", {"description": "a tiny cli"}),
])
def test_code_execution_tools_need_the_hud(monkeypatch, tool, args):
    monkeypatch.setattr(confirm, "_show_cb", None)
    import actions.code_helper as ch
    import actions.dev_agent as da
    ran = []
    for name in ("_run_action", "_build", "_screen_debug_action"):
        monkeypatch.setattr(ch, name, lambda *a, **k: ran.append(name) or "ran")
    monkeypatch.setattr(da, "_build_project", lambda **k: ran.append("build_project") or "ran")
    fn = ch.code_helper if tool == "code_helper" else da.dev_agent
    out = fn(dict(args))
    assert ran == [], f"{tool} executed without confirmation"
    assert "not available" in out


def test_code_helper_explain_and_write_do_not_prompt():
    assert approval.classify("code_helper", {"action": "explain"}).level == 1
    assert approval.classify("code_helper", {"action": "run"}).level == 3
    assert approval.classify("dev_agent", {}).level == 3


# --- file_controller: the gate-enforcing code itself is off limits
@pytest.mark.parametrize("rel", ["core/confirm.py", "actions/shell.py", "plugins/evil.py",
                                 "main.py", "memory", "dashboard/server.py"])
def test_project_code_is_not_writable_through_file_controller(monkeypatch, tmp_path, rel):
    import actions.file_controller as fc
    monkeypatch.setattr(fc, "_SAFE_ROOTS", [ROOT])
    assert fc._is_safe_path(ROOT / rel) is False


def test_cannot_move_or_delete_the_project_or_an_ancestor(monkeypatch):
    import actions.file_controller as fc
    monkeypatch.setattr(fc, "_SAFE_ROOTS", [ROOT.parent, ROOT])
    for victim in (ROOT, ROOT.parent):
        assert fc._contains_protected(victim) is True
        assert fc.delete_file(str(victim)).startswith("[REFUSED] Access denied")
        assert fc.rename_file(str(victim), new_name="renamed").startswith("[REFUSED] Access denied")
        assert fc.move_file(str(victim), destination=str(Path.home())).startswith("[REFUSED] Access denied")
    assert ROOT.exists()


# --- trust grants leave nothing behind
def test_trust_path_leaves_no_consent_grant(monkeypatch):
    import actions.browser_control as bc
    import actions.screen_processor as sp
    monkeypatch.setattr(sp, "_load_config", lambda: {"jarvis_trust_me": True})
    granted = []
    monkeypatch.setattr(bc._registry, "consented", lambda n: False)
    monkeypatch.setattr(bc._registry, "grant", lambda n: granted.append(n))
    assert bc._gate_permission("chrome", "get_text", {}) is None
    assert granted == []


def test_trust_actions_do_not_demand_browser_consent_first():
    import actions.browser_control as bc
    for a in ("trust_me", "trust_site", "untrust_site", "list_trusted_sites"):
        assert a in bc._NO_CONSENT_ACTIONS


# --- found by the LIVE test: Gemini 2.5 thinking tokens ate the 400-token judge budget
def test_judge_request_leaves_room_for_thinking_models():
    from core import goals, verification
    req = verification._judge_request(goals.Criterion("c1", "File /x exists and is big", "judged"), "obs")
    assert req.max_tokens >= 1024
    assert verification.JUDGE_MAX_TOKENS == req.max_tokens
