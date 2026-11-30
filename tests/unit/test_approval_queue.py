"""core/approval_queue.py and its integration with core/confirm.py."""
from __future__ import annotations

import threading

import pytest

from core import approval_queue as aq
from core import confirm
from core.approval_queue import ApprovalQueue, hash_args


@pytest.fixture
def q(tmp_path):
    return ApprovalQueue(tmp_path / "a.sqlite")


def test_hash_is_canonical():
    assert hash_args({"a": 1, "b": 2}) == hash_args({"b": 2, "a": 1})
    assert hash_args({"a": 1}) != hash_args({"a": 2})


def test_request_get_pending(q):
    i = q.request("lvl3", "finance", {"id": 1}, "Delete expense", now=100)
    row = q.get(i)
    assert row["status"] == "pending" and row["tool"] == "finance"
    assert row["args_hash"] == hash_args({"id": 1})
    assert row["expires_at"] == pytest.approx(190)
    assert [r["id"] for r in q.pending(now=101)] == [i]
    assert q.pending(now=500) == []


def test_decide_records_approver_and_is_single_shot(q):
    i = q.request("c", "t", {}, now=0)
    assert q.decide(i, True, "hud", now=1) is True
    row = q.get(i)
    assert (row["status"], row["approver"], row["decided_at"]) == ("approved", "hud", 1)
    assert q.decide(i, False, "hud", now=2) is False  # already decided
    assert q.get(i)["status"] == "approved"


def test_decide_rejects_non_ui_approver(q):
    i = q.request("c", "t", {}, now=0)
    for who in ("model", "agent", "", "tool"):
        with pytest.raises(ValueError):
            q.decide(i, True, who)
    assert q.get(i)["status"] == "pending"


def test_late_decision_cannot_approve(q):
    i = q.request("c", "t", {}, ttl=10, now=0)
    assert q.decide(i, True, "user", now=11) is False
    assert q.get(i)["status"] == "expired"


def test_deny(q):
    i = q.request("c", "t", {}, now=0)
    assert q.decide(i, False, "dashboard", now=1)
    assert q.get(i)["status"] == "denied"


def test_consume_single_use_and_args_bound(q):
    args = {"to": "a", "amount": 5}
    i = q.request("c", "t", args, now=0)
    assert q.consume(i, hash_args(args), now=1) is False  # not approved yet
    q.decide(i, True, "hud", now=1)
    assert q.consume(i, hash_args({"to": "a", "amount": 6}), now=2) is False
    assert q.consume(i, hash_args(args), now=2) is True
    assert q.get(i)["status"] == "consumed"
    assert q.consume(i, hash_args(args), now=3) is False


def test_consume_after_expiry_fails(q):
    i = q.request("c", "t", {}, ttl=5, now=0)
    q.decide(i, True, "hud", now=1)
    assert q.consume(i, hash_args({}), now=6) is False


def test_expire_due(q):
    a = q.request("c", "t", {}, ttl=5, now=0)
    b = q.request("c", "t", {}, ttl=100, now=0)
    done = q.request("c", "t", {}, ttl=5, now=0)
    q.decide(done, False, "hud", now=1)
    assert q.expire_due(now=10) == [a]
    assert q.get(a)["status"] == "expired"
    assert q.get(b)["status"] == "pending"
    assert q.get(done)["status"] == "denied"


def test_supersede_and_link_step(q):
    a = q.request("c", "t", {}, now=0)
    assert q.supersede(a) is True
    assert q.supersede(a) is False
    assert q.decide(a, True, "hud") is False
    q.link_step(a, 42)
    assert q.for_step(42)["id"] == a
    assert q.for_step(43) is None


def test_persists_across_instances(tmp_path):
    p = tmp_path / "p.sqlite"
    i = ApprovalQueue(p).request("c", "t", {"x": 1}, "s")
    assert ApprovalQueue(p).get(i)["summary"] == "s"


def test_thread_safe_concurrent_requests(q):
    ids: list[int] = []
    lock = threading.Lock()

    def go():
        for _ in range(25):
            i = q.request("c", "t", {})
            with lock:
                ids.append(i)

    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(set(ids)) == 200


