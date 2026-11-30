"""Phase 0 / C5 - startup reliability: API key loading, init-failure
visibility, sanitised status, shutdown cleanup.

main.py is not importable headless (PyQt6 + audio at import), so its key
loader is extracted with ast and executed in isolation - the real code, not a
copy."""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path

import pytest

from core import startup_status as ss

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]
MAIN_SRC = (ROOT / "main.py").read_text(encoding="utf-8")


def _load_key_fn(api_path):
    tree = ast.parse(MAIN_SRC)
    keep = [n for n in tree.body if isinstance(n, (ast.ClassDef, ast.FunctionDef))
            and n.name in ("MissingAPIKeyError", "_get_api_key")]
    assert len(keep) == 2
    ns = {"os": os, "json": json, "API_CONFIG_PATH": api_path}
    exec(compile(ast.Module(body=keep, type_ignores=[]), "main.py", "exec"), ns)
    return ns["_get_api_key"], ns["MissingAPIKeyError"]


@pytest.fixture
def keyenv(tmp_path, monkeypatch):
    from core import gemini
    f = tmp_path / "api_keys.json"
    monkeypatch.setattr(gemini, "_KEY_FILE", f)
    monkeypatch.setattr(gemini, "_cached_key", None)
    from core import secrets as sec
    monkeypatch.setattr(sec, "get_api_key", lambda name: "")
    monkeypatch.setattr(sec, "keychain_get", lambda name: None)   # never the real keychain
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    return f


def test_missing_key_raises_actionable_error_without_fake_key(keyenv):
    fn, Missing = _load_key_fn(keyenv)
    with pytest.raises(Missing) as ei:
        fn()
    msg = str(ei.value)
    assert "GEMINI_API_KEY" in msg and str(keyenv) in msg and "setup screen" in msg


def test_key_from_json_file(keyenv):
    keyenv.write_text(json.dumps({"gemini_api_key": "AIzaFROMJSON"}))
    fn, _ = _load_key_fn(keyenv)
    assert fn() == "AIzaFROMJSON"


def test_env_var_wins_and_keychain_is_used(keyenv, monkeypatch):
    fn, _ = _load_key_fn(keyenv)
    from core import secrets as sec
    monkeypatch.setattr(sec, "get_api_key", lambda name: "AIzaKEYCHAIN")
    monkeypatch.setattr(sec, "keychain_get", lambda name: "AIzaKEYCHAIN")
    assert fn() == "AIzaKEYCHAIN"              # keychain-only install now works
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaENV")
    assert fn() == "AIzaENV"


def test_re_entered_key_is_picked_up_not_stale(keyenv):
    """The loader refreshes the gemini cache, so a key typed into the setup
    screen after a failure is used on the next connect (stale-cache bug)."""
    fn, _ = _load_key_fn(keyenv)
    keyenv.write_text(json.dumps({"gemini_api_key": "AIzaOLD"}))
    assert fn() == "AIzaOLD"
    keyenv.write_text(json.dumps({"gemini_api_key": "AIzaNEW"}))
    assert fn() == "AIzaNEW"


def test_blank_or_malformed_config_is_missing_not_crash(keyenv):
    fn, Missing = _load_key_fn(keyenv)
    keyenv.write_text("{not json")
    with pytest.raises(Missing):
        fn()
    keyenv.write_text(json.dumps({"gemini_api_key": "   "}))
    with pytest.raises(Missing):
        fn()


def test_run_loop_routes_missing_key_to_setup_and_fixes_dead_backoff():
    i = MAIN_SRC.index("_missing = isinstance(e, MissingAPIKeyError)")
    block = MAIN_SRC[i:i + 1800]
    assert "self.ui.prompt_reconfig()" in block
    assert "_gemini.api_key(refresh=True)" in block
    assert "self._conn_backoff = 3" in block
    assert "\n                    _conn_backoff = 3\n" not in MAIN_SRC.replace("\r\n", "\n")


def test_tool_call_console_line_prints_arg_names_not_values():
    assert 'print(f"[JARVIS] 🔧 {name}  {args}")' not in MAIN_SRC
    assert 'args={sorted(args)}' in MAIN_SRC


