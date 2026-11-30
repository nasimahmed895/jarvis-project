"""
Secrets + at-rest encryption helpers.

Two jobs:
  1. Fetch API keys (Gemini, etc) from the OS keychain first, falling back to
     the existing plaintext ``config/api_keys.json``. Nothing is rewritten
     without explicit opt-in; the keychain path is additive and transparent.
  2. Provide a single Fernet key for encrypting ``memory/long_term.json`` at
     rest. The key itself lives in the OS keychain (macOS Keychain, Windows
     Credential Manager, or Linux SecretService) so the on-disk store is no
     longer readable by anything else running under the same user account.

All of this degrades safely when the optional ``keyring`` module is missing
or the OS keychain is unavailable (CI, headless servers, locked keychain on
first boot). In that case we fall back to a project-local key file at
``config/.memory_key`` with 0600 permissions on POSIX. The memory manager
decides whether encryption is enabled by calling ``encryption_available()``.
"""
from __future__ import annotations

import base64
import os
import stat
import sys
from pathlib import Path

# ── Keyring namespace ────────────────────────────────────────────────────────
# A single identifier so entries created by this project are easy to find and
# revoke in the OS keychain UI without touching unrelated apps' secrets.
_SERVICE_NAME = "jarvis-assistant"
_MEMORY_KEY_NAME = "memory_fernet_key_v1"
_API_KEY_PREFIX = "api_key:"

# Project-local fallback for the memory key when no keychain is reachable.
# Not cross-user safe — but the threat model here is "another process on the
# same machine should not be able to cat the memory file", and a 0600 file
# under $HOME/.../config is strictly better than plaintext JSON next to it.
try:
    _BASE_DIR = Path(__file__).resolve().parent.parent
except Exception:
    _BASE_DIR = Path.cwd()
_LOCAL_KEY_PATH = _BASE_DIR / "config" / ".memory_key"


# ── Optional-dependency plumbing ─────────────────────────────────────────────

def _try_keyring():
    """Return the ``keyring`` module if importable AND the backend works.

    Some Linux boxes have the package installed but no DBus / no SecretService
    — ``keyring.get_password`` raises on those. Probe once with a dummy read
    so callers don't have to handle it everywhere.
    """
    try:
        import keyring  # type: ignore
    except Exception:
        return None
    try:
        keyring.get_password(_SERVICE_NAME, "__probe__")
    except Exception:
        return None
    return keyring


def _try_fernet():
    try:
        from cryptography.fernet import Fernet, InvalidToken  # type: ignore
        return Fernet, InvalidToken
    except Exception:
        return None, None


# ── API key lookup ───────────────────────────────────────────────────────────

def get_api_key(name: str = "gemini_api_key") -> str | None:
    """Keychain first, then ``config/api_keys.json``. Returns None if both miss.

    The JSON file is still the source of truth for new deployments — this just
    gives privacy-conscious users a way to move the secret out without us
    forcing the migration. ``set_api_key`` writes to the keychain side only.
    """
    kr = _try_keyring()
    if kr is not None:
        try:
            v = kr.get_password(_SERVICE_NAME, _API_KEY_PREFIX + name)
            if v:
                return v.strip() or None
        except Exception:
            pass
    try:
        from memory.config_manager import load_api_keys
        return (load_api_keys().get(name) or "").strip() or None
    except Exception:
        return None


def set_api_key(name: str, value: str) -> bool:
    """Store an API key in the OS keychain. No-op (returns False) when no
    keychain is reachable — callers can decide whether to warn the user."""
    kr = _try_keyring()
    if kr is None:
        return False
    try:
        kr.set_password(_SERVICE_NAME, _API_KEY_PREFIX + name, value)
        return True
    except Exception:
        return False


# ── Memory-encryption key ────────────────────────────────────────────────────

def encryption_available() -> bool:
    """True only if we can both derive a key AND encrypt with it. False tells
    the memory manager to stay on plaintext and skip the migration branch."""
    Fernet, _ = _try_fernet()
    if Fernet is None:
        return False
    return _memory_key() is not None


