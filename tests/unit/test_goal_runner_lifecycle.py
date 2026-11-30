"""Phase 0 / C6 - goal runner reconnect lifecycle.

Before: main.py built a NEW GoalRunner and a NEW reconcile thread on every
Live-session reconnect. Two runners have two `_finishing` sets, so the same
run could be verified (an LLM judge call each) and announced twice; repeated
reconnects stacked sweep threads. These tests pin the fixed lifecycle:
one runner per process, one sweep thread at a time, graceful shutdown,
restart after shutdown, and no lost reconcile request."""
from __future__ import annotations

import threading
import time

import pytest

from core import goal_runner as gr
from core import tasks
from core.goal_runner import GoalRunner
from core.goal_store import GoalStore

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset():
    gr.reset()
    yield
    gr.reset()


@pytest.fixture
def store(tmp_path):
    tasks.connect(tmp_path / "tasks.sqlite")
    s = GoalStore(tmp_path / "goals.sqlite")
    yield s
    s.close()


class GatedRunner(GoalRunner):
    """reconcile() blocks on a gate so a sweep can be held 'mid-execution'."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.gate = threading.Event()
        self.entered = threading.Event()
        self.calls = 0
        self.calls_lock = threading.Lock()

    def reconcile(self):
        with self.calls_lock:
            self.calls += 1
        self.entered.set()
        self.gate.wait(5)
        return []


def _sweep_threads():
    return [t for t in threading.enumerate() if t.name == "goal-reconcile" and t.is_alive()]


def _wait(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


def test_normal_startup_runs_one_sweep_off_the_calling_thread(store):
    r = GatedRunner(store)
    assert r.start_reconcile() is True
    assert r.entered.wait(2)
    assert threading.current_thread().name != "goal-reconcile"   # caller not blocked
    r.gate.set()
    assert _wait(lambda: not r.reconcile_running())
    assert r.calls == 1 and r._rec_starts == 1


def test_ensure_configured_reuses_the_runner_across_reconnects(store):
    notes1, notes2 = [], []
    a = gr.ensure_configured(store, notify=notes1.append, declarations_provider=lambda: [])
    b = gr.ensure_configured(notify=notes2.append, declarations_provider=lambda: [1])
    assert a is b is gr.get_runner()
    assert b._notify == notes2.append                # providers refreshed
    assert b.store is store                          # store, locks, claims kept
    with pytest.raises(TypeError):
        gr.ensure_configured(bogus=1)


def test_single_reconnect_does_not_start_a_second_thread(store):
    r = GatedRunner(store)
    assert r.start_reconcile() is True
    assert r.entered.wait(2)
    assert r.start_reconcile() is False              # reconnect while sweeping
    assert len(_sweep_threads()) == 1
    r.gate.set()
    # the folded request is honoured by one follow-up pass on the SAME thread
    assert _wait(lambda: not r.reconcile_running())
    assert r.calls == 2 and r._rec_starts == 1


def test_repeated_reconnects_collapse_into_one_follow_up_pass(store):
    r = GatedRunner(store)
    r.start_reconcile()
    assert r.entered.wait(2)
    results = [r.start_reconcile() for _ in range(25)]
    assert results == [False] * 25
    assert len(_sweep_threads()) == 1
    r.gate.set()
    assert _wait(lambda: not r.reconcile_running())
    assert r.calls == 2 and r._rec_starts == 1


def test_concurrent_reconnect_attempts_start_exactly_one_thread(store):
    r = GatedRunner(store)
    barrier = threading.Barrier(12)
    started = []

    def hit():
        barrier.wait()
        started.append(r.start_reconcile())
    ts = [threading.Thread(target=hit) for _ in range(12)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(5)
    assert started.count(True) == 1 and r._rec_starts == 1
    assert len(_sweep_threads()) <= 1
    r.gate.set()
    assert _wait(lambda: not r.reconcile_running())


def test_main_path_reconnect_loop_creates_one_runner_and_one_thread(store):
    """Simulates main.py's per-session block run N times (N reconnects)."""
    seen = set()
    for _ in range(10):
        r = gr.ensure_configured(store, declarations_provider=lambda: [])
        seen.add(id(r))
        r.start_reconcile()
    assert len(seen) == 1
    assert _wait(lambda: not gr.get_runner().reconcile_running())
    assert gr.get_runner()._rec_starts <= 10 and len(_sweep_threads()) == 0


