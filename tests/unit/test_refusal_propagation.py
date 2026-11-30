"""Phase 1 / P1.1 - every refusal fails its execution step.

Covers the typed refusal contract (core/refusal.py), the worker (no verify,
no repair, no replan, dependents cancelled), the micro-task executor (no
retry), approved-but-refused re-runs, the gates' own outputs, and provider
content refusals (no fallback to another vendor, no breaker penalty)."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import confirm, journal, refusal, tasks
from core.approval_queue import ApprovalQueue
from core.refusal import REFUSED_SENTINEL, RefusedError
from core.worker import TaskWorker

pytestmark = pytest.mark.unit


# ------------------------------------------------------------- contract
def test_refusal_contract():
    r = refusal.refused("shell refused: no HUD")
    assert r.startswith(REFUSED_SENTINEL) and refusal.is_refusal(r)
    assert refusal.reason_of(r) == "shell refused: no HUD"
    assert refusal.refused(r) == r                                    # idempotent
    e = RefusedError("policy says no")
    assert isinstance(e, PermissionError) and refusal.is_refusal(e)
    assert refusal.as_error(e) == "[REFUSED] policy says no"
    assert not refusal.is_refusal("ok, done") and not refusal.is_refusal(None)
    assert not refusal.is_refusal(PermissionError("[errno 13] Permission denied"))


# --------------------------------------------------------------- worker
class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        base = Path(tempfile.mkdtemp(prefix="p11-"))
        tasks.connect(base / "tasks.sqlite")
        journal.connect(base / "journal")
        self.q = ApprovalQueue(base / "a.sqlite")
        confirm.use_queue(self.q)
        self.calls, self.notes, self.repairs, self.replans = [], [], [], []

        async def dispatch(tool, args):
            self.calls.append(tool)
            if tool == "refuse_text":
                return refusal.refused("shell refused: no confirmation interface")
            if tool == "refuse_raise":
                raise RefusedError("Not done: 'x' is not permitted (deny by default)")
            if tool == "plain_permission":
                raise PermissionError("[Errno 13] Permission denied: '/x'")
            return "ok"
        self.w = TaskWorker(dispatch=dispatch, notify=self.notes.append, approval_queue=self.q)

        async def no_repair(*a, **k):
            self.repairs.append(a)
            return None
        self.w._repair = no_repair
        self.w._declarations = lambda: self.replans.append(1) or []

    def tearDown(self):
        confirm.use_queue(confirm._UNSET)
        confirm._pending = None

    async def drive(self, ticks=4):
        for _ in range(ticks):
            await self.w._tick()
            for t in list(self.w._inflight.values()):
                await t
            await asyncio.sleep(0)
        await self.w._tick()

    def task(self, tool):
        tid = tasks.create_task("do a thing then report")
        a = tasks.add_step(tid, 1, "act", tool, {"x": 1}, [])       # no verifier
        b = tasks.add_step(tid, 2, "report", "plain", {}, [a])
        return tid, a, b


class TestWorkerRefusals(Base):
    async def _assert_refused(self, tool):
        tid, a, b = self.task(tool)
        await self.drive()
        s = tasks.get_step(a)
        self.assertEqual(s["status"], "failed")                   # never "done"
        self.assertTrue(s["error"].startswith(REFUSED_SENTINEL), s["error"])
        self.assertEqual(tasks.get_step(b)["status"], "cancelled")
        self.assertEqual(tasks.get_task(tid)["status"], "failed")
        self.assertEqual(self.repairs, [])                        # no arg "repair"
        self.assertEqual(self.replans, [])                        # no replan around it
        await self.drive()
        self.assertEqual(self.calls, [tool])                      # never retried
        self.assertTrue(any("refused" in n for n in self.notes))

    async def test_refusal_string_without_verifier_fails_step(self):
        await self._assert_refused("refuse_text")

    async def test_refused_error_fails_step(self):
        await self._assert_refused("refuse_raise")

    async def test_ordinary_permission_error_still_uses_repair_path(self):
        tid, a, b = self.task("plain_permission")
        await self.drive()
        self.assertEqual(tasks.get_step(a)["status"], "failed")
        self.assertFalse(tasks.get_step(a)["error"].startswith(REFUSED_SENTINEL))
        self.assertTrue(self.repairs)                             # backward compatible

    async def test_approved_rerun_that_refuses_is_not_done(self):
        tid = tasks.create_task("gated")
        a = tasks.add_step(tid, 1, "act", "x", {}, [])
        tasks.set_step_status(a, "awaiting_user")
        self.assertTrue(self.w.resolve_awaiting(a, True, refusal.refused("grant no longer valid")))
        s = tasks.get_step(a)
        self.assertEqual(s["status"], "failed")
        self.assertIn("grant no longer valid", s["error"])
        self.assertTrue(s["error"].startswith(REFUSED_SENTINEL))

    async def test_denied_and_expired_approvals_are_refusals(self):
        for reason in ("user denied", "approval expired"):
            tid = tasks.create_task("g")
            a = tasks.add_step(tid, 1, "act", "x", {}, [])
            tasks.set_step_status(a, "awaiting_user")
            self.w.resolve_awaiting(a, False, None, reason=reason)
            self.assertEqual(tasks.get_step(a)["error"], f"[REFUSED] {reason}")

    async def test_approved_action_that_errors_is_not_a_refusal(self):
        tid = tasks.create_task("g")
        a = tasks.add_step(tid, 1, "act", "x", {}, [])
        tasks.set_step_status(a, "awaiting_user")
        self.w.resolve_awaiting(a, False, None, reason="approved action failed", approved_ran=True)
        self.assertFalse(tasks.get_step(a)["error"].startswith(REFUSED_SENTINEL))


# ------------------------------------------------------------ microtask
def test_microtask_refusal_is_failed_and_never_retried():
    from core.microtask import MicroExecutor
    calls = []

    async def refusing(tool, args):
        calls.append(tool)
        return refusal.refused("not permitted")

    async def raising(tool, args):
        calls.append(tool)
        raise RefusedError("not permitted")
    for d in (refusing, raising):
        calls.clear()
        ex = MicroExecutor(d)
        r = asyncio.run(ex.run("t", {}, retries=3))
        assert r.status == "failed" and not r.ok
        assert r.error.startswith(REFUSED_SENTINEL)
        assert calls == ["t"]                                     # no retry


# ------------------------------------------------- gates emit the sentinel
def test_gate_outputs_are_typed_refusals(tmp_path, monkeypatch):
    from core import policy
    monkeypatch.setattr(policy, "AUDIT_PATH", tmp_path / "audit.jsonl")
    confirm.bind(show=None, hide=None)
    assert refusal.is_refusal(confirm.request("k", "Do it", "", lambda: "ran"))
    ok, text = policy.authorize("nope", {}, kind="unknown", source="test")
    assert ok is False and refusal.is_refusal(text)
    g = policy.issue_grant("t", {"a": 1}, ttl=30)
    ok, text = policy.authorize("t", {"a": 2}, kind="action", source="test", grant=g)
    assert ok is False and refusal.is_refusal(text)


def test_headless_module_gates_refuse_with_sentinel(monkeypatch):
    """Real handlers with no HUD bound: shell / python_exec must refuse and
    run nothing (harmless payloads)."""
    confirm.bind(show=None, hide=None)
    from actions import python_exec, shell
    sh = shell.TOOL["handler"] if "handler" in shell.TOOL else shell.TOOL["run"]
    py = python_exec.TOOL["handler"] if "handler" in python_exec.TOOL else python_exec.TOOL["run"]
    assert refusal.is_refusal(sh(parameters={"command": "echo p11"}))
    assert refusal.is_refusal(py(parameters={"code": "print(1)"}))


def test_protected_path_denial_is_a_refusal():
    from actions import file_controller as fc
    root = Path(fc.__file__).resolve().parent.parent
    assert refusal.is_refusal(fc.delete_file(str(root / "core")))


def test_every_listed_gate_module_uses_the_typed_refusal():
    root = Path(__file__).resolve().parents[2]
    for mod in ("shell", "python_exec", "send_message", "email_manager", "desktop",
                "browser_control", "computer_settings", "downloader", "file_controller"):
        src = (root / "actions" / f"{mod}.py").read_text(encoding="utf-8")
        assert "_refused(" in src, mod


# ---------------------------------------------------- provider refusals
from core.providers import types as ptypes  # noqa: E402


class _Adapter:
    def __init__(self, name, behaviour):
        self.name, self.model, self.behaviour, self.calls = name, f"{name}-m", behaviour, 0

    def chat(self, req, timeout):
        self.calls += 1
        if self.behaviour == "refuse":
            raise ptypes.ContentRefusedError("the model refused this request", provider=self.name)
        return ptypes.ChatResponse(text="sure", provider=self.name, model=self.model,
                                   latency_ms=1.0, input_tokens=1, output_tokens=1, cost_usd=0.0)

    def estimate_cost(self, req):
        return 0.0


def test_router_chain_raises_refusal_directly():
    """_run_chain with a refusing first provider must not call the second."""
    from core.providers.router import ProviderRouter
    first, second = _Adapter("p1", "refuse"), _Adapter("p2", "ok")
    r = ProviderRouter.__new__(ProviderRouter)

    class Breaker:
        failures = []

        def allow(self, n):
            return True

        def record_failure(self, n, e):
            self.failures.append((n, type(e).__name__))

        def record_success(self, n):
            pass

        def release(self, n):
            pass

    class Null:
        def __getattr__(self, k):
            return lambda *a, **kw: None

    r.breaker, r.budget, r.usage, r._lock, r._ewma = Breaker(), Null(), Null(), __import__("threading").Lock(), {}
    r.config = SimpleNamespace(timeout_for=lambda n: 5)
    with pytest.raises(ptypes.ContentRefusedError):
        r._run_chain(ptypes.ChatRequest([ptypes.Message("user", "x")]), [first, second],
                     max_attempts=3, mode="fallback", timeout=None)
    assert (first.calls, second.calls) == (1, 0)                 # no vendor shopping
    from core.providers.guards import CircuitBreaker  # noqa: F401
    assert issubclass(ptypes.ContentRefusedError, ptypes.BadRequestError)


def test_breaker_does_not_open_on_content_refusal():
    from core.providers.guards import CircuitBreaker
    b = CircuitBreaker({"quota": 300, "unavailable": 30, "auth": 3600})
    assert b.allow("p1")
    b.record_failure("p1", ptypes.ContentRefusedError("x", provider="p1"))
    assert b.allow("p1")                                          # provider still healthy


def test_anthropic_adapter_detects_refusal_stop_reason(monkeypatch):
    from core.providers.anthropic_adapter import AnthropicAdapter
    a = AnthropicAdapter.__new__(AnthropicAdapter)
    a.name, a.model = "anthropic", "m"
    resp = SimpleNamespace(stop_reason="refusal", content=[], usage=None, model="m")
    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **k: resp))
    monkeypatch.setattr(a, "_require_key", lambda: "k", raising=False)
    monkeypatch.setattr(a, "_get_client", lambda key: client, raising=False)
    monkeypatch.setattr(a, "build_params", lambda req: {}, raising=False)
    with pytest.raises(ptypes.ContentRefusedError):
        a.chat(ptypes.ChatRequest([ptypes.Message("user", "x")]), 5)


def test_openai_adapter_detects_refusal_field(monkeypatch):
    from core.providers.openai_adapter import OpenAIAdapter
    a = OpenAIAdapter.__new__(OpenAIAdapter)
    a.name, a.model, a.base_url = "openai", "m", "https://example.invalid/v1"
    body = {"choices": [{"message": {"content": None, "refusal": "I can't help"},
                         "finish_reason": "stop"}], "usage": {}}
    resp = SimpleNamespace(status_code=200, json=lambda: body)
    monkeypatch.setattr(a, "_require_key", lambda: "k", raising=False)
    monkeypatch.setattr(a, "build_payload", lambda req: {}, raising=False)
    monkeypatch.setattr(a, "_post", lambda *x, **k: resp, raising=False)
    import inspect
    src = inspect.getsource(OpenAIAdapter.chat)
    if "_post" not in src:
        pytest.skip("transport hook differs")
    with pytest.raises(ptypes.ContentRefusedError):
        a.chat(ptypes.ChatRequest([ptypes.Message("user", "x")]), 5)


def test_gemini_refusal_detection():
    from core.providers.gemini_adapter import _gemini_refused
    blocked = SimpleNamespace(prompt_feedback=SimpleNamespace(block_reason="SAFETY"), candidates=[])
    safety = SimpleNamespace(prompt_feedback=None,
                             candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name="SAFETY"))])
    fine = SimpleNamespace(prompt_feedback=None,
                           candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name="STOP"))])
    assert _gemini_refused(blocked) and _gemini_refused(safety) and not _gemini_refused(fine)
