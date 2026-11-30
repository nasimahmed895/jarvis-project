#!/usr/bin/env python3
"""Back up and restore JARVIS user data (memory/ + non-secret config).

    python3 scripts/backup.py create                     # -> backups/jarvis-backup-<UTC>.tar.gz
    python3 scripts/backup.py create --dest ~/JarvisBackups
    python3 scripts/backup.py list
    python3 scripts/backup.py verify  backups/jarvis-backup-....tar.gz
    python3 scripts/backup.py restore backups/jarvis-backup-....tar.gz [--force] [--apply-preferences]
                                     [--trust-unsigned] [--include-security-state]

Quit JARVIS before restoring.

What a backup contains
  * every data file under memory/ (SQLite stores are copied with the sqlite3
    online-backup API, so a database that is open/being written is captured
    consistently - never a raw copy of a half-written file + its WAL);
  * non-secret owner settings: config/providers.json, approval.json,
    approval_policy.json, dashboard.json, resume.json (each scanned; one with
    a secret-looking field is skipped);
  * a PREFERENCES-ONLY snapshot of config/api_keys.json (allow-listed,
    non-secret fields: names, voice, toggles, devices...).
What it never contains
  * config/api_keys.json itself, config/.memory_key, config/certs/,
    config/whatsapp_web/, config/mcp_servers.json, config/site_creds.enc,
    OAuth token / client-secret
    / credentials files, .env files, the Gemini session handle, source code.
  * Keys stored in the macOS Keychain are not touched (they stay in the
    Keychain). NOTE: memory/long_term.json is encrypted with a key held in the
    Keychain (or config/.memory_key) - restoring on a different Mac needs that
    key too.

Every archive carries MANIFEST.json (app version, data version, sha256 + size
per file) and, when a keychain is reachable, MANIFEST.sig: an HMAC-SHA256 of
the manifest with a random key kept in the macOS Keychain ("backup_hmac_key",
created on the first backup). The hashes only detect corruption - anyone can
recompute them - so AUTHENTICITY rests on the signature alone:
  * unsigned / invalid / unverifiable archives are refused unless
    --trust-unsigned;
  * security-relevant state (core.release_safety.SECURITY_STATE_GLOBS:
    approval policy, providers, schedules, roles, mode, approval records,
    connectors, offline voice) is NEVER restored by default; it needs
    --include-security-state AND a valid signature, and each such file that
    would change is printed before anything is written.
Restore checks every hash BEFORE writing anything, refuses absolute paths,
'..', links/devices, unexpected files, code files and the excluded
directories (all path rules are case-insensitive, like APFS), refuses to
overwrite existing data without --force, and always writes a "pre-restore"
safety backup before it overwrites anything.
Archives are created 0600; backups/ is 0700 and gitignored. A --dest folder
you name is only made 0700 if this script creates it.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import io
import json
import os
import secrets as _pysecrets
import shutil
import sqlite3
import stat
import sys
import tarfile
import tempfile
import time
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import migrations as _mig  # noqa: E402
from core import release_safety as _rs  # noqa: E402
from core import version as _v  # noqa: E402

MANIFEST_NAME = "MANIFEST.json"
DATA_PREFIX = "data/"
FORMAT = 1
PREFS_REL = "config/api_keys.preferences.json"      # archive-only, never a real file
#: Owner settings that hold no secrets (each is still scanned; a file with a
#: secret-looking field is skipped, never archived).
CONFIG_FILES = ("config/providers.json", "config/approval.json", "config/approval_policy.json",
                "config/dashboard.json", "config/resume.json")
#: Non-secret fields of config/api_keys.json kept in the preferences snapshot.
PREF_KEYS = ("assistant_name", "user_name", "voice_name", "wake_word_enabled",
             "push_to_talk_enabled", "hud_style", "thinking_enabled", "turn_tuning",
             "proactive_audio", "media_resolution", "morning_brief_enabled",
             "input_device", "output_device", "plugins_enabled")
#: memory/ files that are never backed up (ephemeral session credentials).
MEMORY_EXCLUDE = {"memory/session_handle.json"}
#: memory/ sub-directories never backed up: re-downloadable offline voice
#: models (large binaries, not personal data).
MEMORY_EXCLUDE_DIRS = {"memory/models"}
_SIDE_SUFFIXES = ("-wal", "-shm", "-journal")
_SQLITE_MAGIC = b"SQLite format 3\x00"
MAX_MEMBERS = 100_000
MAX_TOTAL_BYTES = 8 * 1024 ** 3
MAX_MANIFEST_BYTES = 16 * 1024 ** 2


class BackupError(Exception):
    pass


class RestoreError(Exception):
    pass


# ── helpers ──────────────────────────────────────────────────────────────────

def default_backup_dir(root: Path) -> Path:
    return Path(root) / "backups"


def _ensure_private_dir(d: Path, *, owned: bool = False) -> Path:
    """Create `d` (and missing parents) 0700. Only directories THIS call
    created are chmod'ed - plus `d` itself when `owned` (the script's own
    backups/ folder). A user-named existing directory such as `--dest ~` is
    never re-permissioned (the archives inside are 0600 regardless)."""
    created = []
    p = Path(d)
    while not (p.exists() or p.is_symlink()) and p != p.parent:
        created.append(p)
        p = p.parent
    Path(d).mkdir(parents=True, exist_ok=True)
    targets = list(created)
    if owned and Path(d) not in targets and not Path(d).is_symlink():
        targets.append(Path(d))
    if os.name == "posix":
        for t in targets:
            try:
                os.chmod(t, 0o700)
            except OSError:
                pass
    return Path(d)


# ── manifest signing (HMAC-SHA256, key in the macOS Keychain) ────────────────

HMAC_KEY_NAME = "backup_hmac_key"
SIG_NAME = "MANIFEST.sig"
SIG_VALID = "valid"


def _hmac_key(create: bool) -> bytes | None:
    """The backup signing key from the OS keychain (never from a file).
    With `create`, a new random key is stored on first use. None when no
    keychain is reachable - backups are then UNSIGNED and say so."""
    try:
        from core import secrets as _sec
    except Exception:
        return None
    k = _sec.keychain_get(HMAC_KEY_NAME)
    if k:
        return k.encode("utf-8")
    if not create:
        return None
    new = _pysecrets.token_hex(32)
    if _sec.store_secret(HMAC_KEY_NAME, new) == "keychain":
        return new.encode("utf-8")
    return None


def _key_id(key: bytes) -> str:
    return hashlib.sha256(b"jarvis-backup-key-id:" + key).hexdigest()[:16]


def _signature_bytes(manifest_bytes: bytes, key: bytes) -> bytes:
    mac = hmac.new(key, manifest_bytes, hashlib.sha256).hexdigest()
    return json.dumps({"alg": "HMAC-SHA256", "key_id": _key_id(key), "mac": mac}).encode("utf-8")


def _signature_status(manifest_bytes: bytes, sig_bytes: bytes | None) -> str:
    """'valid' | 'unsigned' | 'invalid' | 'unverifiable (...)'. Only 'valid'
    proves the manifest (and through its hashes, every file) was written by
    a backup made with THIS Mac's keychain key."""
    if sig_bytes is None:
        return "unsigned"
    try:
        sig = json.loads(sig_bytes.decode("utf-8"))
        mac, kid = str(sig["mac"]), str(sig["key_id"])
        if sig.get("alg") != "HMAC-SHA256":
            return "invalid"
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        return "invalid"
    key = _hmac_key(create=False)
    if key is None:
        return "unverifiable (no signing key in this Mac's keychain)"
    want = hmac.new(key, manifest_bytes, hashlib.sha256).hexdigest()
    if hmac.compare_digest(mac, want):
        return SIG_VALID
    if kid != _key_id(key):
        return "unverifiable (signed with a different key)"
    return "invalid"


