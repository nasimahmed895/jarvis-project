"""Phase 3 / P3-01 - API keys in the keychain, never printed, with a safe
migration and rollback. Uses an in-memory fake keychain (the real login
keychain is never touched by tests)."""
from __future__ import annotations

import importlib.util
import json
import os
import stat
from pathlib import Path

import pytest

from core import secrets

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]


class FakeKeyring:
    def __init__(self):
        self.store = {}

    def get_password(self, svc, k):
        return self.store.get((svc, k))

    def set_password(self, svc, k, v):
        self.store[(svc, k)] = v

    def delete_password(self, svc, k):
        self.store.pop((svc, k))


@pytest.fixture
def kr(monkeypatch):
    k = FakeKeyring()
    monkeypatch.setattr(secrets, "_try_keyring", lambda: k)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    return k


def _mode(p):
    return stat.S_IMODE(os.stat(p).st_mode)


def test_save_puts_secrets_in_keychain_not_file(kr, tmp_path):
    cfg = tmp_path / "api_keys.json"
    where = secrets.save_config_with_secrets(
        {"gemini_api_key": "AIzaNEW", "os_system": "mac", "llm_api_key": "sk-x"}, cfg)
    assert where == {"gemini_api_key": "keychain", "llm_api_key": "keychain"}
    data = json.loads(cfg.read_text())
    assert "gemini_api_key" not in data and "llm_api_key" not in data and data["os_system"] == "mac"
    assert _mode(cfg) == 0o600
    assert secrets.keychain_get("gemini_api_key") == "AIzaNEW"
    assert secrets.has_gemini_key(data)


def test_without_keychain_falls_back_to_0600_file_and_clears_stale_keychain(monkeypatch, tmp_path):
    cfg = tmp_path / "api_keys.json"
    stale = FakeKeyring()
    stale.store[(secrets._SERVICE_NAME, secrets._API_KEY_PREFIX + "gemini_api_key")] = "AIzaOLD"

    class Broken(FakeKeyring):
        def set_password(self, *a):
            raise RuntimeError("locked")
    b = Broken()
    b.store = stale.store
    monkeypatch.setattr(secrets, "_try_keyring", lambda: b)
    where = secrets.save_config_with_secrets({"gemini_api_key": "AIzaNEW", "os_system": "mac"}, cfg)
    assert where["gemini_api_key"] == "file"
    assert json.loads(cfg.read_text())["gemini_api_key"] == "AIzaNEW"
    assert _mode(cfg) == 0o600
    assert secrets.keychain_get("gemini_api_key") is None      # stale copy removed


def test_migration_copies_verifies_and_removes_only_when_asked(kr, tmp_path):
    cfg = tmp_path / "api_keys.json"
    cfg.write_text(json.dumps({"gemini_api_key": "AIzaP", "os_system": "mac"}))
    rep = secrets.migrate_plaintext(cfg)
    assert rep["migrated"] == ["gemini_api_key"] and rep["removed"] == []
    assert json.loads(cfg.read_text())["gemini_api_key"] == "AIzaP"     # untouched
    rep = secrets.migrate_plaintext(cfg, remove=True)
    assert rep["removed"] == ["gemini_api_key"]
    assert "gemini_api_key" not in json.loads(cfg.read_text()) and _mode(cfg) == 0o600
    back = secrets.restore_to_file(cfg)
    assert back["restored"] == ["gemini_api_key"]
    assert json.loads(cfg.read_text())["gemini_api_key"] == "AIzaP"


def test_migration_script_never_prints_a_key(kr, tmp_path, capsys):
    cfg = tmp_path / "api_keys.json"
    cfg.write_text(json.dumps({"gemini_api_key": "AIzaSECRET123", "os_system": "mac"}))
    spec = importlib.util.spec_from_file_location("mig", ROOT / "scripts" / "migrate_keys_to_keychain.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkey = m.secrets
    assert m.main(["--config", str(cfg), "--remove-plaintext"]) == 0
    out = capsys.readouterr().out
    assert "AIzaSECRET123" not in out and "gemini_api_key" in out
    assert monkey.keychain_get("gemini_api_key") == "AIzaSECRET123"


def test_live_key_loader_prefers_env_then_keychain_then_file(kr, tmp_path, monkeypatch):
    import ast
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    keep = [n for n in tree.body if isinstance(n, (ast.ClassDef, ast.FunctionDef))
            and n.name in ("MissingAPIKeyError", "_get_api_key")]
    cfg = tmp_path / "api_keys.json"
    cfg.write_text(json.dumps({"gemini_api_key": "AIzaFILE"}))
    ns = {"os": os, "json": json, "API_CONFIG_PATH": cfg}
    exec(compile(ast.Module(body=keep, type_ignores=[]), "main.py", "exec"), ns)
    get = ns["_get_api_key"]
    assert get() == "AIzaFILE"
    secrets.set_api_key("gemini_api_key", "AIzaKEYCHAIN")
    assert get() == "AIzaKEYCHAIN"
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaENV")
    assert get() == "AIzaENV"


def test_setup_screen_uses_the_secure_save():
    src = (ROOT / "ui.py").read_text(encoding="utf-8")
    i = src.index("def _on_setup_done")
    body = src[i:i + 3000]
    assert "save_config_with_secrets(merged, API_FILE)" in body
    assert "API_FILE.write_text(json.dumps(merged" not in body
    assert "_sec.has_gemini_key(d)" in src