def _write_local_key(key: bytes) -> None:
    _LOCAL_KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
    _LOCAL_KEY_PATH.write_bytes(key)
    # Best-effort tighten: on POSIX, chmod 600 so other local users can't read
    # the key. Windows ignores the mode bits — rely on the per-user profile.
    try:
        if os.name == "posix":
            os.chmod(_LOCAL_KEY_PATH, stat.S_IRUSR | stat.S_IWUSR)
    except Exception:
        pass


def _read_local_key() -> bytes | None:
    try:
        if _LOCAL_KEY_PATH.exists():
            return _LOCAL_KEY_PATH.read_bytes().strip() or None
    except Exception:
        return None
    return None


def _memory_key() -> bytes | None:
    """Return the Fernet key for memory at rest. Created on first call and
    then cached in either the OS keychain or a local 0600 file."""
    Fernet, _ = _try_fernet()
    if Fernet is None:
        return None

    kr = _try_keyring()
    if kr is not None:
        try:
            existing = kr.get_password(_SERVICE_NAME, _MEMORY_KEY_NAME)
            if existing:
                return existing.encode("ascii")
            new_key = Fernet.generate_key()
            kr.set_password(_SERVICE_NAME, _MEMORY_KEY_NAME,
                            new_key.decode("ascii"))
            return new_key
        except Exception:
            pass

    # Keychain unavailable → file fallback. Still better than plaintext memory.
    existing = _read_local_key()
    if existing:
        return existing
    new_key = Fernet.generate_key()
    try:
        _write_local_key(new_key)
    except Exception as e:
        print(f"[Secrets] could not persist local memory key: {e}")
        return None
    return new_key


# ── Encrypt / decrypt ────────────────────────────────────────────────────────

_SENTINEL = b"@fernet:v1\n"


def is_encrypted(blob: bytes) -> bool:
    return isinstance(blob, (bytes, bytearray)) and blob.startswith(_SENTINEL)


def encrypt_bytes(plaintext: bytes) -> bytes | None:
    """Return ciphertext with the ``@fernet:v1\\n`` sentinel prepended, or None
    if encryption isn't possible right now (missing key, missing library)."""
    Fernet, _ = _try_fernet()
    key = _memory_key()
    if Fernet is None or key is None:
        return None
    try:
        token = Fernet(key).encrypt(plaintext)
    except Exception as e:
        print(f"[Secrets] encrypt failed: {e}")
        return None
    return _SENTINEL + token


def decrypt_bytes(blob: bytes) -> bytes | None:
    """Return plaintext if ``blob`` is a ``@fernet:v1`` payload we can open.
    Returns None on any failure (missing key, wrong key, corrupt data) so the
    caller can fall back to the plaintext backup."""
    if not is_encrypted(blob):
        return None
    Fernet, InvalidToken = _try_fernet()
    key = _memory_key()
    if Fernet is None or key is None:
        return None
    token = bytes(blob[len(_SENTINEL):])
    try:
        return Fernet(key).decrypt(token)
    except Exception as e:  # InvalidToken + generic
        print(f"[Secrets] decrypt failed: {type(e).__name__}: {e}")
        return None


# ── Phase 3 / P3-01: keychain as the primary store for API keys ─────────────

#: Fields of config/api_keys.json that are secrets (never plaintext when a
#: keychain is reachable).
SECRET_FIELDS = ("gemini_api_key", "llm_api_key")
CONFIG_PATH = _BASE_DIR / "config" / "api_keys.json"


def keychain_get(name: str) -> str | None:
    """Keychain ONLY (no plaintext fallback)."""
    kr = _try_keyring()
    if kr is None:
        return None
    try:
        v = kr.get_password(_SERVICE_NAME, _API_KEY_PREFIX + name)
        return (v or "").strip() or None
    except Exception:
        return None


def keychain_delete(name: str) -> bool:
    kr = _try_keyring()
    if kr is None:
        return False
    try:
        kr.delete_password(_SERVICE_NAME, _API_KEY_PREFIX + name)
        return True
    except Exception:
        return False


