"""main.py wiring for the goal runner, checked statically (main.py is not importable headless)."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

MAIN = Path(__file__).resolve().parents[2] / "main.py"


def _calls(tree):
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            yield n


def test_main_still_parses_and_wiring_lines_exist():
    tree = ast.parse(MAIN.read_text(encoding="utf-8"))
    cfg = [c for c in _calls(tree) if c.func.attr == "ensure_configured"
           and isinstance(c.func.value, ast.Name) and c.func.value.id == "goal_runner"]
    assert len(cfg) == 1
    kw = {k.arg: ast.unparse(k.value) for k in cfg[0].keywords}
    # cycle 2: the real provider router + executor identity are wired in
    assert kw == {"declarations_provider": "self._all_declarations",
                  "notify": "self.ui.write_log",
                  "router_provider": "_gr_prov.get_router",
                  "executor_provider_fn": "_gr_prov.executor_provider"}
    assert any(c.func.attr == "add_terminal_listener" and ast.unparse(c.func.value) == "self._worker"
               and ast.unparse(c.args[0]).endswith(".on_task_terminal") for c in _calls(tree))
    # Phase 0 / C6: the sweep is started through the single-flight API, and
    # main.py no longer spawns its own reconcile thread per reconnect.
    assert any(c.func.attr == "start_reconcile" for c in _calls(tree))
    assert not any("reconcile" in ast.unparse(c) for c in _calls(tree)
                   if c.func.attr == "Thread")
    assert not [c for c in _calls(tree) if c.func.attr == "configure"
                and isinstance(c.func.value, ast.Name) and c.func.value.id == "goal_runner"]


def test_wiring_is_guarded_and_after_worker_creation():
    src = MAIN.read_text(encoding="utf-8")
    tree = ast.parse(src)
    tries = [t for t in ast.walk(tree) if isinstance(t, ast.Try)
             and any(isinstance(n, ast.ImportFrom) and n.names[0].name == "goal_runner"
                     for n in t.body)]
    assert len(tries) == 1
    h = tries[0].handlers
    assert len(h) == 1 and ast.unparse(h[0].type) == "Exception"       # cannot stop startup
    lines = src.splitlines()
    worker_line = next(i for i, l in enumerate(lines) if "self._worker = TaskWorker(" in l)
    try_line = tries[0].lineno - 1
    run_line = next(i for i, l in enumerate(lines) if "tg.create_task(self._worker.run())" in l)
    assert worker_line < try_line < run_line


def test_main_py_still_crlf_on_every_line():
    data = MAIN.read_bytes()
    assert data.count(b"\r\n") == data.count(b"\n") > 0
    assert data.count(b"\r") == data.count(b"\r\n")                  # no stray lone CR
