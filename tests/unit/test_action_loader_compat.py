"""Phase 0 / C1 finding: the real app rejected 7 actions at startup
(habit, pdf_gen, downloader, file_dedupe, file_watcher, net_monitor,
productivity_report) because they use a "run" handler key and lowercase
JSON-Schema types. They now load; nothing in actions/ may be rejected."""
from __future__ import annotations

from pathlib import Path

import pytest

from core import action_loader as al

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]


def test_every_action_module_loads_without_rejection():
    msgs = []
    reg = al.discover_actions(ROOT / "actions", logger=msgs.append)
    rejected = [m for m in msgs if "rejected" in m]
    assert rejected == [], rejected
    for name in ("habit", "pdf_generate", "download", "file_dedupe", "file_watcher",
                 "net_monitor", "productivity_report"):
        assert reg.has(name), name


def test_schema_types_are_normalised_recursively():
    out = al._normalize_schema_types({"type": "object", "properties": {
        "a": {"type": "string"}, "b": {"type": "array", "items": {"type": "integer"}}}})
    assert out["type"] == "OBJECT"
    assert out["properties"]["b"]["items"]["type"] == "INTEGER"


def test_run_alias_handler_is_called_with_parameters():
    class M:
        TOOL = {"name": "t1", "description": "d",
                "parameters": {"type": "object", "properties": {}},
                "run": lambda parameters, **kw: f"got {parameters['x']}"}
    rec = al._validate(M, "t1.py")
    assert rec.valid, rec.error
    reg = al.ActionRegistry({"t1": rec}, lambda m: None)
    assert reg.run("t1", {"x": 3}) == "got 3"


def test_newly_loaded_sensitive_tools_are_classified_by_the_central_policy():
    from core import policy
    assert policy.evaluate("file_dedupe", {"action": "apply"}, kind="action").action == policy.ASK
