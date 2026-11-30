"""Cycle 2 / S2 side channel: file_controller must not reach secrets or the
sqlite stores whose destructive actions are gated elsewhere."""
from __future__ import annotations

from pathlib import Path

import pytest

import actions.file_controller as fc

ROOT = Path(fc._PROJECT_ROOT)


@pytest.fixture
def open_home(monkeypatch, tmp_path):
    """Pretend the tmp dir is the (only) safe root so only the protection rules decide."""
    monkeypatch.setattr(fc, "_SAFE_ROOTS", [tmp_path, ROOT])
    monkeypatch.setattr(fc, "_PROTECTED_HOME_DIRS", ())
    return tmp_path


@pytest.mark.parametrize("rel", ["memory/finance.sqlite", "memory/crm.sqlite", "memory/payments.sqlite",
                                 "memory/tasks.sqlite-wal", "memory/approvals.sqlite-shm",
                                 "config/api_keys.json", "config/certs/key.pem", "config/.memory_key"])
def test_project_secrets_and_stores_are_not_safe_paths(open_home, rel):
    assert fc._is_safe_path(ROOT / rel) is False


def test_ordinary_files_are_still_allowed(open_home):
    assert fc._is_safe_path(open_home / "notes.txt") is True
    assert fc._is_safe_path(ROOT / "README.md") is True


def test_sqlite_file_anywhere_is_protected(open_home):
    assert fc._is_safe_path(open_home / "mydata.sqlite") is False
    assert fc._is_safe_path(open_home / "Backup.DB") is False


def test_home_credential_dirs_are_protected():
    for d in (".ssh", ".aws", ".gnupg"):
        assert fc._is_protected_path((Path.home() / d / "x").resolve()) is True


def test_delete_move_write_read_all_refuse_a_finance_store(open_home, monkeypatch):
    proj = open_home / "proj"                     # a throwaway project tree, never the real one
    (proj / "memory").mkdir(parents=True)
    (proj / "config").mkdir()
    monkeypatch.setattr(fc, "_PROJECT_ROOT", proj)
    store = proj / "memory" / "finance.sqlite"
    store.write_bytes(b"SQLite format 3\x00 precious data")
    before = store.read_bytes()
    for out in (fc.delete_file(str(store)),
                fc.write_file(str(store), content="garbage"),
                fc.read_file(str(store)),
                fc.move_file(str(store), destination=str(open_home)),
                fc.rename_file(str(store), new_name="x.sqlite"),
                fc.copy_file(str(store), destination=str(open_home))):
        assert out.startswith("[REFUSED] Access denied"), out
    assert store.read_bytes() == before            # untouched, not trashed, not moved


def test_symlink_into_a_protected_store_is_refused(open_home, tmp_path):
    target = ROOT / "config" / "api_keys.json"
    link = tmp_path / "innocent.txt"
    link.symlink_to(target)
    assert fc._is_safe_path(link) is False       # resolve() follows the link
