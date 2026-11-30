"""Regression tests for the Phase 4 boundary security review (L2, L4, L5, L8)."""
from __future__ import annotations

import inspect
import sqlite3

import pytest

from actions import team
from core import business as biz
from core import roles


def test_replan_declarations_are_filtered_by_task_role():
    # L2: a replan must not show the planner tools outside the task's role.
    from core import worker
    src = inspect.getsource(worker.TaskWorker._attempt_replan) \
        if hasattr(worker, "TaskWorker") else inspect.getsource(worker)
    assert "role_for_task(task_id)" in src and "filter_declarations" in src
    decls = [{"name": "web_search"}, {"name": "shell"}, {"name": "finance"}, {"name": "goal"}]
    kept = [d["name"] for d in roles.filter_declarations(roles.BUILTIN["research_analyst"], decls)]
    assert kept == ["web_search"]
    assert roles.filter_declarations(roles.DENY_ALL, decls) == []


def test_delegation_rate_limit(monkeypatch):
    # L4: the owner's team tool cannot be looped into unbounded delegation.
    monkeypatch.setattr(team, "_RECENT", [])
    for _ in range(team.MAX_DELEGATIONS_PER_HOUR):
        assert team._rate_ok()
    assert not team._rate_ok()


@pytest.mark.parametrize("bad", ["abc", None, "", "1; DROP", [1]])
def test_tree_ids_are_parsed_safely(bad):
    # L8: junk ids give a message, never an exception.
    out = team.team({"action": "tree_status", "id": bad})
    assert isinstance(out, str)


def test_store_opens_paths_with_special_characters_read_only(tmp_path):
    # L5: '?' or '#' in a path must not break or alter the URI options.
    d = tmp_path / "we?ird#dir name"
    d.mkdir()
    p = d / "projects.sqlite"
    con = sqlite3.connect(str(p))
    con.execute("CREATE TABLE t(x)")
    con.commit()
    con.close()
    ro = biz._store(p)
    assert ro is not None
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("INSERT INTO t VALUES (1)")
    ro.close()
