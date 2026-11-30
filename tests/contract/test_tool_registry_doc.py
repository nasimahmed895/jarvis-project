"""P2-01: the generated tool registry covers every loaded tool and is in sync."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]


def _gen():
    spec = importlib.util.spec_from_file_location("tool_inventory", ROOT / "scripts" / "tool_inventory.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_registry_lists_every_loaded_tool_once():
    from core import action_loader
    m = _gen()
    rows = m.build()
    names = [r["name"] for r in rows]
    assert len(names) == len(set(names))
    loaded = action_loader.discover_actions(ROOT / "actions", logger=lambda x: None).names()
    assert loaded <= set(names)
    assert {"agent", "save_memory", "screen_process"} <= set(names)       # native tools too
    assert all(r["verbs"] for r in rows)


def test_committed_registry_doc_is_up_to_date():
    m = _gen()
    doc = (ROOT / "docs" / "JARVIS_TOOL_REGISTRY.md").read_text(encoding="utf-8")
    assert doc == m.markdown(m.build()), "run: python3 scripts/tool_inventory.py --markdown docs/JARVIS_TOOL_REGISTRY.md"
