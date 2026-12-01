"""Phase 0 / C3 - central approval gate.

Runs the REAL main.py dispatcher methods (_execute_tool_inner for the live
path, _agent_dispatch for the worker path; ast-extracted, see
_main_dispatch_harness) with the REAL core.policy, core.confirm and a real
sqlite ApprovalQueue. Only the HUD (a recorder) and the tool handlers (stub
registries that record execution) are fakes."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path

import pytest

from core import approval_queue as aq
from core import confirm, policy
from core.approval_queue import ApprovalQueue
from tests.unit._main_dispatch_harness import build

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]


# ------------------------------------------------------------------ fixtures
@pytest.fixture
def q(tmp_path):
    qq = ApprovalQueue(tmp_path / "a.sqlite")
    yield qq
    qq.close()


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "AUDIT_PATH", tmp_path / "audit.jsonl")
    monkeypatch.setattr(policy, "_POLICY_PATH", tmp_path / "approval_policy.json")
    yield
    confirm._pending = None


class Hud:
    def __init__(self):
        self.shown, self.outcomes = [], []
        self.done = threading.Event()

    def show(self, title, detail):
        self.shown.append((title, detail))

    def on_outcome(self, o):
        self.outcomes.append(o)
        self.done.set()


@pytest.fixture
def hud(q):
    h = Hud()
    confirm.use_queue(q)
    confirm.bind(show=h.show, hide=lambda: None)
    confirm.add_outcome_listener(h.on_outcome)
    yield h
    confirm.remove_outcome_listener(h.on_outcome)
    confirm.bind(show=None, hide=None)
    confirm.use_queue(confirm._UNSET)
    confirm._pending = None


@pytest.fixture
def loop():
    lp = asyncio.new_event_loop()
    t = threading.Thread(target=lp.run_forever, daemon=True)
    t.start()
    yield lp
    lp.call_soon_threadsafe(lp.stop)
    t.join(2)


def harness(loop, **kw):
    h = build(**kw)
    h._loop = loop
    return h


def live(h, loop, name, args):
    fc = type("FC", (), {"name": name, "args": args, "id": "x"})()
    return asyncio.run_coroutine_threadsafe(h._execute_tool_inner(fc), loop).result(5).response["result"]


def worker(h, loop, name, args, step_id=None):
    async def go():
        if step_id is None:
            return await h._agent_dispatch(name, args)
        with confirm.step_scope(step_id):
            return await h._agent_dispatch(name, args)
    return asyncio.run_coroutine_threadsafe(go(), loop).result(5)


def wait_outcome(h, n=1, timeout=3):
    end = time.monotonic() + timeout
    while time.monotonic() < end and len(h.outcomes) < n:
        time.sleep(0.01)
    return h.outcomes


MCP_TOOL = "mcp__fs__write_file"


def mk(loop):
    ran = []
    h = harness(loop,
                mcp={MCP_TOOL: lambda a: ran.append(a) or "written"},
                plugins={"quiz": lambda a: ran.append(a) or "quizzed"},
                actions={"file_controller": lambda a: ran.append(a) or "deleted",
                         "web_search": lambda a: ran.append(a) or "results",
                         "shell": lambda a: ran.append(a) or "module-gated"})
    return h, ran


# --------------------------------------------------------------- decisions
def test_policy_table():
    E = policy.evaluate
    assert E("web_search", {}, kind="action", attended=True).action == policy.ALLOW
    assert E("file_controller", {"action": "delete"}, kind="action", attended=True).action == policy.ASK
    assert E("file_controller", {"action": "write"}, kind="action", attended=True).action == policy.ALLOW
    assert E("shell", {"command": "ls"}, kind="action", attended=True).action == policy.DELEGATE
    assert E("game_updater", {}, kind="action", attended=True).action == policy.ASK   # default = update
    assert E("game_updater", {"action": "list"}, kind="action", attended=True).action == policy.ALLOW
    assert E(MCP_TOOL, {}, kind="mcp", attended=True).action == policy.ASK
    assert E("quiz", {}, kind="plugin", attended=True).action == policy.ASK
    assert E("rm_everything", {}, kind="unknown", attended=True).action == policy.DENY


def test_owner_policy_allow_and_deny(tmp_path):
    policy._POLICY_PATH.write_text(json.dumps({"allow_external": ["quiz"], "deny": ["web_search"]}))
    assert policy.evaluate("quiz", {}, kind="plugin").action == policy.ALLOW
    assert policy.evaluate("web_search", {}, kind="action").action == policy.DENY


# ------------------------------------------------------- live path (voice)
def test_unclassified_mcp_call_is_parked_not_run(loop, hud):
    h, ran = mk(loop)
    out = live(h, loop, MCP_TOOL, {"path": "/tmp/x", "text": "hi"})
    assert out.startswith(confirm.PENDING_SENTINEL)
    assert ran == [] and len(hud.shown) == 1
    assert "/tmp/x" in hud.shown[0][1]                      # HUD shows the exact args


def test_approved_action_runs_once_with_exact_args(loop, hud, q):
    h, ran = mk(loop)
    live(h, loop, MCP_TOOL, {"path": "/tmp/x"})
    aid = confirm.pending_approval_id()
    confirm.resolve(True, token=confirm.pending_token())
    (o,) = wait_outcome(hud)
    assert o["status"] == "done" and "written" in o["result"]     # MCP output is enveloped (P1.7)
    assert ran == [{"path": "/tmp/x"}]
    assert q.get(aid)["status"] == "consumed"
    confirm.resolve(True, token=confirm.pending_token())                                     # duplicate click
    time.sleep(0.1)
    assert ran == [{"path": "/tmp/x"}]


def test_rejected_action_never_runs(loop, hud):
    h, ran = mk(loop)
    live(h, loop, MCP_TOOL, {"path": "/tmp/x"})
    confirm.resolve(False)
    assert wait_outcome(hud)[0]["status"] == "denied"
    time.sleep(0.1)
    assert ran == []


def test_expired_approval_cannot_be_used(loop, hud, monkeypatch):
    h, ran = mk(loop)
    live(h, loop, MCP_TOOL, {"path": "/tmp/x"})
    confirm._pending.at -= confirm.TIMEOUT_SECONDS + 1
    confirm.resolve(True, token=confirm.pending_token())
    assert wait_outcome(hud)[0]["status"] == "expired"
    time.sleep(0.1)
    assert ran == []


def test_revoked_approval_cannot_be_used(loop, hud):
    h, ran = mk(loop)
    live(h, loop, MCP_TOOL, {"path": "/tmp/x"})
    aid = confirm.pending_approval_id()
    assert confirm.revoke_approvals([aid], reason="owner revoked") == [aid]
    confirm.resolve(True, token=confirm.pending_token())                                     # late click
    time.sleep(0.1)
    assert ran == []


def test_lvl3_native_action_without_module_gate_is_gated_centrally(loop, hud):
    h, ran = mk(loop)
    out = live(h, loop, "file_controller", {"action": "delete", "path": "~/Documents/a.txt"})
    assert out.startswith(confirm.PENDING_SENTINEL) and ran == []
    confirm.resolve(True, token=confirm.pending_token())
    assert wait_outcome(hud)[0]["status"] == "done"
    assert ran == [{"action": "delete", "path": "~/Documents/a.txt"}]


def test_self_gated_tool_is_delegated_to_its_module_gate(loop, hud):
    h, ran = mk(loop)
    assert live(h, loop, "shell", {"command": "ls"}) == "module-gated"   # handler ran
    assert hud.shown == []                                    # no second central banner


def test_read_only_tool_runs_without_prompt(loop, hud):
    h, ran = mk(loop)
    out = live(h, loop, "web_search", {"query": "x"})
    assert "results" in out and out.startswith("[UNTRUSTED CONTENT from web_search")   # P1.7 envelope
    assert hud.shown == []


def test_unknown_tool_is_denied_by_default(loop, hud):
    h, ran = mk(loop)
    out = live(h, loop, "format_disk", {"disk": "/"})
    assert out.startswith("[REFUSED] Not done") and "deny by default" in out
    assert hud.shown == [] and ran == []


def test_headless_ask_fails_closed(loop):
    confirm.bind(show=None, hide=None)
    h, ran = mk(loop)
    before = set(policy._grants)
    out = live(h, loop, MCP_TOOL, {"path": "/tmp/x"})
    assert "not available" in out and ran == []
    assert set(policy._grants) <= before                      # no live grant left behind


def test_plugin_path_is_gated(loop, hud):
    h, ran = mk(loop)
    assert live(h, loop, "quiz", {"topic": "x"}).startswith(confirm.PENDING_SENTINEL)
    assert ran == []


# ---------------------------------------------------------- worker path
def test_worker_mcp_and_plugin_calls_park_awaiting_user(loop, hud):
    h, ran = mk(loop)
    assert worker(h, loop, MCP_TOOL, {"path": "/a"}, step_id=7).startswith(confirm.PENDING_SENTINEL)
    assert ran == []
    confirm.resolve(True, token=confirm.pending_token())
    assert wait_outcome(hud)[0]["status"] == "done" and ran == [{"path": "/a"}]


def test_worker_unknown_tool_denied_fails_the_step(loop, hud):
    """A refusal must FAIL the step (raise), never come back as a result the
    worker would mark done."""
    h, ran = mk(loop)
    with pytest.raises(PermissionError, match="Not done"):
        worker(h, loop, "evil", {})


def test_worker_lvl3_delete_is_gated(loop, hud):
    h, ran = mk(loop)
    out = worker(h, loop, "file_controller", {"action": "delete", "path": "/x"}, step_id=3)
    assert out.startswith(confirm.PENDING_SENTINEL) and ran == []


# --------------------------------------------------------- grant integrity
def test_modified_parameters_require_fresh_authorization(loop, hud):
    h, ran = mk(loop)
    g = policy.issue_grant(MCP_TOOL, {"path": "/tmp/ok"}, ttl=30)
    fc = type("FC", (), {"name": MCP_TOOL, "args": {"path": "/etc/passwd"}, "id": "x"})()
    out = asyncio.run_coroutine_threadsafe(h._execute_tool_inner(fc, _grant=g), loop).result(5)
    assert "arguments changed after approval" in out.response["result"] and ran == []


def test_grant_for_one_tool_cannot_authorize_another():
    g = policy.issue_grant("quiz", {"a": 1}, ttl=30)
    assert policy.consume_grant(g, MCP_TOOL, {"a": 1}) == (False, "grant is for a different tool")


def test_grant_single_use_and_expiry():
    g = policy.issue_grant("t", {"a": 1}, ttl=30)
    assert policy.consume_grant(g, "t", {"a": 1}) == (True, "ok")
    assert policy.consume_grant(g, "t", {"a": 1})[0] is False
    g2 = policy.issue_grant("t", {}, ttl=0.01)
    time.sleep(0.03)
    assert policy.consume_grant(g2, "t", {}) == (False, "grant expired")
    assert policy.consume_grant("forged", "t", {})[0] is False
    forged = policy.Grant(tool="t", args_hash=aq.hash_args({"tool": "t", "args": {}}),
                          expires_at=time.monotonic() + 60)
    assert policy.consume_grant(forged, "t", {})[0] is False   # not issued by the gate


def test_args_mutated_after_request_do_not_reach_the_tool(loop, hud):
    h, ran = mk(loop)
    a = {"path": "/tmp/x", "opts": {"force": False}}
    live(h, loop, MCP_TOOL, a)
    a["opts"]["force"] = True                                  # caller mutates its dict
    confirm.resolve(True, token=confirm.pending_token())
    wait_outcome(hud)
    assert ran == [{"path": "/tmp/x", "opts": {"force": False}}]


def test_concurrent_approval_attempts_execute_once(loop, hud):
    h, ran = mk(loop)
    live(h, loop, MCP_TOOL, {"path": "/c"})
    b = threading.Barrier(10)

    def click():
        b.wait()
        confirm.resolve(True, token=confirm.pending_token())
    ts = [threading.Thread(target=click) for _ in range(10)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(3)
    wait_outcome(hud)
    time.sleep(0.2)
    assert ran == [{"path": "/c"}]


def test_queue_failure_fails_closed(loop, hud, q, monkeypatch):
    h, ran = mk(loop)
    live(h, loop, MCP_TOOL, {"path": "/q"})
    monkeypatch.setattr(q, "decide", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db")))
    confirm.resolve(True, token=confirm.pending_token())
    time.sleep(0.2)
    assert ran == []


# ------------------------------------------------------------------- audit
def test_audit_log_records_decisions_without_argument_values(loop, hud):
    h, ran = mk(loop)
    live(h, loop, "web_search", {"query": "my secret diagnosis"})
    live(h, loop, MCP_TOOL, {"text": "password=hunter2"})
    confirm.resolve(True, token=confirm.pending_token())
    wait_outcome(hud)
    lines = [json.loads(l) for l in policy.AUDIT_PATH.read_text().splitlines()]
    events = [(l["event"], l.get("decision")) for l in lines]
    assert ("decision", "allow") in events and ("decision", "ask") in events
    assert ("approved_run", "ask") in events and ("grant_use", "ask") in events
    raw = policy.AUDIT_PATH.read_text()
    assert "hunter2" not in raw and "diagnosis" not in raw


# ------------------------------------------- delegated gates really exist
_MODULE_OF = {
    "shell": "shell", "python_exec": "python_exec", "send_message": "send_message",
    "dev_agent": "dev_agent", "email_manager.send": "email_manager",
    "code_helper.run": "code_helper", "code_helper.build": "code_helper",
    "code_helper.screen_debug": "code_helper", "payment.confirm": "payment",
    "finance.delete_expense": "finance", "finance.pay_bill": "finance",
    "crm.delete_contact": "crm", "computer_settings.restart": "computer_settings",
    "computer_settings.shutdown": "computer_settings",
    "browser_control.start_debug": "browser_control", "jobs.apply": "jobs",
    "education.enroll": "education", "credential.login": "credential",
    "role.create": "role", "role.delete": "role", "mode.set": "mode",
    "gmail.send": "gmail", "google_calendar.create": "google_calendar",
    "google_calendar.update": "google_calendar",
    "facebook.publish": "facebook", "facebook.resolve": "facebook",
}


@pytest.mark.parametrize("key", sorted(policy.SELF_GATED))
def test_every_delegated_key_has_a_module_gate(key):
    mod = _MODULE_OF[key]
    src = (ROOT / "actions" / f"{mod}.py").read_text(encoding="utf-8")
    assert any(m in src for m in ("confirm.request(", "_confirm.request(",
                                  "approval.require(", "_approval.require(",
                                  "_approval.gate(", "approval.gate(")), key


def test_start_debug_refuses_headless():
    import actions.browser_control as bc
    src = Path(bc.__file__).read_text(encoding="utf-8")
    i = src.index('if action == "start_debug"') if 'if action == "start_debug"' in src else 0
    assert "Not done: relaunching" in src[i:i + 4000]
    assert "result = _start_debug_browser(target, port)\n        _log" not in src


def test_both_dispatchers_call_the_central_gate_first():
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    for fn in ("async def _execute_tool_inner", "async def _agent_dispatch"):
        i = src.index(fn)
        body = src[i:i + 3000]
        g = body.index("central_policy.authorize(")
        for handler in ("self._action_registry.run", "self._mcp.call", "self._plugin_registry.run"):
            if handler in body:
                assert g < body.index(handler), (fn, handler)


def test_downloader_refuses_code_and_credential_destinations(tmp_path):
    from actions import downloader
    for bad in (ROOT / "actions", ROOT / "plugins", ROOT / "config", Path.home() / ".ssh"):
        with pytest.raises(ValueError, match="protected"):
            downloader.download("https://example.com/x.py", dst_dir=bad,
                                opener=type("O", (), {"open": lambda *a, **k: 1/0})())
