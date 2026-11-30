"""Load the REAL dispatcher methods from main.py into a headless harness.

main.py cannot be imported without PyQt6/audio, so the methods are extracted
with ast and executed against stub registries. Python resolves globals at
call time, so only the names on the executed branch must exist; everything
else in the namespace is a deliberately minimal stand-in."""
from __future__ import annotations

import ast
import asyncio
import traceback
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
# Methods still defined on JarvisLive in main.py (the dispatch helpers moved
# to core.runtime.dispatch.DispatchMixin in Phase 3 / P3-03 and are inherited).
METHODS = ("_agent_dispatch", "_agent_dispatch_body", "_execute_tool_inner")


@dataclass
class FunctionResponse:
    id: object
    name: str
    response: dict


class _Types:
    FunctionResponse = FunctionResponse


class Registry:
    """Stub action / plugin registry that records real executions."""

    def __init__(self, handlers=None):
        self.handlers = dict(handlers or {})
        self.ran = []

    def has(self, name):
        return name in self.handlers

    def run(self, name, args, *a, **kw):
        self.ran.append((name, dict(args)))
        return self.handlers[name](dict(args))

    def get_tool_declarations(self):
        return [{"name": n} for n in self.handlers]


class MCP(Registry):
    def call(self, name, args):
        return self.run(name, args)


class _UI:
    muted = True

    def __init__(self):
        self.logs = []

    def write_log(self, t):
        self.logs.append(t)

    def set_state(self, s):
        pass

    def show_content(self, *a):
        pass


class _Journal:
    @staticmethod
    def write(*a, **k):
        pass


def build(actions=None, plugins=None, mcp=None, native=("save_memory",)):
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "JarvisLive")
    found = {}
    for n in cls.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in METHODS:
            found[n.name] = n
    assert set(METHODS) <= set(found), set(METHODS) - set(found)

    from core import confirm as confirm_gate
    from core.runtime.dispatch import DispatchMixin
    from core import policy as central_policy
    from core.worker import run_in_thread
    ns = {
        "asyncio": asyncio, "SimpleNamespace": SimpleNamespace, "types": _Types,
        "central_policy": central_policy, "confirm_gate": confirm_gate,
        "run_in_thread": run_in_thread, "agent_journal": _Journal,
        "traceback": traceback, "threading": __import__("threading"),
        "TOOL_DECLARATIONS": [{"name": n} for n in native],
        "DispatchMixin": DispatchMixin,
        "update_memory": lambda d: None, "search_memory": lambda q, limit=8: "",
        "get_system_status": lambda: "ok",
        "print": lambda *a, **k: None,
        "_TOOL_POOL": __import__("concurrent.futures", fromlist=["x"]).ThreadPoolExecutor(4),
    }
    body = [found[m] for m in METHODS]
    klass = ast.ClassDef(name="Harness", bases=[ast.Name(id="DispatchMixin", ctx=ast.Load())],
                         keywords=[], body=body, decorator_list=[])
    mod = ast.Module(body=[klass], type_ignores=[])
    ast.fix_missing_locations(mod)
    exec(compile(mod, str(ROOT / "main.py"), "exec"), ns)
    h = ns["Harness"]()
    h.TOOL_DECLARATIONS = [{"name": n} for n in native]
    h._action_registry = Registry(actions)
    h._plugin_registry = Registry(plugins)
    h._mcp = MCP(mcp)
    h.ui = _UI()
    h.speak = lambda *a, **k: None
    h._loop = None
    return h