def test_default_queue_honours_env(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_APPROVALS_DB", str(tmp_path / "env.sqlite"))
    aq.reset_default()
    d = aq.get_default()
    assert d is not None and (tmp_path / "env.sqlite").exists()
    aq.reset_default()


def test_queue_is_not_exposed_as_a_tool():
    # decide() must stay out of every tool declaration the model can see.
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    for sub in ("actions", "plugins"):
        d = root / sub
        if not d.exists():
            continue
        for f in d.rglob("*.py"):
            assert "approval_queue" not in f.read_text(encoding="utf-8"), f


# ── confirm.py integration ───────────────────────────────────────────────────

@pytest.fixture
def hud(q):
    confirm.use_queue(q)
    confirm.bind(show=lambda *_: None, hide=lambda: None)
    outcomes: list[dict] = []
    confirm.add_outcome_listener(outcomes.append)
    yield outcomes
    confirm.remove_outcome_listener(outcomes.append)
    confirm.bind(show=None, hide=None)
    confirm._pending = None


def test_request_is_recorded(q, hud):
    out = confirm.request("k", "Delete it", "details", lambda: "ok",
                          tool="finance", args={"id": 1})
    assert out.startswith("[CONFIRMATION_PENDING]")
    (row,) = q.pending()
    assert row["tool"] == "finance" and row["args_hash"] == hash_args({"id": 1})
    assert confirm.pending_approval_id() == row["id"]


def test_new_request_supersedes_old_visibly(q, hud):
    confirm.request("a", "First", "", lambda: "1")
    first = confirm.pending_approval_id()
    confirm.request("b", "Second", "", lambda: "2")
    assert q.get(first)["status"] == "superseded"
    assert [o["status"] for o in hud] == ["superseded"]
    assert len(q.pending()) == 1


def test_confirm_records_hud_approver_and_consumes(q, hud):
    ran = threading.Event()
    confirm.request("k", "Do", "", lambda: ran.set() or "done!")
    aid = confirm.pending_approval_id()
    confirm.resolve(True, token=confirm.pending_token())
    assert ran.wait(1)
    for _ in range(100):
        if hud:
            break
        threading.Event().wait(0.01)
    row = q.get(aid)
    assert row["approver"] == "hud" and row["status"] == "consumed"
    assert hud[0]["status"] == "done" and hud[0]["result"] == "done!"


def test_deny_recorded_and_not_run(q, hud):
    ran = []
    confirm.request("k", "Do", "", lambda: ran.append(1) or "x")
    aid = confirm.pending_approval_id()
    confirm.resolve(False)
    row = q.get(aid)
    assert (row["status"], row["approver"]) == ("denied", "hud")
    assert ran == [] and hud[0]["status"] == "denied"
    assert hud[0]["reason"] == "user denied"


def test_timeout_recorded_and_not_run(q, hud, monkeypatch):
    ran = []
    confirm.request("k", "Do", "", lambda: ran.append(1) or "x")
    aid = confirm.pending_approval_id()
    monkeypatch.setattr(confirm, "TIMEOUT_SECONDS", -1.0)
    confirm.resolve(True, token=confirm.pending_token())
    assert ran == [] and q.get(aid)["status"] == "expired"
    assert hud[0]["status"] == "expired"


def test_row_expired_by_sweep_blocks_late_confirm(q, hud):
    ran = []
    confirm.request("k", "Do", "", lambda: ran.append(1) or "x")
    aid = confirm.pending_approval_id()
    q.expire(aid)
    confirm.resolve(True, token=confirm.pending_token())
    assert ran == [] and hud[0]["status"] == "expired"


def test_queue_unavailable_behaves_as_before():
    confirm.use_queue(None)
    confirm.bind(show=lambda *_: None, hide=lambda: None)
    ran = threading.Event()
    try:
        out = confirm.request("k", "Do", "", lambda: ran.set() or "x")
        assert out.startswith("[CONFIRMATION_PENDING]")
        confirm.resolve(True, token=confirm.pending_token())
        assert ran.wait(1)
    finally:
        confirm.bind(show=None, hide=None)


def test_broken_queue_is_failure_safe():
    class Broken:
        def __getattr__(self, n):
            raise RuntimeError("db down")

    confirm.use_queue(Broken())
    confirm.bind(show=lambda *_: None, hide=lambda: None)
    ran = threading.Event()
    try:
        confirm.request("k", "Do", "", lambda: ran.set() or "x")
        confirm.resolve(True, token=confirm.pending_token())
        assert ran.wait(1)
    finally:
        confirm.bind(show=None, hide=None)


def test_unbound_still_fails_closed(q):
    confirm.use_queue(q)
    confirm._show_cb = None
    ran = []
    out = confirm.request("k", "Do", "", lambda: ran.append(1))
    assert "not available" in out and ran == [] and q.pending() == []
