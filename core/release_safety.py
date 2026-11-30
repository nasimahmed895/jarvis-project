"""
core/release_safety.py - shared "what is secret / what is user data" rules for
the release-engineering scripts (Phase 5 / P5-06): config validation,
backup/restore and release packaging all use THESE definitions so they can
never disagree about what must not leak.

Pure stdlib, no side effects on import. Functions here only ever return key
NAMES and relative paths - never a value read from a file.
"""
from __future__ import annotations

import fnmatch
import re
from pathlib import PurePosixPath
from typing import Any, Iterator

#: Field names (any nesting level) whose non-empty string value is treated as
#: a secret: api keys, tokens, passwords, client secrets, private keys...
SECRET_NAME_RE = re.compile(
    r"(api[_-]?key|apikey|secret|token|passw(or)?d|passwd|pwd|private[_-]?key"
    r"|credential|auth|cookie|session[_-]?key|access[_-]?key|account[_-]?sid)",
    re.IGNORECASE,
)

#: Relative paths (POSIX, from the project root) that hold secrets. Mirrors
#: the "Secrets" block of .gitignore plus the MCP server config (which may
#: carry tokens in its per-server ``env``) and the encrypted site-credential
#: fallback store of actions/credential.py.
SECRET_PATH_GLOBS = (
    "config/api_keys.json",
    "config/.memory_key",
    "config/mcp_servers.json",
    "config/site_creds.enc",
    "config/certs/*",
    "config/whatsapp_web/*",
    "*token*.json",
    "*client_secret*.json",
    "*credentials*.json",
    ".env",
    ".env.*",
    "*/.env",
    "*/.env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.tmp",
)

#: Files under memory/ that are SOURCE CODE (shipped, never user data).
_CODE_SUFFIXES = (".py", ".pyc", ".pyo", ".pyd", ".so", ".dylib", ".pth")


#: State that decides what JARVIS is ALLOWED to do (approval policy, provider
#: routing, scheduled autonomy, roles, mode, approval records, connector and
#: offline-voice settings). Restoring an old/edited copy could silently weaken
#: a safety boundary, so scripts/backup.py never restores these by default.
SECURITY_STATE_GLOBS = (
    "config/approval*.json",
    "config/providers.json",
    "memory/schedules*",
    "memory/roles*",
    "memory/mode.json",
    "memory/approvals*",
    "memory/connectors*",
    "memory/voice_offline.json",
)


def _norm(rel: str) -> str:
    """POSIX separators, no leading './', CASEFOLDED: the macOS default file
    system (APFS) is case-insensitive, so memory/Session_Handle.json IS
    memory/session_handle.json and every rule must match it."""
    s = str(rel).replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s.casefold()


def norm_path(rel: str) -> str:
    return _norm(rel)


def is_security_state(rel: str) -> bool:
    """True for files whose restore could change what JARVIS may do."""
    p = _norm(rel)
    return any(fnmatch.fnmatchcase(p, g) for g in SECURITY_STATE_GLOBS)


def is_secret_name(name: str) -> bool:
    return bool(SECRET_NAME_RE.search(str(name)))


def is_secret_path(rel: str) -> bool:
    """True when a project-relative path names a secret-bearing file."""
    p = _norm(rel)
    base = PurePosixPath(p).name
    for g in SECRET_PATH_GLOBS:
        if fnmatch.fnmatchcase(p, g) or ("/" not in g and fnmatch.fnmatchcase(base, g)):
            return True
    # anything inside a secret directory
    for d in ("config/certs/", "config/whatsapp_web/"):
        if p.startswith(d):
            return True
    return False


def is_code_path(rel: str) -> bool:
    p = _norm(rel)
    return p.endswith(_CODE_SUFFIXES) or "__pycache__" in PurePosixPath(p).parts


def is_memory_data(rel: str) -> bool:
    """True for a file under memory/ that is user data (anything that is not
    shipped source code)."""
    p = _norm(rel)
    parts = PurePosixPath(p).parts
    return bool(parts) and parts[0] == "memory" and len(parts) > 1 and not is_code_path(p)


def secret_key_paths(data: Any, prefix: str = "") -> Iterator[str]:
    """Yield dotted key paths whose name looks secret AND whose value is a
    non-empty string (or a non-empty container of strings under a secret
    name). Values are never yielded."""
    if isinstance(data, dict):
        for k, v in data.items():
            path = f"{prefix}.{k}" if prefix else str(k)
            if is_secret_name(k) and _has_text(v):
                yield path[:120]
            elif isinstance(v, (dict, list)):
                yield from secret_key_paths(v, path)
    elif isinstance(data, list):
        for i, v in enumerate(data):
            yield from secret_key_paths(v, f"{prefix}[{i}]")


def _has_text(v: Any) -> bool:
    if isinstance(v, str):
        return bool(v.strip())
    if isinstance(v, dict):
        return any(_has_text(x) for x in v.values())
    if isinstance(v, list):
        return any(_has_text(x) for x in v)
    return False
