"""core.microtask — classification and the direct MicroExecutor path."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from core import tasks
from core.microtask import (CONFIRMATION_SENTINEL, MicroExecutor,
                            classify_complexity, is_transient_error)
from tests.unit.test_task_priority import _reset


@pytest.fixture
def db(tmp_path: Path):
    _reset()
    tasks.connect(tmp_path / "mt.sqlite")
    yield
    _reset()


@pytest.fixture(autouse=True)
def _no_killswitch(monkeypatch):
    from core import killswitch
    monkeypatch.setattr(killswitch, "is_active", lambda: False)


# ── classification ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("x", [
    {"tool": "volume", "args": {"level": 30}},
    {"tool": "open_app"},
    {"tool": "open_app", "args": None},
    {"steps": [{"tool": "volume", "args": {}}]},
    "volume(level=30)",
    'open_app{"name": "Safari"}',
    "pause the music",
    "set volume to 30",
    "what time is it",
    "open Safari",
])
def test_micro(x):
    assert classify_complexity(x) == "micro"


@pytest.mark.parametrize("x", [
    "", "   ", None, 42, [], {}, {"args": {}},
    {"tool": "", "args": {}},
    {"tool": "x", "args": "not-a-dict"},
    {"tool": "x", "deps": [1]},
    {"tool": "x", "depends_on": [1]},
    {"tool": "x", "then": {"tool": "y"}},
    {"steps": [{"tool": "a"}, {"tool": "b"}]},
    {"steps": [{"tool": "a", "deps": [1]}]},
    {"steps": []},
    {"tool": "agent", "args": {"goal": "x"}},
    "open safari and then play music",
    "open Safari; play music",
    "first open the browser",
    "build me a website",
    "research the best laptops and compare them",
    "fill the form on this page",
    "open safari and play music",           # two intents
    "do the thing",                         # unknown verb -> unsure
    "x " * 120,
    "set volume to 30 if it is after nine pm",
    "run_plan(goal='x')",
    "1. open mail 2. reply",
])
def test_plan(x):
    assert classify_complexity(x) == "plan"


def test_classify_never_raises_on_weird_objects():
    class Boom:
        def __getattr__(self, n):
            raise RuntimeError

    assert classify_complexity(Boom()) == "plan"
    assert classify_complexity({"tool": object(), "args": {}}) == "plan"


def test_transient_classifier():
    assert is_transient_error(TimeoutError("x"))
    assert is_transient_error(ConnectionResetError("x"))
    assert is_transient_error(RuntimeError("HTTP 503 service unavailable"))
    assert is_transient_error(RuntimeError("rate limit hit, try again"))
    assert not is_transient_error(ValueError("bad"))
    assert not is_transient_error(PermissionError("nope"))
    assert not is_transient_error(RuntimeError("boom"))
    assert not is_transient_error(RuntimeError("invalid timeout"))
    assert not is_transient_error(RuntimeError("needs confirmation, timed out"))


# ── executor ────────────────────────────────────────────────────────────────

class _Sleeps:
    def __init__(self):
        self.calls: list[float] = []

    async def __call__(self, d):
        self.calls.append(d)


def _run(ex, *a, **kw):
    return asyncio.run(ex.run(*a, **kw))


def test_success_async_dispatch_records_history(db):
    async def dispatch(tool, args):
        return f"ok {tool} {args['n']}"
    ex = MicroExecutor(dispatch, sleep=_Sleeps())
    r = _run(ex, "echo", {"n": 7}, timeout_s=5, priority=2)
    assert r.status == "done" and r.result == "ok echo 7"
    assert r.attempts == 1 and r.error is None and r.duration_ms >= 0
    t = tasks.get_task(r.task_id)
    assert t["status"] == "done" and t["kind"] == "micro" and t["priority"] == 2
    step = tasks.task_steps(r.task_id)[0]
    assert step["tool"] == "echo" and step["args"] == {"n": 7}
    assert step["worker"] == "micro" and step["attempts"] == 1
    assert tasks.ready_steps() == []          # never queued for the worker


def test_sync_dispatch_supported(db):
    ex = MicroExecutor(lambda tool, args: "sync-ok", sleep=_Sleeps())
    assert _run(ex, "t", {}, timeout_s=5).result == "sync-ok"


def test_transient_error_retried_with_backoff_then_succeeds(db):
    calls = {"n": 0}
    sl = _Sleeps()

    async def dispatch(tool, args):
        calls["n"] += 1
        if calls["n"] < 3:
            raise ConnectionError("reset")
        return "finally"

    r = _run(MicroExecutor(dispatch, sleep=sl), "t", {}, timeout_s=5, retries=2)
    assert r.status == "done" and r.attempts == 3
    assert sl.calls == [0.25, 0.5]
    assert tasks.task_steps(r.task_id)[0]["attempts"] == 3


def test_transient_retries_exhausted_fails(db):
    async def dispatch(tool, args):
        raise TimeoutError("slow upstream")
    r = _run(MicroExecutor(dispatch, sleep=_Sleeps()), "t", {}, timeout_s=5,
             retries=1)
    assert r.status == "failed" and r.attempts == 2
    assert "TimeoutError" in r.error
    assert tasks.get_task(r.task_id)["status"] == "failed"


@pytest.mark.parametrize("exc", [ValueError("bad arg"),
                                 PermissionError("denied"),
                                 RuntimeError("plain failure")])
def test_non_transient_not_retried(db, exc):
    n = {"c": 0}

    async def dispatch(tool, args):
        n["c"] += 1
        raise exc
    r = _run(MicroExecutor(dispatch, sleep=_Sleeps()), "t", {}, timeout_s=5,
             retries=3)
    assert r.status == "failed" and r.attempts == 1 and n["c"] == 1


def test_timeout_enforced_and_retried(db):
    n = {"c": 0}

    async def dispatch(tool, args):
        n["c"] += 1
        await asyncio.sleep(5)

    r = _run(MicroExecutor(dispatch, sleep=_Sleeps()), "t", {},
             timeout_s=0.05, retries=1)
    assert r.status == "failed" and "timeout" in r.error
    assert n["c"] == 2 and r.attempts == 2
    assert r.duration_ms < 2000


def test_timeout_without_retries_single_attempt(db):
    async def dispatch(tool, args):
        await asyncio.sleep(5)
    r = _run(MicroExecutor(dispatch, sleep=_Sleeps()), "t", {},
             timeout_s=0.05, retries=0)
    assert r.attempts == 1 and r.status == "failed"


def test_sync_dispatch_timeout(db):
    import time as _t
    r = _run(MicroExecutor(lambda t, a: _t.sleep(0.4), sleep=_Sleeps()), "t",
             {}, timeout_s=0.05, retries=0)
    assert r.status == "failed" and "timeout" in r.error


def test_sentinel_result_is_awaiting_user_not_done_and_not_retried(db):
    n = {"c": 0}

    async def dispatch(tool, args):
        n["c"] += 1
        return f"{CONFIRMATION_SENTINEL} I put a confirmation on screen"

    r = _run(MicroExecutor(dispatch, sleep=_Sleeps()), "shell",
             {"command": "rm x"}, timeout_s=5, retries=3,
             verify={"kind": "result_contains", "text": "NEVER"})
    assert r.status == "awaiting_user" and n["c"] == 1 and r.error is None
    assert tasks.get_task(r.task_id)["status"] == "awaiting_user"
    assert tasks.pending_task_count() == 1


def test_sentinel_in_exception_is_awaiting_user(db):
    async def dispatch(tool, args):
        raise RuntimeError(f"{CONFIRMATION_SENTINEL} pending")
    r = _run(MicroExecutor(dispatch, sleep=_Sleeps()), "t", {}, timeout_s=5)
    assert r.status == "awaiting_user"


def test_verify_failure_marks_failed_keeps_result(db):
    async def dispatch(tool, args):
        return "hello"
    r = _run(MicroExecutor(dispatch, sleep=_Sleeps()), "t", {}, timeout_s=5,
             verify={"kind": "result_contains", "text": "bye"})
    assert r.status == "failed" and "bye" in r.error and r.result == "hello"
    assert r.attempts == 1                      # verify failure not retried
    assert tasks.task_steps(r.task_id)[0]["verify"] == {
        "kind": "result_contains", "text": "bye"}


def test_verify_success(db):
    async def dispatch(tool, args):
        return "hello world"
    r = _run(MicroExecutor(dispatch, sleep=_Sleeps()), "t", {}, timeout_s=5,
             verify={"kind": "result_contains", "text": "world"})
    assert r.status == "done"


def test_verify_file_exists(db, tmp_path):
    target = tmp_path / "out.txt"

    async def dispatch(tool, args):
        target.write_text("x")
        return "wrote"
    ok = _run(MicroExecutor(dispatch, sleep=_Sleeps()), "t", {}, timeout_s=5,
              verify={"kind": "file_exists", "path": str(target),
                      "non_empty": True})
    assert ok.status == "done"
    bad = _run(MicroExecutor(dispatch, sleep=_Sleeps()), "t", {}, timeout_s=5,
               verify={"kind": "file_exists", "path": str(tmp_path / "no")})
    assert bad.status == "failed"


@pytest.mark.parametrize("kw", [
    {"tool": ""}, {"tool": None}, {"args": ["x"]}, {"timeout_s": 0},
    {"timeout_s": -1}, {"timeout_s": "5"}, {"retries": -1},
    {"retries": True}, {"verify": "x"}, {"priority": 10}, {"priority": "1"},
])
def test_invalid_inputs_fail_without_raising_or_dispatching(db, kw):
    called = []

    async def dispatch(tool, args):
        called.append(1)
    params = {"tool": "t", "args": {}, "timeout_s": 5, "retries": 0,
              "verify": None, "priority": 5}
    params.update(kw)
    tool = params.pop("tool")
    args = params.pop("args")
    r = _run(MicroExecutor(dispatch, sleep=_Sleeps()), tool, args, **params)
    assert r.status == "failed" and r.attempts == 0 and called == []
    assert tasks.list_tasks() == []             # invalid calls not recorded


def test_killswitch_blocks_dispatch(db, monkeypatch):
    from core import killswitch
    monkeypatch.setattr(killswitch, "is_active", lambda: True)
    called = []

    async def dispatch(tool, args):
        called.append(1)
    r = _run(MicroExecutor(dispatch), "t", {}, timeout_s=5)
    assert r.status == "failed" and "killswitch" in r.error and called == []


def test_store_false_and_unconnected_db_skip_recording(tmp_path):
    _reset()
    async def dispatch(tool, args):
        return "ok"
    r = _run(MicroExecutor(dispatch, store=False), "t", {}, timeout_s=5)
    assert r.status == "done" and r.task_id is None
    r = _run(MicroExecutor(dispatch), "t", {}, timeout_s=5)   # no DB connected
    assert r.status == "done" and r.task_id is None


def test_store_failure_never_breaks_result(db):
    class Bad:
        def record_completed(self, *a, **k):
            raise RuntimeError("disk full")

    async def dispatch(tool, args):
        return "ok"
    r = _run(MicroExecutor(dispatch, store=Bad()), "t", {}, timeout_s=5)
    assert r.status == "done" and r.task_id is None


def test_custom_store_receives_fields():
    seen = {}

    class Rec:
        def record_completed(self, goal, tool, args, **kw):
            seen.update(goal=goal, tool=tool, args=args, **kw)
            return 42

    async def dispatch(tool, args):
        raise ValueError("nope")
    r = _run(MicroExecutor(dispatch, store=Rec(), worker_name="w"), "t",
             {"a": 1}, timeout_s=5, priority=1)
    assert r.task_id == 42 and seen["status"] == "failed"
    assert seen["kind"] == "micro" and seen["priority"] == 1
    assert seen["worker"] == "w" and "ValueError" in seen["error"]


def test_cancellation_propagates(db):
    async def main():
        async def dispatch(tool, args):
            await asyncio.sleep(10)
        t = asyncio.create_task(
            MicroExecutor(dispatch, sleep=_Sleeps()).run("t", {}, timeout_s=30))
        await asyncio.sleep(0.05)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
    asyncio.run(main())


def test_run_sync_wrapper(db):
    ex = MicroExecutor(lambda t, a: "x", sleep=_Sleeps())
    assert ex.run_sync("t", {}, timeout_s=5).status == "done"


def test_metrics_reflect_micro_runs(db):
    async def dispatch(tool, args):
        if tool == "bad":
            raise ValueError("x")
        return "ok"
    ex = MicroExecutor(dispatch, sleep=_Sleeps())
    _run(ex, "good", {}, timeout_s=5)
    _run(ex, "good", {}, timeout_s=5)
    _run(ex, "bad", {}, timeout_s=5)
    m = {r["key"]: r for r in tasks.task_metrics("tool")}
    assert m["good"]["success_rate"] == 1.0 and m["bad"]["success_rate"] == 0.0
    assert tasks.task_metrics("worker")[0]["key"] == "micro"
