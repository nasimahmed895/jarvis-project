#!/usr/bin/env python3
"""JARVIS headless self-test (Phase 3 / P3-04).

    python3 scripts/selftest.py            # JSON report, exit 0 = all ok
    python3 scripts/selftest.py --brief    # one line per check

Guarantees: no HUD, no microphone, no network, no LLM call, no desktop input,
no real external action, no secret printed. Every store is created in a
temporary directory that is deleted afterwards. A check that cannot run in
this environment is reported "skipped" with the reason, never "ok".
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CHECKS = []


def check(name):
    def deco(fn):
        CHECKS.append((name, fn))
        return fn
    return deco


class Skip(Exception):
    pass


# --------------------------------------------------------------- checks
@check("python_version")
def _py(ctx):
    v = sys.version_info
    if v < (3, 11):
        raise AssertionError(f"Python {v.major}.{v.minor} is older than 3.11")
    return f"{v.major}.{v.minor}.{v.micro}"


@check("core_imports")
def _imports(ctx):
    import importlib
    mods = ["core.policy", "core.confirm", "core.approval_queue", "core.worker",
            "core.goal_runner", "core.scheduler", "core.taint", "core.refusal",
            "core.tool_result", "core.notify", "core.killswitch", "core.input_guard",
            "core.secrets", "core.providers.router"]
    for m in mods:
        importlib.import_module(m)
    return f"{len(mods)} modules"


@check("optional_runtime_deps")
def _deps(ctx):
    import importlib.util
    missing = [m for m in ("google.genai", "fastapi", "uvicorn", "PyQt6", "sounddevice",
                           "pyautogui", "keyring", "cryptography", "psutil")
               if importlib.util.find_spec(m) is None]
    if missing:
        raise AssertionError("missing: " + ", ".join(missing))
    return "all present"


@check("api_key_configured")
def _key(ctx):
    from core import secrets
    cfg = {}
    try:
        cfg = json.loads(secrets.CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    if not secrets.has_gemini_key(cfg):
        raise Skip("no Gemini key configured (setup screen not completed)")
    where = ("env" if os.environ.get("GEMINI_API_KEY") else
             "keychain" if secrets.keychain_get("gemini_api_key") else "file")
    return f"present ({where})"                         # never the value


@check("tool_registry")
def _tools(ctx):
    from core import action_loader
    msgs = []
    reg = action_loader.discover_actions(ROOT / "actions", logger=msgs.append)
    rejected = [m for m in msgs if "rejected" in m]
    if rejected:
        raise AssertionError(f"{len(rejected)} action(s) rejected: {rejected[:3]}")
    ctx["tools"] = len(reg.names())
    return f"{len(reg.names())} actions loaded, 0 rejected"


@check("central_policy")
def _policy(ctx):
    from core import killswitch, policy
    policy.AUDIT_PATH = ctx["tmp"] / "audit.jsonl"
    killswitch._FLAG_PATH = ctx["tmp"] / "ks.flag"
    assert policy.evaluate("rm_all", {}, kind="unknown").action == policy.DENY
    assert policy.evaluate("file_controller", {"action": "delete"}, kind="action",
                           attended=True).action == policy.ASK
    assert policy.evaluate("shell", {"command": "x"}, kind="action",
                           attended=True).action == policy.DELEGATE
    killswitch.trigger("selftest")
    try:
        assert policy.evaluate("file_controller", {"action": "write"}, kind="action",
                               attended=True).action == policy.DENY
    finally:
        killswitch.reset()
    return "deny-by-default, LVL3 gated, killswitch enforced"


@check("approval_gate_headless")
def _confirm(ctx):
    from core import confirm, refusal
    confirm.bind(show=None, hide=None)
    out = confirm.request("selftest", "Do something", "", lambda: "RAN")
    assert refusal.is_refusal(out), "headless confirm must refuse"
    return "fails closed without HUD"


@check("stores_roundtrip")
def _stores(ctx):
    from core import tasks
    from core.approval_queue import ApprovalQueue
    from core.goal_store import GoalStore
    from core.goals import manual_spec
    from core.scheduler import Scheduler
    from core.notify import NotifyQueue
    t = ctx["tmp"]
    tasks.connect(t / "tasks.sqlite")
    tid = tasks.create_task("selftest")
    assert tasks.get_task(tid)["goal"] == "selftest"
    q = ApprovalQueue(t / "approvals.sqlite")
    aid = q.request("c", "t", {"a": 1}, ttl=5)
    assert q.get(aid)["status"] == "pending"
    q.close()
    g = GoalStore(t / "goals.sqlite")
    run = g.create(manual_spec("selftest goal", [{"text": "x", "kind": "deterministic",
                                                  "spec": {"kind": "file_exists", "path": "/nope"}}]))
    assert g.get(run.id) is not None
    g.close()
    s = Scheduler(t / "sched.sqlite", fire_fn=lambda r, k: None, enforce_limits=True)
    s.add_interval("x", 3600, "goal")
    assert len(s.list()) == 1
    n = NotifyQueue(t / "notify.sqlite")
    n.enqueue({"text": "x"}, dedup_key="k")
    assert n.pending_count() == 1
    return "tasks, approvals, goals, schedules, notifications"


@check("dashboard_app")
def _dash(ctx):
    try:
        from fastapi.testclient import TestClient
        from dashboard.server import DashboardServer
    except Exception as e:
        raise Skip(f"dashboard deps unavailable: {type(e).__name__}")
    srv = DashboardServer()
    c = TestClient(srv.app)                      # in-process: no socket is bound
    assert c.get("/health").json() == {"status": "ok"}
    assert c.get("/api/data/status").status_code == 401
    return "health ok, unauthenticated 401"


@check("safety_contracts")
def _contracts(ctx):
    from core import refusal, taint, tool_result
    assert refusal.is_refusal(refusal.refused("x")) and not refusal.is_refusal("[REFUSED] x")
    assert tool_result.is_failure(tool_result.failed("x"))
    taint.clear()
    out = taint.after_result("web_search", {}, "outside text")
    assert out.startswith("[UNTRUSTED CONTENT")
    taint.clear()
    return "refusal / failure typing, untrusted envelope"


@check("memory_footprint")
def _mem(ctx):
    try:
        import psutil
    except Exception:
        raise Skip("psutil unavailable")
    rss = psutil.Process().memory_info().rss / (1024 * 1024)
    ctx["rss_mb"] = round(rss, 1)
    budget = float(os.environ.get("JARVIS_SELFTEST_RSS_MB", "450"))
    if rss > budget:
        raise AssertionError(f"self-test process RSS {rss:.0f} MB > budget {budget:.0f} MB")
    return f"{rss:.0f} MB RSS after loading core + {ctx.get('tools', '?')} tools"


# ----------------------------------------------------------------- runner
def run() -> dict:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    results = []
    with tempfile.TemporaryDirectory(prefix="jarvis-selftest-") as d:
        ctx = {"tmp": Path(d)}
        for name, fn in CHECKS:
            t0 = time.monotonic()
            try:
                detail = fn(ctx)
                status = "ok"
            except Skip as e:
                status, detail = "skipped", str(e)
            except Exception as e:
                status = "failed"
                detail = f"{type(e).__name__}: {e}"[:300]
                if os.environ.get("JARVIS_SELFTEST_TRACE"):
                    detail += "\n" + traceback.format_exc()[-1500:]
            results.append({"check": name, "status": status, "detail": str(detail),
                            "ms": round((time.monotonic() - t0) * 1000)})
    summary = {s: sum(r["status"] == s for r in results) for s in ("ok", "failed", "skipped")}
    return {"ok": summary["failed"] == 0, "summary": summary, "results": results}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="JARVIS headless self-test")
    ap.add_argument("--brief", action="store_true")
    ap.add_argument("--no-keychain", action="store_true",
                    help="never query the OS keychain (CI, automated runs)")
    a = ap.parse_args(argv)
    if a.no_keychain:
        from core import secrets
        secrets._try_keyring = lambda: None
    rep = run()
    if a.brief:
        for r in rep["results"]:
            print(f"{r['status'].upper():8} {r['check']:24} {r['detail'].splitlines()[0]}")
        print(f"RESULT: {'PASS' if rep['ok'] else 'FAIL'} {rep['summary']}")
    else:
        print(json.dumps(rep, indent=2))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
