"""Phase 5 / P5-06 - release engineering: version, config validation, backup /
restore, safe upgrade, data migrations and release packaging.

Every test works in tmp_path. The owner's real config/ and memory/ are never
read: the only test that touches the real repository builds a release from
committed HEAD via `git archive` into tmp_path and inspects member NAMES.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from core import migrations as mig  # noqa: E402
from core import release_safety as rs  # noqa: E402
from core import version as ver  # noqa: E402


def _load(name):
    spec = importlib.util.spec_from_file_location(f"_p506_{name}", SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod            # dataclasses need the module registered
    spec.loader.exec_module(mod)
    return mod


bump_version = _load("bump_version")
validate_config = _load("validate_config")
backup = _load("backup")
upgrade = _load("upgrade")
package_release = _load("package_release")

SECRET = "AIzaSy-FAKE-SENTINEL-0123456789abcdef"
SECRET2 = "tg-bot-FAKE-SENTINEL-987654321"


# ══ fixtures ═════════════════════════════════════════════════════════════════

def _make_wal_db(path: Path, rows: int) -> sqlite3.Connection:
    """A WAL-mode db whose latest rows are still in the -wal file (the
    returned connection stays open so nothing is checkpointed)."""
    c = sqlite3.connect(str(path))
    c.execute("pragma journal_mode=wal")
    c.execute("pragma wal_autocheckpoint=0")
    c.execute("create table t (id integer primary key, v text)")
    c.executemany("insert into t (v) values (?)", [(f"row{i}",) for i in range(rows)])
    c.commit()
    return c


@pytest.fixture
def data_root(tmp_path):
    root = tmp_path / "jarvis"
    (root / "memory" / "journal").mkdir(parents=True)
    (root / "config" / "certs").mkdir(parents=True)
    conn = _make_wal_db(root / "memory" / "crm.sqlite", 25)
    assert (root / "memory" / "crm.sqlite-wal").exists()
    (root / "memory" / "long_term.json").write_text('{"facts": ["likes tea"]}')
    (root / "memory" / "journal" / "2026-11-30.jsonl").write_text('{"e": 1}\n')
    (root / "memory" / "session_handle.json").write_text('{"handle": "%s"}' % SECRET)
    (root / "memory" / "config_manager.py").write_text("# code, not data\n")
    (root / "memory" / "models").mkdir()
    (root / "memory" / "models" / "voice.onnx").write_bytes(b"\0" * 64)
    cfg = {"gemini_api_key": SECRET, "user_name": "Alice", "voice_name": "Kore",
           "wake_word_enabled": True, "plugins_enabled": {"x": False},
           "plugin_config": {"telegram": {"bot_token": SECRET2}}}
    (root / "config" / "api_keys.json").write_text(json.dumps(cfg))
    os.chmod(root / "config" / "api_keys.json", 0o600)
    (root / "config" / ".memory_key").write_text(SECRET)
    (root / "config" / "certs" / "jarvis.key").write_text(SECRET)
    (root / "config" / "client_secret_123.json").write_text(json.dumps({"s": SECRET}))
    (root / "config" / "mcp_servers.json").write_text(
        json.dumps({"servers": [{"name": "gh", "env": {"GITHUB_TOKEN": SECRET}}]}))
    (root / "config" / "providers.json").write_text(json.dumps({"mode": "fallback"}))
    (root / "config" / "dashboard.json").write_text(json.dumps({"remote": False}))
    (root / "config" / "site_creds.enc").write_bytes(b"gAAAA" + SECRET.encode())
    # an owner-settings file that (wrongly) carries a secret must be skipped
    (root / "config" / "approval.json").write_text(json.dumps({"hook": {"api_key": SECRET}}))
    (root / ".env").write_text(f"GEMINI_API_KEY={SECRET}\n")
    yield root
    conn.close()


def _names(archive: Path) -> list[str]:
    with tarfile.open(archive, "r:gz") as t:
        return t.getnames()


def _all_bytes(archive: Path) -> bytes:
    out = []
    with tarfile.open(archive, "r:gz") as t:
        for m in t.getmembers():
            if m.isfile():
                out.append(t.extractfile(m).read())
    return b"\n".join(out)


def _craft(path: Path, files: dict, *, manifest: dict | None = None, extra=(),
           data_version: int = 1, signed: bool = False) -> Path:
    """Hand-build a backup archive. files: rel -> bytes. extra: TarInfo
    objects (with optional bytes) appended verbatim."""
    entries = [{"path": rel, "kind": "file", "sha256": hashlib.sha256(b).hexdigest(),
                "size": len(b)} for rel, b in files.items()]
    man = manifest or {"format": 1, "app_version": "0.5.0-dev", "data_version": data_version,
                       "files": entries, "skipped": []}
    with tarfile.open(path, "w:gz") as t:
        mb = json.dumps(man).encode()
        ti = tarfile.TarInfo("MANIFEST.json")
        ti.size = len(mb)
        t.addfile(ti, io.BytesIO(mb))
        if signed:                               # signed with THIS test's keychain key
            sig = backup._signature_bytes(mb, backup._hmac_key(create=True))
            ti = tarfile.TarInfo("MANIFEST.sig")
            ti.size = len(sig)
            t.addfile(ti, io.BytesIO(sig))
        for rel, b in files.items():
            ti = tarfile.TarInfo("data/" + rel)
            ti.size = len(b)
            t.addfile(ti, io.BytesIO(b))
        for ti, b in extra:
            t.addfile(ti, io.BytesIO(b) if b is not None else None)
    return path


# ══ 1. version management ════════════════════════════════════════════════════

def test_single_source_version_is_valid_semver():
    assert ver.is_valid(ver.__version__)
    assert ver.__version__ == bump_version.read_version()
    assert isinstance(ver.DATA_VERSION, int) and ver.DATA_VERSION >= 1


@pytest.mark.parametrize("text", ["0.5.0", "0.5.0-dev", "1.2.3-rc.1+build.5", "10.20.30"])
def test_parse_valid(text):
    assert str(ver.parse_version(text)) == text


@pytest.mark.parametrize("text", ["", "1.2", "01.2.3", "1.2.3-", "v1.2.3", "1.2.3-dev..1",
                                  "1.2.3 extra", "1.2.3-01"])
def test_parse_invalid(text):
    with pytest.raises(ValueError):
        ver.parse_version(text)


def test_semver_precedence():
    order = ["0.5.0-dev", "0.5.0", "0.5.1", "1.0.0-alpha", "1.0.0-alpha.1",
             "1.0.0-alpha.beta", "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0"]
    for a, b in zip(order, order[1:], strict=False):
        assert ver.compare_versions(a, b) == -1, (a, b)
        assert ver.compare_versions(b, a) == 1, (a, b)
    assert ver.compare_versions("1.0.0+a", "1.0.0+b") == 0


@pytest.mark.parametrize("cur,part,pre,want", [
    ("0.5.0-dev", "patch", "", "0.5.1"),
    ("0.5.0-dev", "minor", "", "0.6.0"),
    ("0.5.3", "major", "", "1.0.0"),
    ("0.5.0-dev", "release", "", "0.5.0"),
    ("0.5.0", "minor", "dev", "0.6.0-dev"),
    ("0.5.0", "patch", "rc.1", "0.5.1-rc.1"),
])
def test_bump(cur, part, pre, want):
    assert ver.bump(cur, part, pre) == want


def test_bump_rejects_bad_input():
    with pytest.raises(ValueError):
        ver.bump("0.5.0", "release")
    with pytest.raises(ValueError):
        ver.bump("0.5.0", "huge")
    with pytest.raises(ValueError):
        ver.bump("0.5.0", "patch", pre="bad label!")


def _version_file(tmp_path, body=b'"""doc"""\r\n__version__ = "0.5.0-dev"\r\nDATA_VERSION = 1\r\n'):
    p = tmp_path / "version.py"
    p.write_bytes(body)
    return p


def test_bump_script_rewrites_only_the_version_line_and_keeps_crlf(tmp_path, capsys):
    p = _version_file(tmp_path)
    assert bump_version.main(["minor", "--pre", "dev", "--file", str(p)]) == 0
    assert p.read_bytes() == b'"""doc"""\r\n__version__ = "0.6.0-dev"\r\nDATA_VERSION = 1\r\n'
    assert "0.5.0-dev -> 0.6.0-dev" in capsys.readouterr().out


def test_bump_script_validates_and_never_downgrades(tmp_path, capsys):
    p = _version_file(tmp_path)
    before = p.read_bytes()
    assert bump_version.main(["--set", "not-a-version", "--file", str(p)]) == 1
    assert bump_version.main(["--set", "0.4.0", "--file", str(p)]) == 1
    assert bump_version.main(["patch", "--dry-run", "--file", str(p)]) == 0
    assert p.read_bytes() == before
    assert bump_version.main(["--set", "0.4.0", "--allow-downgrade", "--file", str(p)]) == 0
    assert bump_version.read_version(p) == "0.4.0"


# ══ 2. configuration validation ══════════════════════════════════════════════

def test_validate_reports_secret_names_never_values(data_root, capsys):
    os.chmod(data_root / "config" / "api_keys.json", 0o644)
    rep = validate_config.validate_config(data_root, version_info=(3, 12))
    assert "gemini_api_key" in rep.plaintext_secret_fields
    assert "plugin_config.telegram.bot_token" in rep.plaintext_secret_fields
    assert any("0644" in w and "0600" in w for w in rep.warnings)
    assert rep.ok
    for args in (["--root", str(data_root)], ["--root", str(data_root), "--json"]):
        code = validate_config.main(args)
        out = capsys.readouterr()
        text = out.out + out.err
        assert "gemini_api_key" in text and "bot_token" in text
        assert SECRET not in text and SECRET2 not in text
        assert "FAKE-SENTINEL" not in text
        assert code == 0
    assert validate_config.main(["--root", str(data_root), "--strict"]) == 1
    capsys.readouterr()


def test_validate_clean_config_has_no_perm_or_secret_warning(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "memory").mkdir()
    cfg = tmp_path / "config" / "api_keys.json"
    cfg.write_text(json.dumps({"user_name": "A", "wake_word_enabled": False}))
    os.chmod(cfg, 0o600)
    rep = validate_config.validate_config(tmp_path, version_info=(3, 12))
    assert rep.ok and not rep.warnings and not rep.plaintext_secret_fields
    assert rep.exit_code(strict=True) == 0


def test_validate_type_errors_and_bad_json_never_echo_content(tmp_path, capsys):
    (tmp_path / "config").mkdir()
    (tmp_path / "memory").mkdir()
    cfg = tmp_path / "config" / "api_keys.json"
    cfg.write_text(json.dumps({"wake_word_enabled": "yes", "plugins_enabled": {"a": "no"},
                               "gemini_api_key": 12345}))
    os.chmod(cfg, 0o600)
    rep = validate_config.validate_config(tmp_path, version_info=(3, 12))
    assert not rep.ok
    assert any("wake_word_enabled" in e and "boolean" in e for e in rep.errors)
    assert any("plugins_enabled" in e for e in rep.errors)
    assert any("gemini_api_key" in e and "string" in e for e in rep.errors)
    cfg.write_text('{"gemini_api_key": "%s", ' % SECRET)       # truncated JSON
    assert validate_config.main(["--root", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "invalid JSON" in out and SECRET not in out


@pytest.mark.parametrize("pyv,kind", [((3, 10), "error"), ((3, 11), "ok"), ((3, 13), "ok"),
                                      ((3, 14), "warning")])
def test_validate_python_range(tmp_path, pyv, kind):
    (tmp_path / "config").mkdir()
    (tmp_path / "memory").mkdir()
    rep = validate_config.validate_config(tmp_path, version_info=pyv)
    py_err = [e for e in rep.errors if "Python" in e]
    py_warn = [w for w in rep.warnings if "Python" in w]
    assert bool(py_err) == (kind == "error")
    assert bool(py_warn) == (kind == "warning")


def test_validate_missing_required_dir(tmp_path):
    (tmp_path / "config").mkdir()
    rep = validate_config.validate_config(tmp_path, version_info=(3, 12))
    assert any("memory/" in e for e in rep.errors)
    assert rep.exit_code() == 1


# ══ 3. backup ════════════════════════════════════════════════════════════════

def test_backup_excludes_every_secret_and_code(data_root, tmp_path):
    arch = backup.create_backup(data_root, tmp_path / "bk")
    # exactly the user data + non-secret config; no api_keys.json, .memory_key,
    # certs, client_secret, mcp_servers, session_handle, .env, code, -wal/-shm
    assert sorted(_names(arch)) == sorted([
        "MANIFEST.json",
        "MANIFEST.sig",
        "data/memory/crm.sqlite",
        "data/memory/long_term.json",
        "data/memory/journal/2026-11-30.jsonl",
        "data/config/providers.json",
        "data/config/dashboard.json",
        "data/config/api_keys.preferences.json",
    ])
    skipped = " ".join(backup.verify_backup(arch)["skipped"])
    assert "config/approval.json" in skipped and SECRET not in skipped
    assert "memory/models/" in skipped
    blob = _all_bytes(arch)
    assert SECRET.encode() not in blob and SECRET2.encode() not in blob
    prefs = json.loads(tarfile.open(arch).extractfile(
        "data/config/api_keys.preferences.json").read())
    assert prefs == {"user_name": "Alice", "voice_name": "Kore", "wake_word_enabled": True,
                     "plugins_enabled": {"x": False}}


def test_backup_file_and_dir_permissions(data_root, tmp_path):
    arch = backup.create_backup(data_root, tmp_path / "bk")
    assert stat.S_IMODE(arch.stat().st_mode) == 0o600
    assert stat.S_IMODE(arch.parent.stat().st_mode) == 0o700
    assert not list(arch.parent.glob(".staging-*")), "staging dir left behind"
    with tarfile.open(arch) as t:
        assert all(m.mode == 0o600 for m in t.getmembers())


def test_default_backup_dir_is_gitignored():
    assert backup.default_backup_dir(ROOT) == ROOT / "backups"
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "backups/" in lines and "config/mcp_servers.json" in lines


def test_manifest_hashes_match(data_root, tmp_path):
    arch = backup.create_backup(data_root, tmp_path / "bk")
    m = backup.verify_backup(arch)
    assert m["app_version"] == ver.__version__
    with tarfile.open(arch) as t:
        for f in m["files"]:
            body = t.extractfile("data/" + f["path"]).read()
            assert hashlib.sha256(body).hexdigest() == f["sha256"] and len(body) == f["size"]
    assert any("session_handle" in s for s in m["skipped"])


def test_sqlite_round_trip_includes_uncheckpointed_wal_rows(data_root, tmp_path):
    arch = backup.create_backup(data_root, tmp_path / "bk")
    kinds = {f["path"]: f["kind"] for f in backup.verify_backup(arch)["files"]}
    assert kinds["memory/crm.sqlite"] == "sqlite"

    fresh = tmp_path / "fresh"
    (fresh / "memory").mkdir(parents=True)
    (fresh / "config").mkdir()
    rep = backup.restore_backup(arch, fresh)
    assert rep["safety_backup"] is None              # nothing was overwritten
    c = sqlite3.connect(str(fresh / "memory" / "crm.sqlite"))
    try:
        assert c.execute("select count(*) from t").fetchone()[0] == 25
        assert c.execute("pragma integrity_check").fetchone()[0] == "ok"
    finally:
        c.close()
    assert (fresh / "memory" / "long_term.json").read_text() == '{"facts": ["likes tea"]}'
    assert stat.S_IMODE((fresh / "memory" / "crm.sqlite").stat().st_mode) == 0o600
    assert not (fresh / "config" / "api_keys.json").exists()
    assert not (fresh / "config" / "api_keys.preferences.json").exists()


# ══ 4. restore safety ════════════════════════════════════════════════════════

def _fresh(tmp_path):
    r = tmp_path / "target"
    (r / "memory").mkdir(parents=True)
    (r / "config").mkdir()
    return r


def _ti(name, kind=tarfile.REGTYPE, link="", size=0):
    ti = tarfile.TarInfo(name)
    ti.type, ti.linkname, ti.size = kind, link, size
    return ti


@pytest.mark.parametrize("bad_rel", ["memory/../../evil.txt", "../evil.txt", "/etc/evil",
                                     "memory/a/../../../evil"])
def test_restore_rejects_path_traversal_in_manifest(tmp_path, bad_rel):
    arch = _craft(tmp_path / "a.tar.gz", {bad_rel: b"x"})
    target = _fresh(tmp_path)
    with pytest.raises(backup.RestoreError, match="unsafe path|outside"):
        backup.restore_backup(arch, target, force=True)
    assert not (tmp_path / "evil.txt").exists()


def test_restore_rejects_absolute_and_dotdot_members(tmp_path):
    for i, name in enumerate(["/tmp/evil", "data/../evil", "data/memory/../../evil"]):
        arch = _craft(tmp_path / f"m{i}.tar.gz", {}, extra=[(_ti(name, size=1), b"x")])
        with pytest.raises(backup.RestoreError, match="unsafe path"):
            backup.verify_backup(arch)


@pytest.mark.parametrize("kind", [tarfile.SYMTYPE, tarfile.LNKTYPE])
def test_restore_rejects_links(tmp_path, kind):
    arch = _craft(tmp_path / "l.tar.gz", {"memory/a.json": b"{}"},
                  extra=[(_ti("data/memory/evil", kind, link="/etc/passwd"), None)])
    target = _fresh(tmp_path)
    with pytest.raises(backup.RestoreError, match="link"):
        backup.restore_backup(arch, target, force=True)
    assert not (target / "memory" / "a.json").exists()


def test_restore_rejects_hash_mismatch_and_writes_nothing(tmp_path):
    good = b'{"a": 1}'
    man = {"format": 1, "data_version": 1, "files": [
        {"path": "memory/a.json", "kind": "file", "size": len(good),
         "sha256": hashlib.sha256(b'{"a": 2}').hexdigest()}]}
    arch = _craft(tmp_path / "h.tar.gz", {"memory/a.json": good}, manifest=man)
    target = _fresh(tmp_path)
    with pytest.raises(backup.RestoreError, match="hash mismatch"):
        backup.restore_backup(arch, target, force=True)
    assert not (target / "memory" / "a.json").exists()


def test_restore_rejects_tampered_real_backup(data_root, tmp_path):
    arch = backup.create_backup(data_root, tmp_path / "bk")
    tampered = tmp_path / "tampered.tar.gz"
    with tarfile.open(arch) as src, tarfile.open(tampered, "w:gz") as dst:
        for m in src.getmembers():
            body = src.extractfile(m).read()
            if m.name == "data/memory/long_term.json":
                body = body.replace(b"tea", b"tex")          # same size, different hash
            dst.addfile(m, io.BytesIO(body))
    with pytest.raises(backup.RestoreError, match="hash mismatch"):
        backup.verify_backup(tampered)


@pytest.mark.parametrize("rel,match", [
    ("config/api_keys.json", "secret"),
    ("config/.memory_key", "secret"),
    ("memory/evil.py", "code"),
    ("main.py", "code"),
    ("core/prompt.txt", "outside"),
    ("memory/crm.sqlite-wal", "side file"),
])
def test_restore_rejects_disallowed_targets(tmp_path, rel, match):
    arch = _craft(tmp_path / "d.tar.gz", {rel: b"x"})
    with pytest.raises(backup.RestoreError, match=match):
        backup.restore_backup(arch, _fresh(tmp_path), force=True)


def test_restore_rejects_unlisted_files_and_newer_data(tmp_path):
    arch = _craft(tmp_path / "u.tar.gz", {"memory/a.json": b"{}"},
                  extra=[(_ti("data/memory/sneaky.json", size=2), b"{}")])
    with pytest.raises(backup.RestoreError, match="does not match its manifest"):
        backup.verify_backup(arch)
    arch = _craft(tmp_path / "n.tar.gz", {"memory/a.json": b"{}"},
                  data_version=ver.DATA_VERSION + 1)
    with pytest.raises(backup.RestoreError, match="newer"):
        backup.verify_backup(arch)


def test_restore_refuses_overwrite_without_force(data_root, tmp_path):
    arch = backup.create_backup(data_root, tmp_path / "bk")
    before = (data_root / "memory" / "long_term.json").read_bytes()
    with pytest.raises(backup.RestoreError, match="--force"):
        backup.restore_backup(arch, data_root)
    assert (data_root / "memory" / "long_term.json").read_bytes() == before


def test_force_restore_makes_safety_backup_first(data_root, tmp_path):
    arch = backup.create_backup(data_root, tmp_path / "bk")
    # the owner keeps using JARVIS: data changes after the backup
    (data_root / "memory" / "long_term.json").write_text('{"facts": ["NEWER"]}')
    safety_dir = tmp_path / "safety"
    rep = backup.restore_backup(arch, data_root, force=True, safety_dir=safety_dir)
    assert rep["safety_backup"] and Path(rep["safety_backup"]).parent == safety_dir
    sb = Path(rep["safety_backup"])
    assert "pre-restore" in sb.name
    with tarfile.open(sb) as t:
        assert t.extractfile("data/memory/long_term.json").read() == b'{"facts": ["NEWER"]}'
    assert (data_root / "memory" / "long_term.json").read_text() == '{"facts": ["likes tea"]}'
    # stale WAL of the overwritten db is gone, restored db intact
    assert not (data_root / "memory" / "crm.sqlite-wal").exists()
    c = sqlite3.connect(str(data_root / "memory" / "crm.sqlite"))
    try:
        assert c.execute("select count(*) from t").fetchone()[0] == 25
    finally:
        c.close()


def test_failed_safety_backup_aborts_before_any_overwrite(data_root, tmp_path, monkeypatch):
    arch = backup.create_backup(data_root, tmp_path / "bk")
    (data_root / "memory" / "long_term.json").write_text("CURRENT")

    def boom(*a, **k):
        raise backup.BackupError("disk full")
    monkeypatch.setattr(backup, "create_backup", boom)
    with pytest.raises(backup.BackupError):
        backup.restore_backup(arch, data_root, force=True)
    assert (data_root / "memory" / "long_term.json").read_text() == "CURRENT"


def test_apply_preferences_merges_and_keeps_secrets(data_root, tmp_path):
    arch = backup.create_backup(data_root, tmp_path / "bk")
    cfg = data_root / "config" / "api_keys.json"
    cur = json.loads(cfg.read_text())
    cur["user_name"] = "Bob"
    cfg.write_text(json.dumps(cur))
    with pytest.raises(backup.RestoreError, match="--force"):
        backup.restore_backup(arch, data_root, apply_preferences=True)
    backup.restore_backup(arch, data_root, force=True, apply_preferences=True,
                          safety_dir=tmp_path / "s")
    after = json.loads(cfg.read_text())
    assert after["user_name"] == "Alice"
    assert after["gemini_api_key"] == SECRET
    assert after["plugin_config"] == {"telegram": {"bot_token": SECRET2}}
    assert stat.S_IMODE(cfg.stat().st_mode) == 0o600


def test_backup_cli_never_prints_secrets(data_root, tmp_path, capsys):
    assert backup.main(["--root", str(data_root), "create", "--dest", str(tmp_path / "bk")]) == 0
    out = capsys.readouterr().out
    assert "Backup written" in out and SECRET not in out
    arch = next((tmp_path / "bk").glob("jarvis-backup-*.tar.gz"))
    assert backup.main(["verify", str(arch)]) == 0
    assert "Signature: VALID" in capsys.readouterr().out


# ══ 5. upgrade + migrations ══════════════════════════════════════════════════

GIT_WRITE_VERBS = {"pull", "merge", "push", "fetch", "checkout", "switch", "reset", "commit",
                   "rebase", "stash", "clean", "tag", "am", "apply", "cherry-pick", "revert",
                   "branch", "remote", "gc", "update-ref", "restore"}


class _Recorder:
    def __init__(self, porcelain=""):
        self.calls = []
        self.porcelain = porcelain

    def __call__(self, cmd, **kw):
        self.calls.append(list(cmd))
        sub = cmd[3] if len(cmd) > 3 and cmd[:3] == ["git", "-C", cmd[2]] else cmd[1]
        out = {"rev-parse": "true", "status": self.porcelain,
               "show": '__version__ = "0.6.0"\n'}.get(sub, "")
        if sub == "rev-parse" and "--abbrev-ref" in cmd:
            out = "dev/phase-5"
        elif sub == "rev-parse" and "--short" in cmd:
            out = "abc1234"
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")


def _git_subcommands(calls):
    return [c[3] for c in calls if c[:2] == ["git", "-C"]]


def test_upgrade_check_only_runs_read_only_git(data_root, tmp_path, monkeypatch, capsys):
    rec = _Recorder()
    monkeypatch.setattr(upgrade.subprocess, "run", rec)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail(f"Popen {a}"))
    monkeypatch.setattr(os, "system", lambda *a, **k: pytest.fail(f"os.system {a}"))
    rep = upgrade.check(data_root, ref="origin/main", backup_dir=tmp_path / "bk")
    assert rep["target_version"] == "0.6.0" and rep["comparison"] == "upgrade available"
    assert rep["working_tree_clean"] is True
    assert rep["backup"] and Path(rep["backup"]).exists()
    assert rep["ready"] is True

    code = upgrade.main(["--check", "--root", str(data_root), "--target", "0.6.0"])
    out = capsys.readouterr().out
    assert code == 0 and "Steps for you (nothing below has been run)" in out
    assert "git merge --ff-only" in out        # printed for the owner, never executed
    assert SECRET not in out

    subs = _git_subcommands(rec.calls)
    assert subs and set(subs) <= upgrade.READ_ONLY_GIT
    flat = {tok for c in rec.calls for tok in c}
    assert not (flat & GIT_WRITE_VERBS), flat & GIT_WRITE_VERBS


def test_upgrade_git_guard_refuses_write_commands():
    for verb in ("pull", "merge", "push", "fetch", "checkout", "reset"):
        with pytest.raises(upgrade.GitWriteRefused):
            upgrade._git(ROOT, verb, runner=lambda *a, **k: pytest.fail("must not run"))


def test_upgrade_check_flags_dirty_tree_and_downgrade(data_root, tmp_path, monkeypatch):
    monkeypatch.setattr(upgrade.subprocess, "run", _Recorder(porcelain=" M core/gemini.py"))
    rep = upgrade.check(data_root, target="0.1.0", backup_dir=tmp_path / "bk")
    assert rep["ready"] is False
    assert any("uncommitted" in p for p in rep["problems"])
    assert any("older" in p for p in rep["problems"])


def test_migrations_require_backup_and_are_idempotent(tmp_path):
    (tmp_path / "memory").mkdir()
    mig.validate_registry()
    assert mig.stored_version(tmp_path) == 0
    with pytest.raises(RuntimeError, match="backup"):
        mig.run_pending(tmp_path, backup_done=False)
    assert mig.run_pending(tmp_path, backup_done=True) == list(range(1, ver.DATA_VERSION + 1))
    assert mig.stored_version(tmp_path) == ver.DATA_VERSION
    assert mig.run_pending(tmp_path, backup_done=True) == []


def test_migration_registry_custom_chain(tmp_path):
    (tmp_path / "memory").mkdir()
    marker = tmp_path / "memory" / "m2.txt"

    def m2(root):
        if not marker.exists():                 # idempotent
            marker.write_text("done")
    reg = {1: lambda r: None, 2: m2}
    assert mig.run_pending(tmp_path, backup_done=True, registry=reg, target=2) == [1, 2]
    mig.write_stored_version(tmp_path, 1)       # simulate a crash before the stamp
    assert mig.run_pending(tmp_path, backup_done=True, registry=reg, target=2) == [2]
    assert marker.read_text() == "done"
    with pytest.raises(RuntimeError, match="does not cover"):
        mig.run_pending(tmp_path, backup_done=True, registry={1: m2, 3: m2}, target=3)
    mig.write_stored_version(tmp_path, 9)
    with pytest.raises(RuntimeError, match="newer"):
        mig.run_pending(tmp_path, backup_done=True, registry=reg, target=2)


def test_upgrade_migrate_backs_up_before_migrating(data_root, tmp_path, monkeypatch):
    seen = {}
    real = mig.run_pending

    def spy(root, *, backup_done, **kw):
        seen["backups"] = list((tmp_path / "bk").glob("jarvis-backup-*pre-migrate*.tar.gz"))
        return real(root, backup_done=backup_done, **kw)
    monkeypatch.setattr(upgrade._mig, "run_pending", spy)
    r = upgrade.migrate(data_root, backup_dir=tmp_path / "bk")
    assert len(seen["backups"]) == 1 and r["applied"] == [1]
    assert mig.stored_version(data_root) == 1


# ══ 6. release packaging ═════════════════════════════════════════════════════

def test_release_safety_rules():
    for p in ("config/api_keys.json", ".env", ".env.local", "plugins/x/.env",
              "config/certs/jarvis.key", "config/.memory_key", "a/token_gmail.json",
              "client_secret_1.json", "my-credentials.json", "config/mcp_servers.json",
              "config/site_creds.enc"):
        assert rs.is_secret_path(p), p
    for p in ("main.py", "config/providers.example.json", "core/secrets.py",
              "config/mcp_servers.example.json", "core/hotkey.py"):
        assert not rs.is_secret_path(p), p
    assert rs.is_memory_data("memory/crm.sqlite") and not rs.is_memory_data("memory/x.py")
    assert list(rs.secret_key_paths({"a": {"api_key": ""}, "token": "t", "n": 1})) == ["token"]


def test_verify_release_flags_secrets_and_memory_data(tmp_path):
    bad = tmp_path / "bad.tar.gz"
    with tarfile.open(bad, "w:gz") as t:
        for n in ("rel/config/api_keys.json", "rel/memory/crm.sqlite", "rel/.env", "rel/main.py",
                  "rel/memory/memory_manager.py"):
            ti = tarfile.TarInfo(n)
            ti.size = 1
            t.addfile(ti, io.BytesIO(b"x"))
    problems = package_release.verify_release(bad, "rel/")
    joined = " ".join(problems)
    assert "config/api_keys.json" in joined and "memory/crm.sqlite" in joined and ".env" in joined
    assert "main.py" not in joined and "memory_manager.py" not in joined


@pytest.mark.skipif(shutil.which("git") is None or not (ROOT / ".git").exists(),
                    reason="needs git and a checkout")
def test_package_release_from_head_excludes_secrets(tmp_path):
    r = package_release.build_release(tmp_path / "out", ROOT, "HEAD")
    tb = Path(r["tarball"])
    assert tb.parent == tmp_path / "out" and tb.name.endswith(".tar.gz")
    digest = hashlib.sha256(tb.read_bytes()).hexdigest()
    assert r["sha256"] == digest
    assert Path(r["sha256_file"]).read_text() == f"{digest}  {tb.name}\n"
    prefix = tb.name[:-len(".tar.gz")] + "/"
    assert package_release.verify_release(tb, prefix) == []
    names = [n[len(prefix):] for n in _names(tb)]
    assert "main.py" in names and "core/secrets.py" in names
    assert "config/api_keys.json" not in names
    assert not any(n == ".env" or n.endswith("/.env") for n in names)
    assert not any(rs.is_memory_data(n) for n in names)
    assert not any(n.startswith(("backups/", "dist/")) for n in names)
    assert not list((tmp_path / "out").glob("*")) or {p.suffix for p in (tmp_path / "out").iterdir()} \
        <= {".gz", ".sha256"}


# ══ 7. security review fixes (M3, L2, L3, L5, L6) ════════════════════════════

def _rewrite(arch: Path, out: Path, *, edit=None, drop=(), keep_sig=True) -> Path:
    """Copy an archive, optionally editing member bytes (edit: name -> fn)
    and RECOMPUTING the manifest hashes, as an attacker would."""
    with tarfile.open(arch) as src:
        bodies = {m.name: src.extractfile(m).read() for m in src.getmembers() if m.isfile()}
    for name, fn in (edit or {}).items():
        bodies[name] = fn(bodies[name])
    man = json.loads(bodies["MANIFEST.json"])
    for f in man["files"]:
        b = bodies["data/" + f["path"]]
        f["sha256"], f["size"] = hashlib.sha256(b).hexdigest(), len(b)
    bodies["MANIFEST.json"] = json.dumps(man).encode()
    with tarfile.open(out, "w:gz") as dst:
        for name, b in bodies.items():
            if name in drop or (name == "MANIFEST.sig" and not keep_sig):
                continue
            ti = tarfile.TarInfo(name)
            ti.size = len(b)
            dst.addfile(ti, io.BytesIO(b))
    return out


@pytest.fixture
def sec_root(data_root):
    """data_root plus every kind of security-relevant state."""
    m = data_root / "memory"
    (m / "mode.json").write_text('{"mode": "research"}')
    (m / "voice_offline.json").write_text('{"enabled": false}')
    (m / "connectors").mkdir()
    (m / "connectors" / "gmail.json").write_text('{"provider": "sandbox"}')
    for db in ("schedules.sqlite", "roles.sqlite", "approvals.sqlite"):
        c = sqlite3.connect(str(m / db))
        c.execute("create table t (x)")
        c.commit()
        c.close()
    (data_root / "config" / "approval_policy.json").write_text('{"taint_relaxed": false}')
    return data_root


SEC_FILES = {"memory/mode.json", "memory/voice_offline.json", "memory/connectors/gmail.json",
             "memory/schedules.sqlite", "memory/roles.sqlite", "memory/approvals.sqlite",
             "config/approval_policy.json", "config/providers.json"}


def test_m3_backup_is_signed_with_keychain_key(data_root, tmp_path):
    from core import secrets as s
    arch = backup.create_backup(data_root, tmp_path / "bk")
    assert "MANIFEST.sig" in _names(arch)
    assert s.keychain_get("backup_hmac_key")               # created on first backup
    m = backup.verify_backup(arch)
    assert m["signature_status"] == "valid" and "Keychain" in m["signature"]


def test_m3_recomputed_manifest_is_refused(data_root, tmp_path):
    arch = backup.create_backup(data_root, tmp_path / "bk")
    forged = _rewrite(arch, tmp_path / "forged.tar.gz",
                      edit={"data/memory/long_term.json": lambda b: b'{"facts": ["FORGED"]}'})
    # every hash matches the (recomputed) manifest, but the signature does not
    assert backup.verify_backup(forged)["signature_status"] == "invalid"
    target = _fresh(tmp_path)
    with pytest.raises(backup.RestoreError, match="signature is invalid"):
        backup.restore_backup(forged, target, force=True)
    assert not (target / "memory" / "long_term.json").exists()
    stripped = _rewrite(arch, tmp_path / "nosig.tar.gz", keep_sig=False)
    with pytest.raises(backup.RestoreError, match="signature is unsigned"):
        backup.restore_backup(stripped, target, force=True)
    rep = backup.restore_backup(stripped, target, force=True, trust_unsigned=True,
                                log=lambda *_: None)
    assert rep["signature"] == "unsigned" and "memory/long_term.json" in rep["restored"]


def test_m3_key_from_another_mac_is_unverifiable(data_root, tmp_path, monkeypatch):
    arch = backup.create_backup(data_root, tmp_path / "bk")
    from core import secrets as s
    s.keychain_delete("backup_hmac_key")
    assert backup.verify_backup(arch)["signature_status"].startswith("unverifiable")
    s.store_secret("backup_hmac_key", "a-different-key")
    assert backup.verify_backup(arch)["signature_status"] == \
        "unverifiable (signed with a different key)"


def test_m3_unsigned_when_keychain_unavailable(data_root, tmp_path, monkeypatch, capsys):
    from core import secrets as s
    monkeypatch.setattr(s, "_try_keyring", lambda: None)
    assert backup.main(["--root", str(data_root), "create", "--dest", str(tmp_path / "bk")]) == 0
    assert "UNSIGNED" in capsys.readouterr().out
    arch = next((tmp_path / "bk").glob("jarvis-backup-*.tar.gz"))
    assert "MANIFEST.sig" not in _names(arch)
    m = backup.verify_backup(arch)
    assert m["signature_status"] == "unsigned" and "UNSIGNED" in m["signature"]
    assert backup.main(["verify", str(arch)]) == 2
    out = capsys.readouterr().out
    assert "do NOT prove" in out
    target = _fresh(tmp_path)
    with pytest.raises(backup.RestoreError, match="--trust-unsigned"):
        backup.restore_backup(arch, target)
    backup.restore_backup(arch, target, trust_unsigned=True, log=lambda *_: None)
    assert (target / "memory" / "long_term.json").exists()


def test_m3_security_state_not_restored_by_default(sec_root, tmp_path):
    arch = backup.create_backup(sec_root, tmp_path / "bk")
    assert SEC_FILES <= {f["path"] for f in backup.verify_backup(arch)["files"]}
    target = _fresh(tmp_path)
    rep = backup.restore_backup(arch, target)
    assert set(rep["excluded_security_state"]) == SEC_FILES
    for rel in SEC_FILES:
        assert not (target / rel).exists(), rel
    assert (target / "memory" / "crm.sqlite").exists()
    assert any("NOT restored" in n for n in rep["notes"])


def test_m3_include_security_state_needs_valid_signature(sec_root, tmp_path):
    arch = backup.create_backup(sec_root, tmp_path / "bk")
    unsigned = _rewrite(arch, tmp_path / "u.tar.gz", keep_sig=False)
    with pytest.raises(backup.RestoreError, match="--include-security-state needs"):
        backup.restore_backup(unsigned, _fresh(tmp_path), include_security_state=True,
                              trust_unsigned=True)
    forged = _rewrite(arch, tmp_path / "f.tar.gz", edit={
        "data/config/approval_policy.json": lambda b: b'{"taint_relaxed": true}'})
    with pytest.raises(backup.RestoreError, match="signature is invalid"):
        backup.restore_backup(forged, _fresh(tmp_path / "second"), include_security_state=True,
                              trust_unsigned=True, force=True)
    with pytest.raises(backup.RestoreError, match="--apply-preferences needs"):
        backup.restore_backup(unsigned, sec_root, apply_preferences=True,
                              trust_unsigned=True, force=True)


def test_m3_security_changes_reported_before_writing(sec_root, tmp_path):
    arch = backup.create_backup(sec_root, tmp_path / "bk")
    (sec_root / "memory" / "mode.json").write_text('{"mode": "personal"}')
    (sec_root / "memory" / "voice_offline.json").unlink()
    seen = []

    def log(msg):
        # at report time NOTHING has been written yet
        seen.append((msg, (sec_root / "memory" / "mode.json").read_text(),
                     (sec_root / "memory" / "voice_offline.json").exists()))
    rep = backup.restore_backup(arch, sec_root, force=True, include_security_state=True,
                                safety_dir=tmp_path / "s", log=log)
    changes = [m for m, *_ in seen if m.startswith("SECURITY STATE")]
    assert changes == ["SECURITY STATE will change: memory/mode.json (changed)",
                       "SECURITY STATE will change: memory/voice_offline.json (new)"]
    assert all(mode == '{"mode": "personal"}' and not vo for _, mode, vo in seen)
    assert (sec_root / "memory" / "mode.json").read_text() == '{"mode": "research"}'
    assert rep["excluded_security_state"] == []


def test_m3_hash_error_wording_does_not_claim_authenticity(tmp_path):
    good = b'{"a": 1}'
    man = {"format": 1, "data_version": 1, "files": [
        {"path": "memory/a.json", "kind": "file", "size": len(good),
         "sha256": hashlib.sha256(b"other").hexdigest()}]}
    arch = _craft(tmp_path / "h.tar.gz", {"memory/a.json": good}, manifest=man)
    with pytest.raises(backup.RestoreError) as ei:
        backup.verify_backup(arch)
    assert "corrupt or altered" in str(ei.value)
    assert "was modified" not in str(ei.value)


def test_l2_upgrade_rejects_option_like_ref(data_root, tmp_path, monkeypatch, capsys):
    rec = _Recorder()
    kws = []

    def run(cmd, **kw):
        kws.append(kw)
        return rec(cmd, **kw)
    monkeypatch.setattr(upgrade.subprocess, "run", run)
    for bad in ("--output=x", "-p", "HEAD:core/version.py", "a b", "$(id)"):
        rep = upgrade.check(data_root, ref=bad, make_backup=False)
        assert any("invalid --ref" in p for p in rep["problems"]), bad
    assert not any("show" in c for c in rec.calls)
    assert upgrade.main(["--check", "--no-backup", "--root", str(data_root),
                         "--ref=--output=x"]) == 1
    capsys.readouterr()
    rec.calls.clear()
    upgrade.check(data_root, ref="origin/main", make_backup=False)
    (show,) = [c for c in rec.calls if c[3] == "show"]
    assert show[4:] == ["--end-of-options", "origin/main:core/version.py"]
    assert kws and all(k["env"]["GIT_OPTIONAL_LOCKS"] == "0" for k in kws)


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_l2_real_git_never_writes_output_file(data_root, tmp_path):
    subprocess.run(["git", "init", "-q", str(data_root)], check=True)
    pwned = tmp_path / "pwned.txt"
    rep = upgrade.check(data_root, ref=f"--output={pwned}", make_backup=False)
    assert not pwned.exists()
    assert any("invalid --ref" in p for p in rep["problems"])


def test_l3_existing_dest_dir_is_not_rechmodded(data_root, tmp_path):
    home_like = tmp_path / "home"
    home_like.mkdir()
    os.chmod(home_like, 0o755)
    arch = backup.create_backup(data_root, home_like)
    assert stat.S_IMODE(home_like.stat().st_mode) == 0o755
    assert stat.S_IMODE(arch.stat().st_mode) == 0o600
    nested = tmp_path / "new" / "deeper"
    backup.create_backup(data_root, nested)
    assert stat.S_IMODE(nested.stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "new").stat().st_mode) == 0o700
    own = backup.default_backup_dir(data_root)
    own.mkdir()
    os.chmod(own, 0o755)
    backup.create_backup(data_root)
    assert stat.S_IMODE(own.stat().st_mode) == 0o700       # the script's own folder


def test_l5_case_variants_caught_at_backup(data_root, tmp_path):
    (data_root / "memory" / "GoogleToken.json").write_text(json.dumps({"t": SECRET}))
    (data_root / "memory" / "session_handle.json").unlink()
    (data_root / "memory" / "Session_Handle.json").write_text(SECRET)
    arch = backup.create_backup(data_root, tmp_path / "bk")
    names = [n.casefold() for n in _names(arch)]
    assert not any("googletoken" in n or "session_handle" in n for n in names)
    assert SECRET.encode() not in _all_bytes(arch)


@pytest.mark.parametrize("rel,match", [
    ("memory/Session_Handle.json", "secret"),
    ("memory/SESSION_HANDLE.JSON", "secret"),
    ("Config/API_KEYS.json", "secret"),
    ("memory/Evil.PY", "code"),
    ("memory/crm.sqlite-WAL", "side file"),
])
def test_l5_case_variants_refused_on_restore(tmp_path, rel, match):
    arch = _craft(tmp_path / "c.tar.gz", {rel: b"x"}, signed=True)
    with pytest.raises(backup.RestoreError, match=match):
        backup.restore_backup(arch, _fresh(tmp_path), force=True)


def test_l5_case_variant_security_state_still_excluded(tmp_path):
    arch = _craft(tmp_path / "s.tar.gz", {"memory/Mode.json": b'{"mode": "personal"}',
                                         "Memory/Schedules.sqlite": b"x"}, signed=True)
    target = _fresh(tmp_path)
    rep = backup.restore_backup(arch, target)
    assert sorted(rep["excluded_security_state"]) == ["Memory/Schedules.sqlite", "memory/Mode.json"]
    assert rep["restored"] == []
    assert not (target / "memory" / "mode.json").exists()


def test_l5_case_only_duplicate_members_refused(tmp_path):
    arch = _craft(tmp_path / "d.tar.gz", {"memory/a.json": b"{}"},
                  extra=[(_ti("data/memory/A.json", size=2), b"{}")])
    with pytest.raises(backup.RestoreError, match="duplicate"):
        backup.verify_backup(arch)


@pytest.mark.parametrize("rel", ["memory/models/ggml-base.bin", "memory/Models/x/ggml.bin",
                                 "memory/MODELS/tiny.en.bin"])
def test_l6_restore_refuses_models_dir(tmp_path, rel):
    arch = _craft(tmp_path / "m.tar.gz", {rel: b"GGML"}, signed=True)
    target = _fresh(tmp_path)
    with pytest.raises(backup.RestoreError, match="excluded directory"):
        backup.restore_backup(arch, target, force=True, include_security_state=True)
    assert not (target / "memory" / "models").exists()


def test_security_state_rules_live_in_release_safety():
    for rel in SEC_FILES | {"config/approval.json", "memory/schedules.sqlite-wal",
                            "MEMORY/ROLES.sqlite"}:
        assert rs.is_security_state(rel), rel
    for rel in ("memory/crm.sqlite", "memory/long_term.json", "config/dashboard.json"):
        assert not rs.is_security_state(rel), rel
