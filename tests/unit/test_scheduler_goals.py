"""Phase 1 / P1.2 - scheduler online: fires delegate goals exactly once per
slot, survive restarts, respect the killswitch and the safety floors."""
from __future__ import annotations

import datetime as _dt
import time

import pytest

from core import killswitch
from core import scheduler as sched_mod
from core.scheduler import MAX_SCHEDULES, MIN_INTERVAL_S, Scheduler

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setattr(killswitch, "_FLAG_PATH", tmp_path / "ks.flag", raising=False)
    killswitch.reset()
    sched_mod.reset_scheduler()
    yield
    killswitch.reset()
    sched_mod.reset_scheduler()


def mk(tmp_path, fired, **kw):
    def fire(row, key):
        fired.append((row["id"], key))
        return f"goal:{len(fired)}:executing"
    return Scheduler(tmp_path / "s.sqlite", fire_fn=fire, **kw)


def test_due_schedule_fires_once_and_records_dispatch(tmp_path):
    fired = []
    s = mk(tmp_path, fired)
    sid = s.add_once("t", time.time() - 5, "write the report")
    assert s.tick() == 1 and len(fired) == 1
    assert s.tick() == 0                                   # one-shot disabled
    (h,) = s.history(sid)
    assert h["status"] == "dispatched" and h["ref"] == "goal:1:executing"


def test_restart_after_crash_never_refires_the_same_slot(tmp_path):
    fired = []
    s = mk(tmp_path, fired)
    sid = s.add_interval("t", 600, "g", start_at=time.time() - 5)
    row = s.get(sid)
    key = f"schedule:{sid}:" + _dt.datetime.fromtimestamp(row["next_run_at"]).isoformat(timespec="minutes")
    assert s._claim(sid, key, time.time())                # claimed, then "crash" before advance
    s2 = mk(tmp_path, fired)                              # new process, same DB
    assert s2.tick() == 0 and fired == []
    assert s2.get(sid)["next_run_at"] > time.time()       # advanced past the claimed slot


def test_killswitch_pauses_firing_and_keeps_the_slot(tmp_path):
    fired = []
    s = mk(tmp_path, fired)
    s.add_once("t", time.time() - 5, "g")
    killswitch.trigger("test")
    assert s.tick() == 0 and fired == []
    killswitch.reset()
    assert s.tick() == 1 and len(fired) == 1


def test_fire_failure_is_recorded_not_reported_as_dispatched(tmp_path):
    def boom(row, key):
        raise RuntimeError("goal runner is not configured")
    s = Scheduler(tmp_path / "s.sqlite", fire_fn=boom)
    sid = s.add_once("t", time.time() - 5, "g")
    s.tick()
    (h,) = s.history(sid)
    assert h["status"] == "failed" and "not configured" in h["detail"]


def test_safety_floors_when_enforced(tmp_path):
    s = Scheduler(tmp_path / "s.sqlite", fire_fn=lambda r, k: None, enforce_limits=True)
    with pytest.raises(ValueError):
        s.add_interval("t", MIN_INTERVAL_S - 1, "g")
    with pytest.raises(ValueError):
        s.add_cron("t", "* * * * *", "g")                 # every minute
    s.add_cron("ok", "*/5 * * * *", "g")
    for i in range(MAX_SCHEDULES - 1):
        s.add_interval(f"n{i}", 3600, "g")
    with pytest.raises(ValueError):
        s.add_interval("one too many", 3600, "g")


def test_legacy_mode_without_limits_is_unchanged(tmp_path):
    s = Scheduler(tmp_path / "s.sqlite")                  # no fire_fn, no limits
    s.add_interval("t", 10, "g")                          # still allowed


def test_one_scheduler_and_one_thread_per_process(tmp_path):
    a = sched_mod.ensure_scheduler(tmp_path / "s.sqlite", fire_fn=lambda r, k: None, tick_secs=0.05)
    b = sched_mod.ensure_scheduler(tmp_path / "other.sqlite")
    assert a is b is sched_mod.get_scheduler()
    assert a.start_background() is True and a.start_background() is False
    assert a.stop_background(2) is True


def test_background_thread_fires_without_the_caller(tmp_path):
    fired = []
    s = mk(tmp_path, fired, tick_secs=0.05)
    s.add_once("t", time.time() - 1, "g")
    s.start_background()
    end = time.time() + 3
    while time.time() < end and not fired:
        time.sleep(0.02)
    s.stop_background(2)
    assert len(fired) == 1


def test_risk_rule_reads_the_live_scheduler(tmp_path):
    from core import risk
    s = sched_mod.ensure_scheduler(tmp_path / "s.sqlite")
    now = time.time()
    s.add_once("a", now + 600, "g1")
    s.add_once("b", now + 630, "g2")
    assert sched_mod.list_schedules() and len(sched_mod.list_schedules()) == 2
    out = risk._rule_schedule_conflicts(now)
    assert out and "within" in out[0].title


# --------------------------------------------------------------- tool
def test_schedule_tool_add_list_history_remove(tmp_path):
    from actions import schedule as tool
    fired = []
    s = sched_mod.ensure_scheduler(tmp_path / "s.sqlite", enforce_limits=True,
                                   fire_fn=lambda r, k: fired.append(k) or "goal:9:executing")
    run = tool.TOOL["handler"]
    out = run({"action": "add", "goal": "Summarise unread email into notes.txt",
               "every_minutes": 60, "criteria": ["notes.txt exists"]})
    assert out.startswith("Scheduled #") and "HUD" in out
    assert "every 60 min" in run({"action": "list"})
    assert run({"action": "add", "goal": "x", "every_minutes": 1}).startswith("Not scheduled")
    sid = s.list()[0]["id"]
    assert '"criteria"' in s.get(sid)["meta_json"]
    s.tick(now=time.time() + 3601)
    assert "dispatched goal:9:executing" in run({"action": "history"})
    assert run({"action": "disable", "id": sid}).endswith("disabled.")
    assert run({"action": "remove", "id": sid}) == f"Schedule #{sid} removed."


def test_schedule_tool_refuses_without_a_running_scheduler():
    from actions import schedule as tool
    from core import refusal
    assert refusal.is_refusal(tool.TOOL["handler"]({"action": "add", "goal": "x", "every_minutes": 60}))


def test_schedule_classification():
    from core import approval, policy
    assert approval.classify("schedule", {"action": "list"}).level == 1
    assert policy.evaluate("schedule", {"action": "add"}, kind="action").action == policy.ALLOW


# ---------------------------------------------------------------- P3.9
def test_maintenance_runs_on_cadence_and_never_during_stop(tmp_path):
    calls = []
    s = Scheduler(tmp_path / "s.sqlite")
    s.add_maintenance(lambda: calls.append(1), 3600)
    assert s.run_maintenance(now=10_000) == 1
    assert s.run_maintenance(now=10_100) == 0                 # not yet due
    assert s.run_maintenance(now=13_700) == 1
    killswitch.trigger("t")
    assert s.run_maintenance(now=20_000) == 0
    killswitch.reset()
    s.add_maintenance(lambda: 1 / 0, 60)                      # errors are contained
    assert s.run_maintenance(now=30_000) >= 1


def test_reflection_is_registered_once_on_the_process_scheduler():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "main.py").read_text(encoding="utf-8")
    assert "agent_reflection.run_if_due" in src and "_jarvis_maint" in src
