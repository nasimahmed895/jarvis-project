"""Shared pytest fixtures for the market-package test suite.

Fixtures here MUST NOT touch the real `config/api_keys.json`, the real
`memory/long_term.json`, or the real database. Every test uses a tmp_path.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture
def tmp_config(tmp_path: Path) -> Path:
    """Create a minimal valid market_config file inside tmp_path and return it."""
    cfg = {
        "market_config": {
            "report_dir": "reports",
            "db_path": "memory/market.db",
        }
    }
    f = tmp_path / "api_keys.json"
    f.write_text(json.dumps(cfg), encoding="utf-8")
    return f


@pytest.fixture
def tmp_project(tmp_path: Path, monkeypatch) -> Path:
    """Pretend the project root is tmp_path. Resets config / db / reports / logs
    to live under tmp_path so no test can write into the real project tree.
    """
    (tmp_path / "config").mkdir()
    (tmp_path / "memory").mkdir()
    (tmp_path / "reports").mkdir()
    (tmp_path / "logs").mkdir()
    import market.config as _mc

    monkeypatch.setattr(_mc, "_project_root", lambda: tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def _isolated_approval_queue(tmp_path_factory, monkeypatch):
    """core.confirm / core.worker record approvals in a durable sqlite queue.
    Point the process default at a throwaway file so no test ever creates or
    mutates the real memory/approvals.sqlite."""
    from core import approval_queue, confirm
    db = tmp_path_factory.mktemp("approvals") / "approvals.sqlite"
    monkeypatch.setenv("JARVIS_APPROVALS_DB", str(db))
    approval_queue.reset_default()
    confirm.use_queue(confirm._UNSET)
    yield
    approval_queue.reset_default()
    confirm.use_queue(confirm._UNSET)


@pytest.fixture(autouse=True)
def _isolate_standing_approvals(tmp_path, monkeypatch):
    """Remembered approvals are process + file state: never let a test write
    config/approval_standing.json or inherit another test's approval."""
    from core import policy
    monkeypatch.setattr(policy, "_STANDING_PATH", tmp_path / "approval_standing.json")
    monkeypatch.setattr(policy, "_active_browser_host", lambda: "")   # never touch real Chrome
    policy._standing = {}
    yield
    policy._standing = None


@pytest.fixture(autouse=True)
def _reset_prompt_injection_taint():
    """Phase 1 / P1.7: taint is process state; never leak it between tests."""
    try:
        from core import taint
        taint.clear()
        with taint._lock:
            taint._tasks.clear()
    except Exception:
        pass
    yield


@pytest.fixture(autouse=True)
def _isolate_killswitch_flag(tmp_path, monkeypatch):
    """The killswitch now persists to a flag file (Phase 1 review H4): never
    let a test write ~/.jarvis_killswitch in the real home directory."""
    try:
        from core import killswitch
        monkeypatch.setattr(killswitch, "_FLAG_PATH", tmp_path / ".jarvis_killswitch_test")
        killswitch._flag_cache_at = 0.0
    except Exception:
        pass
    yield
    try:
        from core import killswitch
        killswitch.reset()
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _isolate_os_keychain(monkeypatch):
    """Phase 3 / P3-01: secrets now live in the OS keychain. No test may read
    or write the owner's real login keychain - every test gets an empty
    in-memory one (tests that need specific behaviour patch over it)."""
    store: dict = {}

    class _MemKeyring:
        def get_password(self, svc, k):
            return store.get((svc, k))

        def set_password(self, svc, k, v):
            store[(svc, k)] = v

        def delete_password(self, svc, k):
            store.pop((svc, k), None)
    try:
        from core import secrets
        kr = _MemKeyring()
        monkeypatch.setattr(secrets, "_try_keyring", lambda: kr)
    except Exception:
        pass
    yield


@pytest.fixture(autouse=True)
def _isolate_owner_config(tmp_path_factory, monkeypatch):
    """Phase 3: the key resolver reads config/api_keys.json. No test may read
    the owner's REAL config (a failing assertion once printed a real key):
    every test sees an empty, non-existent config path unless it sets its own."""
    fake = tmp_path_factory.mktemp("owner_config") / "api_keys.json"
    try:
        from core import secrets
        monkeypatch.setattr(secrets, "CONFIG_PATH", fake)
    except Exception:
        pass
    try:
        from core import gemini
        monkeypatch.setattr(gemini, "_KEY_FILE", fake, raising=False)
        monkeypatch.setattr(gemini, "_cached_key", None, raising=False)
    except Exception:
        pass
    try:
        import memory.config_manager as cm
        monkeypatch.setattr(cm, "CONFIG_FILE", fake, raising=False)
    except Exception:
        pass
    yield