def test_disconnect_during_execution_keeps_state_consistent(store):
    """A reconnect while a run is being verified neither duplicates nor drops it."""
    from core.goals import manual_spec
    run = store.create(manual_spec("Save q3", [{"text": "x exists", "kind": "deterministic",
                                               "spec": {"kind": "file_exists", "path": "/nonexistent/x"}}]))
    r = gr.ensure_configured(store, declarations_provider=lambda: [])
    r.start_reconcile()
    gr.ensure_configured(declarations_provider=lambda: [])   # reconnect mid-sweep
    r.start_reconcile()
    assert _wait(lambda: not r.reconcile_running())
    done = store.get(run.id)
    assert done.status == "failed"
    assert " ".join(done.notes).count("nothing was executed") == 1   # closed exactly once


def test_shutdown_during_execution_is_graceful_and_lets_current_pass_finish(store):
    r = GatedRunner(store)
    r.start_reconcile()
    assert r.entered.wait(2)
    r.start_reconcile()                  # a follow-up is queued ...
    stopper = threading.Thread(target=lambda: r.shutdown(5))
    stopper.start()
    time.sleep(0.05)
    assert r.reconcile_running()         # ... current pass is not killed
    r.gate.set()
    stopper.join(5)
    assert not r.reconcile_running()
    assert r.calls == 1                  # ... and the follow-up is dropped on shutdown


def test_shutdown_reports_timeout_honestly(store):
    r = GatedRunner(store)
    r.start_reconcile()
    assert r.entered.wait(2)
    assert r.shutdown(0.05) is False     # still running: not reported as stopped
    r.gate.set()
    assert _wait(lambda: not r.reconcile_running())


def test_restart_after_shutdown(store):
    r = GatedRunner(store)
    r.gate.set()
    r.start_reconcile()
    assert _wait(lambda: not r.reconcile_running())
    assert r.shutdown(1) is True
    assert r.start_reconcile() is True   # restart works
    assert _wait(lambda: not r.reconcile_running())
    assert r.calls == 2 and r._rec_starts == 2


def test_reconcile_errors_are_logged_not_silent(store, caplog):
    class Boom(GoalRunner):
        def reconcile(self):
            raise RuntimeError("db gone")
    r = Boom(store)
    r.start_reconcile()
    assert _wait(lambda: not r.reconcile_running())
    assert r._rec_errors and "db gone" in r._rec_errors[0]
    assert r.start_reconcile() is True   # next start retries


def test_shutdown_stops_between_runs(store):
    """reconcile() itself checks the stop flag between open runs."""
    from core.goals import manual_spec
    ids = [store.create(manual_spec(f"g{i}", [{"text": "x", "kind": "deterministic",
                                               "spec": {"kind": "file_exists", "path": "/nope"}}])).id
           for i in range(3)]
    r = GoalRunner(store)
    r._rec_stop.set()
    r._rec_thread = threading.current_thread()     # pretend we are the sweep thread
    assert r.reconcile() == []
    assert all(store.get(i).status != "failed" for i in ids)
    r._rec_thread = None
    r._rec_stop.clear()
    assert sorted(r.reconcile()) == sorted(ids)    # a manual call still works


def test_configure_replacing_runner_stops_the_old_sweep(store):
    old = gr.configure(store)
    old.__class__ = GatedRunner
    GatedRunner.__init__  # noqa: B018  (class swap only for reconcile override)
    old.gate, old.entered, old.calls, old.calls_lock = threading.Event(), threading.Event(), 0, threading.Lock()
    old.start_reconcile()
    assert old.entered.wait(2)
    old.gate.set()
    new = gr.configure(store)
    assert new is not old and not old.reconcile_running()