def _sha256_file(p: Path) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
            n += len(chunk)
    return h.hexdigest(), n


def _is_sqlite(p: Path) -> bool:
    try:
        with open(p, "rb") as fh:
            return fh.read(16) == _SQLITE_MAGIC
    except OSError:
        return False


def _sqlite_copy(src: Path, dst: Path) -> str:
    """Consistent copy via the online-backup API. Returns quick_check result."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    s = None
    try:
        s = sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)
        s.execute("select count(*) from sqlite_master").fetchone()
    except sqlite3.Error:
        if s is not None:
            s.close()
        s = sqlite3.connect(str(src), timeout=15)      # e.g. WAL db without a -shm yet
    try:
        d = sqlite3.connect(str(dst))
        try:
            s.backup(d)
            res = d.execute("pragma quick_check").fetchone()[0]
        finally:
            d.close()
    finally:
        s.close()
    return str(res)


def _walk_memory(root: Path, skipped: list[str]):
    mem = root / "memory"
    if not mem.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(mem, followlinks=False):
        dp = Path(dirpath)
        keep = []
        for d in dirnames:
            rel = (dp / d).relative_to(root).as_posix()
            if d == "__pycache__":
                continue
            if _rs.norm_path(rel) in MEMORY_EXCLUDE_DIRS:
                skipped.append(f"{rel}/ (re-downloadable models)")
                continue
            if (dp / d).is_symlink():
                skipped.append(f"{rel} (symlink)")
                continue
            keep.append(d)
        dirnames[:] = sorted(keep)
        for f in sorted(filenames):
            p = dp / f
            rel = p.relative_to(root).as_posix()
            if _rs.is_code_path(rel):
                continue
            if _rs.norm_path(rel).endswith(_SIDE_SUFFIXES):
                continue                     # folded in by the sqlite backup API
            if p.is_symlink() or not stat.S_ISREG(os.lstat(p).st_mode):
                skipped.append(f"{rel} (not a regular file)")
                continue
            if _rs.norm_path(rel) in MEMORY_EXCLUDE or _rs.is_secret_path(rel):
                skipped.append(f"{rel} (secret/ephemeral)")
                continue
            yield rel, p


def _config_is_secret_free(p: Path) -> bool:
    try:
        data = json.loads(p.read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        return False
    return not any(True for _ in _rs.secret_key_paths(data))


def _preferences_snapshot(root: Path, skipped: list[str]) -> bytes | None:
    cfg = root / "config" / "api_keys.json"
    if not cfg.exists() or cfg.is_symlink():
        return None
    try:
        data = json.loads(cfg.read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        skipped.append("config/api_keys.json preferences (unreadable JSON)")
        return None
    if not isinstance(data, dict):
        return None
    prefs = {k: data[k] for k in PREF_KEYS if k in data}
    if isinstance(prefs.get("plugins_enabled"), dict):
        prefs["plugins_enabled"] = {str(k): v for k, v in prefs["plugins_enabled"].items()
                                    if isinstance(v, bool)}
    # defence in depth: an allow-listed field must never carry a secret
    for path in list(_rs.secret_key_paths(prefs)):
        prefs.pop(path.split(".")[0].split("[")[0], None)
    return json.dumps(prefs, indent=2, sort_keys=True).encode("utf-8")


def _new_archive_path(dest: Path, label: str) -> tuple[Path, int]:
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    tag = f"-{label}" if label else ""
    for i in range(1000):
        suffix = f"-{i}" if i else ""
        p = dest / f"jarvis-backup-{stamp}{tag}{suffix}.tar.gz"
        try:
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            return p, fd
        except FileExistsError:
            continue
    raise BackupError("could not allocate a unique backup file name")


def _tarinfo(name: str, size: int, mtime: float) -> tarfile.TarInfo:
    ti = tarfile.TarInfo(name)
    ti.size, ti.mode, ti.mtime = size, 0o600, int(mtime)
    ti.uid = ti.gid = 0
    ti.uname = ti.gname = ""
    return ti


# ── create ───────────────────────────────────────────────────────────────────

def create_backup(root: Path | str | None = None, dest_dir: Path | str | None = None,
                  label: str = "") -> Path:
    """Write a backup archive and return its path."""
    root = Path(root) if root is not None else ROOT
    dest = _ensure_private_dir(Path(dest_dir) if dest_dir else default_backup_dir(root),
                               owned=not dest_dir)
    staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=str(dest)))
    skipped: list[str] = []
    entries: list[dict] = []
    try:
        for rel, src in _walk_memory(root, skipped):
            dst = staging / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            kind = "file"
            if _is_sqlite(src):
                kind = "sqlite"
                try:
                    check = _sqlite_copy(src, dst)
                except sqlite3.Error as e:
                    raise BackupError(f"could not back up {rel}: {type(e).__name__}: {e}") from e
                if check != "ok":
                    skipped.append(f"{rel} (WARNING: quick_check reported problems; copied anyway)")
            else:
                shutil.copyfile(src, dst)
            entries.append({"path": rel, "kind": kind, "staged": dst})
        for rel in CONFIG_FILES:
            src = root / rel
            if src.is_file() and not src.is_symlink():
                if not _config_is_secret_free(src):
                    skipped.append(f"{rel} (contains secret-looking fields or is not valid JSON)")
                    continue
                dst = staging / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
                entries.append({"path": rel, "kind": "file", "staged": dst})
        prefs = _preferences_snapshot(root, skipped)
        if prefs is not None:
            dst = staging / PREFS_REL
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(prefs)
            entries.append({"path": PREFS_REL, "kind": "preferences", "staged": dst})

        files = []
        for e in entries:
            digest, size = _sha256_file(e["staged"])
            files.append({"path": e["path"], "kind": e["kind"], "sha256": digest, "size": size})
        now = time.time()
        manifest = {
            "format": FORMAT, "app": "jarvis",
            "app_version": _v.__version__,
            "data_version": _mig.stored_version(root),
            "code_data_version": _v.DATA_VERSION,
            "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
            "label": label, "files": files, "skipped": skipped,
            "excluded_by_policy": ["config/api_keys.json", "config/.memory_key",
                                   "config/certs/", "config/whatsapp_web/",
                                   "config/mcp_servers.json", "config/site_creds.enc",
                                   "memory/session_handle.json",
                                   "token/credential/client-secret/.env files"],
        }
        key = _hmac_key(create=True)
        manifest["signature"] = ("HMAC-SHA256, key in the macOS Keychain" if key else
                                 "NONE: no keychain reachable, this backup is UNSIGNED")
        mbytes = json.dumps(manifest, indent=2).encode("utf-8")
        sig = _signature_bytes(mbytes, key) if key else None
        path, fd = _new_archive_path(dest, label)
        try:
            with os.fdopen(fd, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz") as tar:
                tar.addfile(_tarinfo(MANIFEST_NAME, len(mbytes), now), io.BytesIO(mbytes))
                if sig is not None:
                    tar.addfile(_tarinfo(SIG_NAME, len(sig), now), io.BytesIO(sig))
                for e, f in zip(entries, files, strict=True):
                    with open(e["staged"], "rb") as fh:
                        tar.addfile(_tarinfo(DATA_PREFIX + e["path"], f["size"], now), fh)
        except BaseException:
            try:
                os.unlink(path)
            except OSError:
                pass
            raise
        if os.name == "posix":
            os.chmod(path, 0o600)
        return path
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def list_backups(root: Path | str | None = None, dest_dir: Path | str | None = None) -> list[Path]:
    root = Path(root) if root is not None else ROOT
    d = Path(dest_dir) if dest_dir else default_backup_dir(root)
    return sorted(d.glob("jarvis-backup-*.tar.gz")) if d.is_dir() else []




# ── verify / restore ─────────────────────────────────────────────────────────

def _check_member_name(name: str) -> str:
    if not name or name.startswith(("/", "\\")) or "\\" in name or "\x00" in name:
        raise RestoreError(f"unsafe path in archive: {name!r}")
    p = PurePosixPath(name)
    if p.is_absolute() or any(part in ("..", "") for part in p.parts) or ":" in p.parts[0]:
        raise RestoreError(f"unsafe path in archive: {name!r}")
    return p.as_posix()


def _check_target_rel(rel: str) -> None:
    """Every rule compares CASEFOLDED paths (APFS is case-insensitive)."""
    _check_member_name(rel)
    n = _rs.norm_path(rel)
    if n != PREFS_REL and (_rs.is_secret_path(rel) or n in MEMORY_EXCLUDE):
        raise RestoreError(f"archive contains a secret file, refusing: {rel!r}")
    if _rs.is_code_path(rel):
        raise RestoreError(f"archive contains a code file, refusing: {rel!r}")
    if any(n == d or n.startswith(d + "/") for d in MEMORY_EXCLUDE_DIRS):
        raise RestoreError(f"archive writes into an excluded directory, refusing: {rel!r}")
    allowed = n.startswith("memory/") or n in CONFIG_FILES or n == PREFS_REL
    if not allowed:
        raise RestoreError(f"archive tries to write outside memory/ and the allowed config files: {rel!r}")
    if n.endswith(_SIDE_SUFFIXES):
        raise RestoreError(f"archive contains a SQLite side file, refusing: {rel!r}")


def _read_and_check(archive: Path, staging: Path | None) -> tuple[dict, str]:
    """Validate the archive. With `staging`, also extract every file there
    (hash-checked against the manifest). Returns (manifest, signature status)."""
    if not archive.is_file():
        raise RestoreError(f"no such backup: {archive}")
    try:
        tar = tarfile.open(archive, "r:gz")
    except (tarfile.TarError, OSError) as e:
        raise RestoreError(f"not a readable .tar.gz backup ({type(e).__name__})") from e
    with tar:
        members = tar.getmembers()
        if len(members) > MAX_MEMBERS:
            raise RestoreError("archive has too many members")
        seen: dict[str, tarfile.TarInfo] = {}
        folded: set[str] = set()
        total = 0
        for m in members:
            name = _check_member_name(m.name)
            if m.issym() or m.islnk():
                raise RestoreError(f"archive contains a link, refusing: {name!r}")
            if not (m.isfile() or m.isdir()):
                raise RestoreError(f"archive contains a special file, refusing: {name!r}")
            if name in seen or name.casefold() in folded:
                raise RestoreError(f"archive contains a duplicate entry: {name!r}")
            seen[name] = m
            folded.add(name.casefold())
            total += max(m.size, 0)
            if total > MAX_TOTAL_BYTES:
                raise RestoreError("archive is larger than the restore limit")
        mm = seen.get(MANIFEST_NAME)
        if mm is None or not mm.isfile() or mm.size > MAX_MANIFEST_BYTES:
            raise RestoreError("archive has no valid MANIFEST.json")
        mbytes = tar.extractfile(mm).read()
        sm = seen.get(SIG_NAME)
        sig_bytes = None
        if sm is not None:
            if not sm.isfile() or sm.size > 4096:
                raise RestoreError("archive has a malformed MANIFEST.sig")
            sig_bytes = tar.extractfile(sm).read()
        sig_status = _signature_status(mbytes, sig_bytes)
        try:
            manifest = json.loads(mbytes.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as e:
            raise RestoreError("MANIFEST.json is not valid JSON") from e
        if not isinstance(manifest, dict) or manifest.get("format") != FORMAT \
                or not isinstance(manifest.get("files"), list):
            raise RestoreError("MANIFEST.json has an unsupported format")
        dv = manifest.get("data_version", 0)
        if not isinstance(dv, int) or dv > _v.DATA_VERSION:
            raise RestoreError(f"backup data version {dv!r} is newer than this code "
                               f"({_v.DATA_VERSION}); upgrade JARVIS first")
        listed: dict[str, dict] = {}
        for f in manifest["files"]:
            if not isinstance(f, dict) or not isinstance(f.get("path"), str) \
                    or not isinstance(f.get("sha256"), str) or not isinstance(f.get("size"), int):
                raise RestoreError("MANIFEST.json has a malformed file entry")
            _check_target_rel(f["path"])
            if f["path"] in listed:
                raise RestoreError(f"MANIFEST.json lists {f['path']!r} twice")
            listed[f["path"]] = f
        data_files = {n[len(DATA_PREFIX):]: m for n, m in seen.items()
                      if n.startswith(DATA_PREFIX) and m.isfile()}
        stray = [n for n, m in seen.items() if m.isfile() and n not in (MANIFEST_NAME, SIG_NAME)
                 and not n.startswith(DATA_PREFIX)]
        if stray or set(data_files) != set(listed):
            extra = sorted(set(data_files) - set(listed)) + stray
            missing = sorted(set(listed) - set(data_files))
            raise RestoreError(f"archive does not match its manifest "
                               f"(unlisted: {extra[:5]}, missing: {missing[:5]})")
        for rel, f in listed.items():
            m = data_files[rel]
            if m.size != f["size"]:
                raise RestoreError(f"size of {rel} does not match the manifest (corrupt or altered)")
            src = tar.extractfile(m)
            h = hashlib.sha256()
            out = None
            if staging is not None:
                dst = staging / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                out = open(dst, "wb")
            try:
                for chunk in iter(lambda s=src: s.read(1 << 20), b""):
                    h.update(chunk)
                    if out:
                        out.write(chunk)
            finally:
                if out:
                    out.close()
            if h.hexdigest() != f["sha256"]:
                # A matching hash would NOT prove authenticity (anyone can
                # recompute the manifest); only a valid signature does.
                raise RestoreError(f"hash mismatch for {rel}: content does not match the "
                                   "manifest (corrupt or altered)")
    return manifest, sig_status


def verify_backup(archive: Path | str) -> dict:
    """Check structure and that every file matches the manifest hashes,
    without writing anything. The returned manifest carries
    `signature_status`; only "valid" means the archive is authentic."""
    manifest, sig = _read_and_check(Path(archive), None)
    manifest["signature_status"] = sig
    return manifest


def _inside(path: Path, base: Path) -> bool:
    """True when `path` (or, if it does not exist yet, its deepest existing
    ancestor) resolves inside `base` - i.e. no symlinked directory on the
    way redirects the write elsewhere."""
    p = path
    while not (p.exists() or p.is_symlink()) and p != p.parent:
        p = p.parent
    try:
        p.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


def restore_backup(archive: Path | str, root: Path | str | None = None, *, force: bool = False,
                   apply_preferences: bool = False, safety_dir: Path | str | None = None,
                   trust_unsigned: bool = False, include_security_state: bool = False,
                   log=print) -> dict:
    """Restore `archive` into `root`.

    Authenticity: the manifest must carry a VALID HMAC signature made with
    this Mac's keychain key. Unsigned / invalid / unverifiable archives are
    refused unless `trust_unsigned`.
    Security-relevant state (core.release_safety.SECURITY_STATE_GLOBS:
    approval policy, providers, schedules, roles, mode, approvals,
    connectors, offline voice) is NEVER restored by default; it needs
    `include_security_state` AND a valid signature, and every such file that
    would change is reported through `log` before anything is written.
    """
    root = Path(root) if root is not None else ROOT
    archive = Path(archive)
    work = _ensure_private_dir(default_backup_dir(root), owned=True)
    staging = Path(tempfile.mkdtemp(prefix=".restore-", dir=str(work)))
    try:
        manifest, sig = _read_and_check(archive, staging)
        if sig != SIG_VALID:
            if include_security_state:
                raise RestoreError(f"backup signature is {sig}: --include-security-state needs a "
                                   "validly signed backup made on this Mac")
            if apply_preferences:
                raise RestoreError(f"backup signature is {sig}: --apply-preferences needs a "
                                   "validly signed backup made on this Mac")
            if not trust_unsigned:
                raise RestoreError(f"backup signature is {sig}: its contents cannot be shown to "
                                   "come from your own backup. Re-run with --trust-unsigned to "
                                   "restore personal data anyway (security-relevant state is "
                                   "never restored from such a backup)")
            log(f"WARNING: restoring a backup whose signature is {sig} (--trust-unsigned)")

        all_files = [f for f in manifest["files"] if f["path"] != PREFS_REL]
        has_prefs = any(f["path"] == PREFS_REL for f in manifest["files"])
        sec_files = [f for f in all_files if _rs.is_security_state(f["path"])]
        files = [f for f in all_files if not _rs.is_security_state(f["path"])]
        excluded = [] if include_security_state else [f["path"] for f in sec_files]
        sec_changes: list[str] = []
        if include_security_state:
            for f in sec_files:
                target = root / f["path"]
                if not target.exists():
                    sec_changes.append(f"{f['path']} (new)")
                elif not target.is_file() or _sha256_file(target)[0] != f["sha256"]:
                    sec_changes.append(f"{f['path']} (changed)")
            files = all_files

        conflicts = []
        for f in files:
            target = root / f["path"]
            if not _inside(target.parent, root):
                raise RestoreError(f"refusing: {f['path']} resolves outside the project")
            if target.exists() or target.is_symlink():
                conflicts.append(f["path"])
        cfg = root / "config" / "api_keys.json"
        if apply_preferences:
            if not has_prefs:
                raise RestoreError("this backup has no preferences snapshot")
            if cfg.is_symlink():
                raise RestoreError("config/api_keys.json is a symlink; refusing")
            if cfg.exists():
                conflicts.append("config/api_keys.json (preferences)")
        if conflicts and not force:
            raise RestoreError(f"{len(conflicts)} existing file(s) would be overwritten "
                               f"(e.g. {', '.join(conflicts[:5])}); re-run with --force "
                               "(a safety backup is made first)")

        # Report security-state changes BEFORE anything is written.
        for c in sec_changes:
            log(f"SECURITY STATE will change: {c}")

        safety = None
        if conflicts:
            safety = create_backup(root, dest_dir=safety_dir, label="pre-restore")

        for f in files:
            target = root / f["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            if not _inside(target.parent, root):
                raise RestoreError(f"refusing: {f['path']} resolves outside the project")
            if f.get("kind") == "sqlite":
                for side in _SIDE_SUFFIXES:
                    sp = target.with_name(target.name + side)
                    if sp.exists() or sp.is_symlink():
                        sp.unlink()      # a stale WAL must never be replayed onto the restored db
            os.replace(staging / f["path"], target)
            if os.name == "posix":
                os.chmod(target, 0o600)

        prefs_applied = False
        if apply_preferences:
            from core.secrets import write_config_secure
            prefs = json.loads((staging / PREFS_REL).read_text(encoding="utf-8") or "{}")
            prefs = {k: prefs[k] for k in PREF_KEYS if k in prefs}
            current = {}
            if cfg.exists():
                current = json.loads(cfg.read_text(encoding="utf-8") or "{}")
                if not isinstance(current, dict):
                    raise RestoreError("config/api_keys.json is not a JSON object")
            current.update(prefs)                # secret fields are left exactly as they were
            write_config_secure(current, cfg)
            prefs_applied = True

        notes = []
        if excluded:
            notes.append(f"{len(excluded)} security-relevant file(s) were NOT restored "
                         f"({', '.join(excluded[:6])}); use --include-security-state with a "
                         "signed backup if you really want them back")
        if manifest.get("data_version", 0) < _v.DATA_VERSION:
            notes.append("restored data is older than this code: run "
                         "python3 scripts/upgrade.py --migrate")
        return {"restored": [f["path"] for f in files], "safety_backup": str(safety) if safety else None,
                "preferences_applied": prefs_applied, "backup_app_version": manifest.get("app_version"),
                "backup_data_version": manifest.get("data_version"), "signature": sig,
                "excluded_security_state": excluded, "security_state_changes": sec_changes,
                "notes": notes}
    finally:
        shutil.rmtree(staging, ignore_errors=True)


# ── CLI ──────────────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create", help="write a new backup")
    c.add_argument("--dest", default=None, help="output directory (default: backups/)")
    c.add_argument("--label", default="", help="short tag added to the file name")
    sub.add_parser("list", help="list backups in backups/")
    v = sub.add_parser("verify", help="check an archive's manifest, hashes and signature")
    v.add_argument("archive")
    r = sub.add_parser("restore", help="restore an archive")
    r.add_argument("archive")
    r.add_argument("--force", action="store_true", help="allow overwriting existing data")
    r.add_argument("--apply-preferences", action="store_true",
                   help="merge the saved non-secret preferences into config/api_keys.json "
                        "(signed backups only)")
    r.add_argument("--trust-unsigned", action="store_true",
                   help="restore personal data from an unsigned/unverifiable backup "
                        "(security-relevant state is still never restored)")
    r.add_argument("--include-security-state", action="store_true",
                   help="also restore approval policy, providers, schedules, roles, mode, "
                        "approvals, connectors, offline voice (signed backups only)")
    a = ap.parse_args(argv)
    root = Path(a.root)
    try:
        if a.cmd == "create":
            label = "".join(ch for ch in a.label if ch.isalnum() or ch in "-_")[:32]
            p = create_backup(root, a.dest, label)
            m = verify_backup(p)
            print(f"Backup written: {p}")
            print(f"  {len(m['files'])} file(s), app {m['app_version']}, data v{m['data_version']}")
            if m["signature_status"] == SIG_VALID:
                print("  signed: HMAC-SHA256 with the key in your macOS Keychain")
            else:
                print("  WARNING: UNSIGNED backup (no keychain reachable); restoring it will "
                      "need --trust-unsigned and can never bring back security-relevant state")
            for s in m["skipped"]:
                print(f"  skipped: {s}")
        elif a.cmd == "list":
            for p in list_backups(root):
                print(p)
        elif a.cmd == "verify":
            m = verify_backup(a.archive)
            sig = m["signature_status"]
            print(f"Integrity: {len(m['files'])} file(s) match the manifest hashes "
                  f"(app {m.get('app_version')}, data v{m.get('data_version')}, "
                  f"created {m.get('created_utc')})")
            print(f"Signature: {sig.upper() if sig == SIG_VALID else sig}"
                  + ("" if sig == SIG_VALID else
                     " - matching hashes alone do NOT prove the archive is yours or unmodified"))
            return 0 if sig == SIG_VALID else 2
        elif a.cmd == "restore":
            rep = restore_backup(a.archive, root, force=a.force,
                                 apply_preferences=a.apply_preferences,
                                 trust_unsigned=a.trust_unsigned,
                                 include_security_state=a.include_security_state)
            print(f"Restored {len(rep['restored'])} file(s) (signature: {rep['signature']}).")
            if rep["safety_backup"]:
                print(f"Safety backup of the previous data: {rep['safety_backup']}")
            if rep["preferences_applied"]:
                print("Preferences merged into config/api_keys.json (secrets untouched).")
            for n in rep["notes"]:
                print(f"Note: {n}")
    except (BackupError, RestoreError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