# ------------------------------------------------------------ status registry
@pytest.fixture(autouse=True)
def _clean():
    ss.reset()
    yield
    ss.reset()


def test_status_all_ok_reports_nothing():
    ss.record("dashboard", ss.OK)
    ss.record("goal_runner", ss.OK)
    assert ss.summary_line() is None and ss.problems() == []


def test_partial_init_is_never_reported_as_plain_success():
    ss.record("dashboard", ss.OK)
    ss.record("mcp", ss.DEGRADED, "failed: github")
    ss.record("goal_runner", ss.FAILED, "ImportError: x")
    ss.record("backend_init", ss.CRITICAL, "sqlite locked")
    line = ss.summary_line()
    assert line.startswith("SYS: Started with 3 subsystem problem(s)")
    assert line.index("backend_init") < line.index("goal_runner") < line.index("mcp")
    assert "online" not in line.lower()


def test_status_details_are_sanitised():
    secret = "AIza" + "S" * 35
    e = ss.record_exception("providers", RuntimeError(f"bad key {secret} " + "x" * 500))
    assert secret not in e["detail"] and len(e["detail"]) <= 240
    assert e["state"] == ss.FAILED
    with pytest.raises(ValueError):
        ss.record("x", "great")


def test_main_records_subsystem_status_and_shows_degraded_line():
    for needle in ('startup_status.record_exception("dashboard", e)',
                   'startup_status.record_exception("goal_runner", _gr_err)',
                   'startup_status.record_exception("push_to_talk", e)',
                   'startup_status.record_exception("backend_init", e, critical=True)',
                   "_degraded = startup_status.summary_line()",
                   "init_logging()"):
        assert needle in MAIN_SRC, needle


def test_backend_init_failure_is_shown_not_silent():
    i = MAIN_SRC.index("def main():")
    body = MAIN_SRC[i:i + 2600]
    assert "jarvis = JarvisLive(ui)" in body
    j = body.index("jarvis = JarvisLive(ui)")
    assert body.rfind("try:", 0, j) > body.rfind("ui.wait_for_api_key()", 0, j)
    assert "ui.write_log(f\"ERR: JARVIS could not start" in body
    assert "aboutToQuit.connect" in body


# --------------------------------------------------------------- MCP + exit
def test_mcp_start_failure_is_notified_and_recorded(tmp_path, monkeypatch):
    from core import mcp_client
    cfg = tmp_path / "mcp.json"
    cfg.write_text(json.dumps({"servers": [{"name": "broken", "command": ["x"]}]}))

    def boom(self):
        raise FileNotFoundError("npx")
    monkeypatch.setattr(mcp_client.MCPServer, "start", boom)
    notes = []
    reg = mcp_client.MCPRegistry(notify=notes.append)
    reg.load_from_config(cfg)
    assert any(n.startswith("ERR: MCP 'broken' failed") for n in notes)
    assert ss.snapshot()["mcp"]["state"] == ss.DEGRADED


def test_mcp_bad_config_is_notified(tmp_path):
    from core import mcp_client
    cfg = tmp_path / "mcp.json"
    cfg.write_text("{broken")
    notes = []
    mcp_client.MCPRegistry(notify=notes.append).load_from_config(cfg)
    assert notes and notes[0].startswith("ERR: MCP config")
    assert ss.snapshot()["mcp"]["state"] == ss.FAILED


def test_shutdown_helper_runs_every_step_even_if_one_fails():
    tree = ast.parse(MAIN_SRC)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
              and n.name == "_shutdown_subsystems")
    calls = []

    class Logger:
        def info(self, *a):
            calls.append(("info", a[1]))

        def error(self, *a):
            calls.append(("error", a[1]))

    class PTT:
        def stop(self):
            raise RuntimeError("driver gone")

    class MCP:
        def shutdown(self):
            calls.append(("mcp-stopped", None))

    ns = {"get_logger": lambda n: Logger(), "startup_status": ss}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "main.py", "exec"), ns)
    jarvis = type("J", (), {"_ptt": PTT(), "_mcp": MCP()})()
    ns["_shutdown_subsystems"](jarvis)
    assert ("error", "push_to_talk") in calls
    assert ("mcp-stopped", None) in calls and ("info", "mcp") in calls
    assert ("info", "goal_runner") in calls
