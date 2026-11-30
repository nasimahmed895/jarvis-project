"""
core/runtime/dispatch.py - tool dispatch / authorization helpers of the live
assistant (extracted from main.py JarvisLive in Phase 3 / P3-03).

JarvisLive inherits DispatchMixin. The methods are unchanged; only their home
moved, so they can be imported and tested directly. The mixin expects the
host class to provide: TOOL_DECLARATIONS, _action_registry, _plugin_registry,
_mcp and _loop.
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

from core import policy as central_policy

# Live tool calls run on their OWN bounded pool (Phase 2 review M2): a tool
# that hangs past its timeout keeps a thread, but can no longer starve
# asyncio's default executor that the rest of the app relies on.
TOOL_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="tool")


class DispatchMixin:
    TOOL_DECLARATIONS: list = []

    _WORKER_INLINE = frozenset({"system_status", "recall_memory", "save_memory", "undo"})

    def _native_tool_names(self) -> frozenset:
        names = getattr(self, "_native_names_cache", None)
        if names is None:
            names = frozenset(
                (d.get("name") if isinstance(d, dict) else getattr(d, "name", ""))
                for d in self.TOOL_DECLARATIONS)
            self._native_names_cache = names
        return names

    def _tool_kind(self, name: str, *, worker: bool = False) -> str:
        """Which registry owns `name`, in the SAME order each dispatcher
        uses, so the policy classifies the handler that will actually run."""
        if worker:
            if name.startswith("mcp__") and self._mcp.has(name):
                return central_policy.MCP
            if self._action_registry.has(name):
                return central_policy.ACTION
            if self._plugin_registry.has(name):
                return central_policy.PLUGIN
            if name in self._WORKER_INLINE:
                return central_policy.NATIVE
            return central_policy.UNKNOWN
        if name in self._native_tool_names() and not self._action_registry.has(name):
            return central_policy.NATIVE
        if self._action_registry.has(name):
            return central_policy.ACTION
        if name.startswith("mcp__") and self._mcp.has(name):
            return central_policy.MCP
        if self._plugin_registry.has(name):
            return central_policy.PLUGIN
        if name in self._native_tool_names():
            return central_policy.NATIVE
        return central_policy.UNKNOWN

    async def _bounded(self, name: str, fut):
        """P2-04: every live tool call has a wall-clock budget. On timeout the
        model gets a typed FAILED result saying the outcome is UNKNOWN (the
        thread may still finish), never a silent hang or a fake success."""
        from core import tool_result as _tr
        limit = _tr.timeout_for(name)
        try:
            return await asyncio.wait_for(fut, timeout=limit)
        except (asyncio.TimeoutError, TimeoutError):
            return _tr.timed_out(name, limit)

    def _approved_rerun(self, coro_factory):
        """Build the callable core.confirm runs (off the Qt thread) after a
        human accepts: it re-enters the dispatcher on the event loop with the
        one-time grant and returns the tool's text result."""
        loop = self._loop

        def _run(grant, frozen_args):
            if loop is None or loop.is_closed():
                raise RuntimeError("the session that requested this approval has ended")
            fut = asyncio.run_coroutine_threadsafe(coro_factory(grant, frozen_args), loop)
            try:
                out = fut.result(timeout=900)
            except TimeoutError:
                fut.cancel()
                raise
            # The live path returns a FunctionResponse; the owner (and the
            # worker's outcome listener) need the tool's own result text.
            resp = getattr(out, "response", None)
            if isinstance(resp, dict):
                r = resp.get("result", "Done.")
                return r if isinstance(r, str) else str(r)    # keeps RefusalStr
            return out
        return _run
