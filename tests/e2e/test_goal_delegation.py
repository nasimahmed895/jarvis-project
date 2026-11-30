"""
End-to-end goal delegation: REAL TaskWorker + REAL tasks sqlite + REAL GoalStore
+ REAL planner/validation + REAL verification. Only the LLM backend (scripted
llm_seam backend) and the tool dispatcher (real side effects inside tmp_path)
are fakes. Assertions are on persisted state AND on the rendered report text.

"A click is not success; a generated file is not a completed task."
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path

import pytest

from core import confirm, goals, journal, llm_seam, tasks
from core import verification
from core import worker as worker_mod
from core.approval_queue import ApprovalQueue
from core.goal_runner import GoalRunner
from core.goal_store import GoalStore
from core.microtask import MicroExecutor, classify_complexity
from core.worker import TaskWorker
from tests.unit._providers_fakes import FakeAdapter, make_router

pytestmark = pytest.mark.e2e

CLOSED = ("completed", "partial", "blocked", "failed", "cancelled")
DECLS = [{"name": n, "description": f"{n} tool"} for n in
         ("write_file", "lie", "gated", "boom")]


# ------------------------------------------------------------------ fakes
class ScriptedBackend:
    """llm_seam backend. `criteria` / `plan` are the JSON the 'model' returns;
    None simulates a dead model."""

    def __init__(self, criteria=None, plan=None):
        self.criteria, self.plan, self.calls = criteria, plan, []

    def json(self, prompt, *, tier, system, schema_hint, timeout_ms):
        if "ACCEPTANCE CRITERIA" in system:
            self.calls.append("criteria")
            return self.criteria
        if "planning brain" in system:
            self.calls.append("plan")
            return self.plan
        self.calls.append("other")
        return None

    def text(self, prompt, *, tier, system, timeout_ms):
        self.calls.append("text")
        return ""


class FakeTools:
    """Async tool dispatcher with REAL side effects."""

    def __init__(self):
        self.calls: list = []

    async def __call__(self, tool, args):
        self.calls.append((tool, dict(args)))
        if tool == "write_file":
            return self._write(args)
        if tool == "lie":
            return "ok, file written"                       # nothing is written
        if tool == "boom":
            raise RuntimeError("disk on fire")
        if tool == "gated":
            return confirm.request(
                key="gated_write", title="Write the report file",
                detail=str(args.get("path")), run=lambda: self._write(args),
                category="file_write", tool="gated", args=dict(args))
        raise AssertionError(f"unexpected tool {tool}")

    @staticmethod
    def _write(args):
        p = Path(args["path"])
        content = str(args.get("content", ""))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"wrote {len(content)} bytes to {p}"


class WorkerThread:
    """A real TaskWorker running in its own asyncio loop on a thread."""

    def __init__(self, tools, queue, notes, listener=None):
        self.tools, self.queue, self.notes, self.listener = tools, queue, notes, listener
        self.loop = None
        self.worker = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        asyncio.run(self._main())

    async def _main(self):
        self.loop = asyncio.get_running_loop()
        self.worker = TaskWorker(dispatch=self.tools, notify=self.notes.append,
                                 approval_queue=self.queue)   # no declarations: no replan
        if self.listener:
            self.worker.add_terminal_listener(self.listener)
        self._ready.set()
        await self.worker.run()
        await self.worker.drain_terminal_listeners()

    def start(self):
        self._thread.start()
        assert self._ready.wait(5), "worker did not start"
        return self

    def stop(self):
        if self._thread.is_alive() and self.loop is not None and self.worker is not None:
            try:
                self.loop.call_soon_threadsafe(self.worker.stop)
            except RuntimeError:        # loop already closed: worker is down
                pass
        self._thread.join(8)


def wait_until(pred, timeout=15.0, what="condition"):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


# --------------------------------------------------------------- harness
class Env:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.out = tmp_path / "out"
        self.out.mkdir()
        self.target = self.out / "report.txt"
        self.goal_db = tmp_path / "goals.sqlite"
        self.queue = ApprovalQueue(tmp_path / "approvals.sqlite")
        self.tools = FakeTools()
        self.notes: list = []        # worker progress lines
        self.announced: list = []    # GoalRunner notify lines
        self.store = GoalStore(self.goal_db)
        self.runner = self.make_runner(self.store)
        self.thread = None

    def make_runner(self, store, **kw):
        kw.setdefault("declarations_provider", lambda: list(DECLS))
        kw.setdefault("notify", self.announced.append)
        return GoalRunner(store, **kw)

    def start_worker(self, listener="runner"):
        cb = self.runner.on_task_terminal if listener == "runner" else listener
        self.thread = WorkerThread(self.tools, self.queue, self.notes, cb).start()
        return self.thread

    def wait_closed(self, run_id, timeout=15.0):
        return wait_until(lambda: (lambda r: r if r.status in CLOSED else None)(self.store.get(run_id)),
                          timeout, f"goal {run_id} to close")

    # scripted model replies
    def file_criteria(self, extra=None):
        c = [{"text": f"File {self.target} exists and is not empty", "kind": "deterministic",
              "spec": {"kind": "file_exists", "path": str(self.target), "non_empty": True}}]
        return {"criteria": c + list(extra or [])}

    def wrote_criterion(self):
        return {"text": "The write tool reported wrote 11 bytes", "kind": "deterministic",
                "spec": {"kind": "result_contains", "text": "wrote 11 bytes"}}

    def plan(self, tool="write_file", extra_steps=()):
        steps = [{"id": 1, "verb": "write the report file", "tool": tool,
                  "args": {"path": str(self.target), "content": "hello world"},
                  "deps": [], "verify": None}]
        steps += list(extra_steps)
        return {"plan": steps}


@pytest.fixture
def env(tmp_path, monkeypatch):
    # The worker's arg-repair pass would call the real Gemini client: forbid it.
    monkeypatch.setattr(worker_mod._gem, "as_json", lambda *a, **k: None)
    tasks.connect(tmp_path / "tasks.sqlite")
    journal.connect(tmp_path / "journal")
    e = Env(tmp_path)
    confirm.use_queue(e.queue)
    confirm.bind(show=lambda t, d: None, hide=lambda: None)
    yield e
    if e.thread:
        e.thread.stop()
    llm_seam.set_backend(None)
    confirm.bind(show=None, hide=None)
    confirm._pending = None
    e.store.close()


def script(env, criteria=None, plan=None):
    b = ScriptedBackend(criteria, plan)
    llm_seam.set_backend(b)
    return b


def not_completed(text: str) -> bool:
    return "COMPLETED" not in text.replace("PARTIALLY COMPLETED", "")


# ---------------------------------------------------------- a. happy path
def test_a_happy_path_completed_with_file_evidence(env):
    script(env, env.file_criteria([env.wrote_criterion()]), env.plan())
    env.start_worker()
    run = env.runner.delegate("Write hello world into the report file")
    # The worker can finish before delegate() returns; both are legitimate.
    assert run.status in ("executing", "verifying", "completed") and len(run.task_ids) == 1
    assert run.feasibility and run.feasibility.feasible
    done = env.wait_closed(run.id)

    assert done.status == "completed"
    assert env.target.read_text() == "hello world"           # the real side effect
    assert goals.can_complete(done.criteria, done.results)
    assert all(r.status == "verified" and r.evidence.strip() for r in done.results.values())
    assert done.results["c1"].verifier == "code:file_exists"
    rep = env.runner.report(run.id)
    assert rep.startswith("# COMPLETED:")
    assert "[VERIFIED] c1" in rep and "[VERIFIED] c2" in rep
    assert f"path {env.target} exists" in rep                # the file_exists evidence
    assert tasks.get_task(done.task_ids[0])["status"] == "done"
    wait_until(lambda: env.announced, what="notification")
    assert env.announced == [f"Goal #{run.id} COMPLETED: Write hello world into the report file"]


# ------------------------------------------------------- b. lying tool
def test_b_lying_tool_is_not_a_completed_goal(env):
    script(env, env.file_criteria(), env.plan(tool="lie"))
    env.start_worker()
    run = env.runner.delegate("Write the report file")
    done = env.wait_closed(run.id)

    assert tasks.get_task(done.task_ids[0])["status"] == "done"   # the TASK believes it succeeded
    assert not env.target.exists()
    assert done.status == "failed"
    assert not goals.can_complete(done.criteria, done.results)
    assert done.results["c1"].status == "failed"
    rep = env.runner.report(run.id)
    assert not_completed(rep) and "ATTEMPTED" in rep
    assert "[FAILED] c1" in rep and "missing path" in rep
    wait_until(lambda: env.announced, what="notification")
    assert all(not_completed(m) for m in env.announced)
    assert "ATTEMPTED" in env.announced[0] and "unproven: c1" in env.announced[0]


# ------------------------------------------- c. no usable criteria, dead LLM
def test_c_dead_llm_blocks_and_asks_owner(env):
    b = script(env, None, None)                    # model returns nothing at all
    env.start_worker()
    run = env.runner.delegate("Make my project better somehow")
    assert run.status == "blocked" and run.criteria_source == "manual_required"
    assert b.calls == ["criteria"]                 # never reached the planner
    assert env.tools.calls == [] and tasks.list_tasks() == [] and run.task_ids == []
    assert any("acceptance criteria are required from the owner" in x for x in run.blockers)
    rep = env.runner.report(run.id)
    assert rep.startswith("# BLOCKED:") and not_completed(rep)
    assert "Tell me how you will judge this goal as done" in rep
    assert "Owner must supply 2-6 concrete, checkable acceptance criteria" in rep


def test_c_vague_model_criteria_and_vague_owner_criteria_both_block(env):
    b = script(env, {"criteria": [{"text": "it works", "kind": "judged"},
                                  {"text": "task is done", "kind": "judged"}]}, env.plan())
    run = env.runner.delegate("Do the thing")
    assert run.status == "blocked" and "plan" not in b.calls
    run2 = env.runner.delegate("Do the thing", criteria=["everything is fine"])
    assert run2.status == "blocked" and run2.criteria_source == "manual_required"
    assert env.tools.calls == [] and tasks.list_tasks() == []


# ---------------------------------------------------- d. missing tool
def test_d_missing_tool_blocks_before_execution(env):
    plan = env.plan(tool="send_fax")
    b = script(env, env.file_criteria(), plan)
    env.start_worker()
    run = env.runner.delegate("Fax the report file")
    assert run.status == "blocked"
    assert run.feasibility.missing_tools == ["send_fax"]
    assert any("send_fax" in x for x in run.blockers)
    assert env.tools.calls == [] and tasks.list_tasks() == []     # nothing was even queued
    assert not env.target.exists()
    rep = env.runner.report(run.id)
    assert rep.startswith("# BLOCKED:") and "Make the tool 'send_fax' available" in rep


# ----------------------------------------------------- e. gated step
def _park(env, run):
    tid = run.task_ids[0]
    wait_until(lambda: any(s["status"] == "awaiting_user" for s in tasks.task_steps(tid)),
               what="step to park as awaiting_user")
    return tid


def test_e_gated_step_parks_then_completes_on_approval(env):
    script(env, env.file_criteria(), env.plan(tool="gated"))
    env.start_worker()
    run = env.runner.delegate("Write the report file after I approve")
    assert run.feasibility.needs_approval, "gated step must be recorded as a warning"
    tid = _park(env, run)

    time.sleep(1.3)                                  # let the worker sweep run: still parked
    cur = env.store.get(run.id)
    assert cur.status == "executing"                 # not completed, not failed
    assert not env.target.exists() and env.announced == []
    assert not_completed(env.runner.report(run.id))
    assert tasks.get_task(tid)["status"] == "running"

    confirm.resolve(True, token=confirm.pending_token())
    done = env.wait_closed(run.id)
    assert done.status == "completed" and env.target.read_text() == "hello world"
    rep = env.runner.report(run.id)
    assert rep.startswith("# COMPLETED:") and f"path {env.target} exists" in rep
    assert env.tools.calls.count(("gated", env.tools.calls[0][1])) == 1   # dispatched once only


def test_e_gated_step_denied_is_not_completed_and_report_says_why(env):
    script(env, env.file_criteria(), env.plan(tool="gated"))
    env.start_worker()
    run = env.runner.delegate("Write the report file after I approve")
    _park(env, run)
    confirm.resolve(False)
    done = env.wait_closed(run.id)

    assert done.status == "failed" and not env.target.exists()
    assert tasks.get_task(done.task_ids[0])["status"] == "failed"
    rep = env.runner.report(run.id)
    assert not_completed(rep) and "ATTEMPTED" in rep
    assert "user denied" in rep and "[FAILED] c1" in rep
    wait_until(lambda: env.announced, what="notification")
    assert all(not_completed(m) for m in env.announced)


# ------------------------------------------ f. judged, independent judge
def judge_reply(passed=True, confidence=0.95, evidence="the note states Q3 revenue is 4.2M"):
    return json.dumps({"passed": passed, "evidence": evidence, "confidence": confidence})


JUDGED = {"text": "The saved report states the Q3 revenue is 4.2M", "kind": "judged"}


def judged_run(env, adapters, **delegate_kw):
    router, _ = make_router(adapters, order=[a.name for a in adapters])
    runner = env.make_runner(env.store, router_provider=lambda: router)
    env.runner = runner
    script(env, env.file_criteria([JUDGED]), env.plan())
    env.start_worker(listener=runner.on_task_terminal)
    run = runner.delegate("Write the Q3 report file", **delegate_kw)
    return runner, run, env.wait_closed(run.id)


def test_f_independent_judge_confident_pass_completes(env):
    a, b = FakeAdapter("a", ["EXECUTOR MUST NOT JUDGE"]), FakeAdapter("b", [judge_reply()])
    _, run, done = judged_run(env, [a, b], executor_provider="a")
    assert done.status == "completed"
    assert a.calls == [] and len(b.calls) == 1                 # judge != executor
    r = done.results["c2"]
    assert r.verified_by == "independent-provider" and r.verifier == "judge:b"
    assert r.evidence == "the note states Q3 revenue is 4.2M"


def test_f_uncertain_judge_leaves_goal_partial(env):
    a, b = FakeAdapter("a", ["x"]), FakeAdapter("b", [judge_reply(confidence=0.3)])
    runner, run, done = judged_run(env, [a, b], executor_provider="a")
    assert done.status == "partial"
    assert done.results["c1"].status == "verified" and done.results["c2"].status == "unverified"
    rep = runner.report(run.id)
    assert rep.startswith("# PARTIALLY COMPLETED:") and "[UNVERIFIED] c2" in rep
    assert "confidence 0.30" in rep or "below" in rep


def test_f_single_provider_is_capped_at_partial(env):
    a = FakeAdapter("a", [judge_reply()])
    runner, run, done = judged_run(env, [a], executor_provider="a")
    assert done.status == "partial"                              # self-verification only
    assert done.results["c2"].verified_by == "same-provider"
    rep = runner.report(run.id)
    assert "independent verification was not possible" in rep
    assert "second AI provider" in rep and not_completed(rep)


def test_f_owner_can_accept_single_provider(env):
    a = FakeAdapter("a", [judge_reply()])
    runner, run, done = judged_run(env, [a], executor_provider="a",
                                   owner_confirms_single_provider=True)
    assert done.status == "completed"
    assert any("owner allowed self-verification" in n for n in done.notes)


# ------------------------------------------------- g. restart / resume
def test_g_restart_reconcile_produces_report_exactly_once(env):
    script(env, env.file_criteria([env.wrote_criterion()]), env.plan())
    run = env.runner.delegate("Write hello world into the report file")   # no worker yet
    assert run.status == "executing"
    env.start_worker(listener=None)             # the task finishes while the runner is "down"
    tid = run.task_ids[0]
    wait_until(lambda: tasks.get_task(tid)["status"] == "done", what="task done")
    env.thread.stop()
    assert env.store.get(run.id).status == "executing" and env.announced == []

    store2 = GoalStore(env.goal_db)             # "restart": fresh handle + fresh runner
    announced2: list = []
    runner2 = GoalRunner(store2, notify=announced2.append,
                         declarations_provider=lambda: list(DECLS))
    assert runner2.reconcile() == [run.id]
    done = store2.get(run.id)
    assert done.status == "completed"
    rep = runner2.report(run.id)
    assert rep.startswith("# COMPLETED:") and f"path {env.target} exists" in rep
    assert announced2 == [f"Goal #{run.id} COMPLETED: Write hello world into the report file"]

    before = (done.updated_at, done.completed_at, list(done.notes), rep)
    assert runner2.reconcile() == []            # idempotent
    assert runner2.on_task_terminal(tid, "done") is False
    after = store2.get(run.id)
    assert (after.updated_at, after.completed_at, list(after.notes),
            runner2.report(run.id)) == before
    assert len(announced2) == 1
    store2.close()


def test_g_reconcile_leaves_runs_with_a_waiting_task_executing(env):
    script(env, env.file_criteria(), env.plan(tool="gated"))
    env.start_worker(listener=None)
    run = env.runner.delegate("Write the report file after I approve")
    _park(env, run)
    assert env.runner.reconcile() == []
    assert env.store.get(run.id).status == "executing"
    confirm.resolve(True, token=confirm.pending_token())                       # resolve so the worker thread can wind down
    wait_until(lambda: tasks.get_task(run.task_ids[0])["status"] == "done", what="task done")
    assert env.runner.reconcile() == [run.id]
    assert env.store.get(run.id).status == "completed"


# ---------------------------------------- failing tool after real progress
def test_failed_task_with_partial_evidence_is_partial_never_completed(env):
    step2 = {"id": 2, "verb": "explode", "tool": "boom", "args": {}, "deps": [1], "verify": None}
    crit = env.file_criteria([{"text": "The upload tool reported uploaded 11 bytes",
                               "kind": "deterministic",
                               "spec": {"kind": "result_contains", "text": "uploaded 11 bytes"}}])
    script(env, crit, env.plan(extra_steps=[step2]))
    env.start_worker()
    run = env.runner.delegate("Write the file then upload it")
    done = env.wait_closed(run.id)
    assert tasks.get_task(done.task_ids[0])["status"] == "failed"
    assert env.target.exists()
    assert done.status == "partial"                  # file proven, upload not
    assert done.results["c1"].status == "verified" and done.results["c2"].status == "failed"
    rep = env.runner.report(run.id)
    assert rep.startswith("# PARTIALLY COMPLETED:")
    assert "disk on fire" in rep and "the task ended as 'failed'" in rep


# ----------------------------------------------- h. micro-task contrast
def test_h_micro_task_creates_no_plan_and_no_goal(env):
    b = script(env, env.file_criteria(), env.plan())
    request = {"tool": "write_file", "args": {"path": str(env.target), "content": "hello world"}}
    assert classify_complexity(request) == "micro"
    assert classify_complexity("Write the report and then upload it, then email me") == "plan"
    ex = MicroExecutor(env.tools)
    res = asyncio.run(ex.run("write_file", request["args"], timeout_s=5))
    assert res.status == "done" and env.target.read_text() == "hello world"
    assert b.calls == []                                       # no criteria call, no planner call
    assert env.store.list_runs() == []                         # no goal row
    rows = tasks.list_tasks()
    assert len(rows) == 1 and rows[0]["kind"] == "micro"
    assert len(tasks.task_steps(rows[0]["id"])) == 1 and rows[0]["status"] == "done"