def store_secret(name: str, value: str) -> str:
    """Store a secret. Returns "keychain" when it was written AND read back
    from the OS keychain, otherwise "file" (the caller keeps it in the 0600
    config file). On "file", any older keychain copy is deleted so a stale
    keychain value can never shadow the newly entered one."""
    value = (value or "").strip()
    if not value:
        keychain_delete(name)
        return "file"
    if set_api_key(name, value) and keychain_get(name) == value:
        return "keychain"
    keychain_delete(name)
    return "file"


def write_config_secure(data: dict, path: Path | None = None) -> None:
    """Write the config JSON readable by the owner only. A fresh temp file is
    created with mkstemp (O_EXCL, 0600; never follows a planted symlink or
    reuses a leftover .tmp), fsynced, then atomically replaces the target
    (Phase 3 review L1)."""
    import json as _json
    import tempfile as _tf
    p = Path(path or CONFIG_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = _tf.mkstemp(prefix=f".{p.name}.", suffix=".tmp", dir=str(p.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(_json.dumps(data, indent=4))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def harden_config_permissions(path: Path | None = None) -> bool:
    """Make an existing config file owner-only (installs from before P3-01
    are 0644). Returns True when the mode was changed."""
    p = Path(path or CONFIG_PATH)
    try:
        if p.exists() and (os.stat(p).st_mode & 0o077):
            os.chmod(p, 0o600)
            return True
    except OSError:
        pass
    return False


def resolve_gemini_key(config_path: Path | None = None) -> str:
    """THE Gemini key resolver (Phase 3 review L6): env -> keychain -> 0600
    config file (`config_path`, default CONFIG_PATH). Every caller uses this
    order; '' when none. Never logs the value."""
    v = os.environ.get("GEMINI_API_KEY", "").strip()
    if v:
        return v
    v = keychain_get("gemini_api_key")
    if v:
        return v
    try:
        import json as _json
        p = Path(config_path) if config_path is not None else CONFIG_PATH
        return str(_json.loads(p.read_text(encoding="utf-8")).get("gemini_api_key") or "").strip()
    except Exception:
        return ""


def save_config_with_secrets(data: dict, path: Path | None = None) -> dict:
    """Persist a config dict: SECRET_FIELDS go to the keychain when possible
    (and are removed from the file), everything else to the 0600 file.
    Returns {field: "keychain"|"file"} for the secrets present. Never logs
    or returns secret values."""
    out = dict(data)
    where: dict = {}
    for f in SECRET_FIELDS:
        if f in out and out[f]:
            where[f] = store_secret(f, str(out[f]))
            if where[f] == "keychain":
                out.pop(f, None)
    write_config_secure(out, path)
    return where


def has_gemini_key(cfg: dict | None = None) -> bool:
    if os.environ.get("GEMINI_API_KEY", "").strip():
        return True
    if keychain_get("gemini_api_key"):
        return True
    return bool((cfg or {}).get("gemini_api_key"))


def migrate_plaintext(path: Path | None = None, *, remove: bool = False) -> dict:
    """Copy plaintext secrets from the config file into the keychain and
    verify each by read-back. Only with remove=True (explicit owner choice)
    are they then deleted from the file. Returns a value-free report."""
    import json as _json
    p = Path(path or CONFIG_PATH)
    report = {"migrated": [], "failed": [], "removed": [], "file": str(p)}
    if not p.exists():
        return report
    data = _json.loads(p.read_text(encoding="utf-8") or "{}")
    for f in SECRET_FIELDS:
        v = str(data.get(f) or "").strip()
        if not v:
            continue
        if set_api_key(f, v) and keychain_get(f) == v:
            report["migrated"].append(f)
            if remove:
                data.pop(f, None)
                report["removed"].append(f)
        else:
            report["failed"].append(f)
    if remove and report["removed"]:
        write_config_secure(data, p)
    return report


def restore_to_file(path: Path | None = None) -> dict:
    """Rollback: copy keychain secrets back into the (0600) config file."""
    import json as _json
    p = Path(path or CONFIG_PATH)
    data = _json.loads(p.read_text(encoding="utf-8") or "{}") if p.exists() else {}
    restored = []
    for f in SECRET_FIELDS:
        v = keychain_get(f)
        if v:
            data[f] = v
            restored.append(f)
    if restored:
        write_config_secure(data, p)
    return {"restored": restored, "file": str(p)}
