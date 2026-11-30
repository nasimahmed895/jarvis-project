"""Regression tests for the Phase 3 boundary security review (M1-M3, L1-L7)."""
from __future__ import annotations

import json
import os
import stat
import time
from pathlib import Path

import pytest

from core import killswitch, secrets, vectors

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]


def _mode(p):
    return stat.S_IMODE(os.stat(p).st_mode)


# M1 -------------------------------------------------------------------
@pytest.fixture
def vdb(tmp_path):
    vectors.connect(tmp_path / "v.sqlite")
    yield tmp_path / "v.sqlite"
    vectors.set_embedder(None)


def test_vectors_db_is_owner_only(vdb):
    assert _mode(vdb) == 0o600


def test_backfill_writes_no_text_only_rows_and_retries_later(vdb):
    vectors.set_embedder(lambda t: None)                    # embedding unavailable
    mem = {"notes": {"a": {"value": "secret note"}}}
    assert vectors.backfill_from_memory(mem) == {"indexed": 0, "remaining": 1}
    assert vectors.count() == 0                             # nothing stored in clear
    vectors.set_embedder(lambda t: [0.2] * vectors._EMBED_DIM)
    assert vectors.backfill_from_memory(mem)["indexed"] == 1
    assert vectors.has("memory", "notes/a")


def test_backfill_stops_when_emergency_stop_trips(vdb):
    calls = []

    def emb(t):
        calls.append(t)
        killswitch.trigger("t")
        return [0.1] * vectors._EMBED_DIM
    vectors.set_embedder(emb)
    mem = {"n": {str(i): {"value": f"v{i}"} for i in range(5)}}
    vectors.backfill_from_memory(mem)
    assert len(calls) == 1


# M2 -------------------------------------------------------------------
def test_startup_names_the_vendors_that_may_receive_prompts():
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "Planner prompts may be sent to:" in src


# M3 / L1 --------------------------------------------------------------
def test_existing_0644_config_is_hardened(tmp_path):
    p = tmp_path / "api_keys.json"
    p.write_text("{}")
    os.chmod(p, 0o644)
    assert secrets.harden_config_permissions(p) is True and _mode(p) == 0o600
    assert secrets.harden_config_permissions(p) is False


def test_secure_write_ignores_leftover_tmp_and_symlinks(tmp_path):
    p = tmp_path / "api_keys.json"
    target = tmp_path / "elsewhere.txt"
    target.write_text("untouched")
    (tmp_path / "api_keys.json.tmp").symlink_to(target)          # planted
    secrets.write_config_secure({"gemini_api_key": "k"}, p)
    assert target.read_text() == "untouched"
    assert not p.is_symlink() and _mode(p) == 0o600
    assert json.loads(p.read_text()) == {"gemini_api_key": "k"}
    assert not [x for x in tmp_path.iterdir() if x.name.startswith(".api_keys.json.")]


def test_config_manager_writes_are_secure():
    src = (ROOT / "memory" / "config_manager.py").read_text(encoding="utf-8")
    assert "CONFIG_FILE.write_text(" not in src and "_write_secure(data)" in src
    assert "config/*.tmp" in (ROOT / ".gitignore").read_text()


# L2 / L3 --------------------------------------------------------------
def test_ticket_dies_with_its_session(tmp_path):
    dash = pytest.importorskip("dashboard.server")
    from fastapi.testclient import TestClient
    s = dash.DashboardServer()
    s._uploads_dir = tmp_path
    (tmp_path / "a.txt").write_text("A")
    c = TestClient(s.app)
    tok = c.post("/login", json={"pin": s.new_key()}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    t = c.post("/api/download-ticket", headers=h, json={"name": "a.txt"}).json()["ticket"]
    c.post("/api/logout", headers=h)
    assert t not in s._dl_tickets
    assert c.get(f"/uploads/a.txt?ticket={t}").status_code == 401


def test_preauth_sockets_are_capped():
    src = (ROOT / "dashboard" / "server.py").read_text(encoding="utf-8")
    assert "self._preauth_sockets >= 8" in src and "timeout=2.0" in src


# L5 / L6 / L7 ---------------------------------------------------------
def test_reflection_lessons_are_tagged_unverified():
    src = (ROOT / "core" / "reflection.py").read_text(encoding="utf-8")
    assert "[unverified auto-lesson]" in src


def test_one_key_resolver_everywhere(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaENV")
    from core import gemini
    assert gemini.api_key(refresh=True) == "AIzaENV"
    for mod in ("code_helper", "computer_settings", "computer_control", "dev_agent", "desktop",
                "flight_finder", "file_processor", "youtube_video", "web_search"):
        src = (ROOT / "actions" / f"{mod}.py").read_text(encoding="utf-8")
        assert "resolve_gemini_key" in src, mod
        assert '["gemini_api_key"]' not in src, mod


def test_ci_least_privilege_and_pinned_tools():
    wf = (ROOT / ".github" / "workflows" / "macos.yml").read_text()
    assert "contents: read" in wf and "pytest==9.0.2" in wf and "ruff==0.17.6" in wf
