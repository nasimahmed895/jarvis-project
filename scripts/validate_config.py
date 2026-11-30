#!/usr/bin/env python3
"""Validate the JARVIS configuration without ever printing a secret.

    python3 scripts/validate_config.py            # human-readable report
    python3 scripts/validate_config.py --json     # machine-readable report
    python3 scripts/validate_config.py --strict   # warnings also fail

Checks: config/api_keys.json is a JSON object with the expected field types,
owner-only permissions (0600), which secret FIELD NAMES are still stored in
plaintext (values are never read into the report), optional
config/providers.json / config/mcp_servers.json are well-formed, the Python
version is in the supported range, and the required directories exist and are
writable.

Exit code 0 = no errors (warnings allowed unless --strict), 1 = errors.
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import release_safety as _rs  # noqa: E402
from core import version as _v  # noqa: E402

# Known top-level fields of config/api_keys.json and their accepted types
# (memory/config_manager.py + core/secrets.py + market/config.py).
SCHEMA: dict[str, tuple] = {
    "gemini_api_key": (str,),
    "llm_api_key": (str,),
    "assistant_name": (str,),
    "user_name": (str,),
    "voice_name": (str,),
    "wake_word_enabled": (bool,),
    "push_to_talk_enabled": (bool,),
    "hud_style": (str,),
    "thinking_enabled": (bool,),
    "turn_tuning": (dict,),
    "proactive_audio": (bool,),
    "media_resolution": (str,),
    "morning_brief_enabled": (bool,),
    "input_device": (str,),
    "output_device": (str,),
    "plugins_enabled": (dict,),
    "plugin_config": (dict,),
    "market_config": (dict,),
}

_TYPE_NAMES = {str: "string", bool: "boolean", dict: "object", list: "array",
               int: "integer", float: "number"}
_MAX_NAME = 80


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    info: list[str] = field(default_factory=list)
    plaintext_secret_fields: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def exit_code(self, strict: bool = False) -> int:
        return 1 if self.errors or (strict and self.warnings) else 0

    def as_dict(self) -> dict:
        return {"ok": self.ok, "errors": self.errors, "warnings": self.warnings,
                "info": self.info, "plaintext_secret_fields": self.plaintext_secret_fields}


def _name(k) -> str:
    """A field name safe to print: truncated, control characters removed."""
    s = "".join(ch for ch in str(k) if ch.isprintable())
    return s[:_MAX_NAME]


def _check_mode(path: Path, rep: Report, label: str) -> None:
    if os.name != "posix":
        return
    try:
        mode = stat.S_IMODE(os.lstat(path).st_mode)
    except OSError as e:
        rep.errors.append(f"{label}: cannot stat ({type(e).__name__})")
        return
    if mode & 0o077:
        rep.warnings.append(
            f"{label}: permissions are {mode:04o}; should be 0600 (owner only). "
            f"Fix: chmod 600 {label}")


def _load_json(path: Path, rep: Report, label: str):
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as e:
        rep.errors.append(f"{label}: cannot read ({type(e).__name__})")
        return None
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError as e:
        # e.msg / lineno / colno only: never the document text.
        rep.errors.append(f"{label}: invalid JSON ({e.msg} at line {e.lineno}, column {e.colno})")
        return None
    if not isinstance(data, dict):
        rep.errors.append(f"{label}: top level must be a JSON object")
        return None
    return data


def _check_api_keys(path: Path, rep: Report) -> None:
    label = "config/api_keys.json"
    if path.is_symlink():
        rep.errors.append(f"{label}: is a symlink; refusing to follow it")
        return
    if not path.exists():
        rep.warnings.append(f"{label}: not found (created by the first-run setup screen)")
        return
    _check_mode(path, rep, label)
    data = _load_json(path, rep, label)
    if data is None:
        return
    for key, types in SCHEMA.items():
        if key in data and data[key] is not None and not isinstance(data[key], types):
            # bool is an int subclass; strings never pass as bools here.
            want = " or ".join(_TYPE_NAMES.get(t, t.__name__) for t in types)
            got = _TYPE_NAMES.get(type(data[key]), type(data[key]).__name__)
            rep.errors.append(f"{label}: field '{key}' must be {want}, got {got}")
    pe = data.get("plugins_enabled")
    if isinstance(pe, dict):
        bad = [_name(k) for k, v in pe.items() if not isinstance(v, bool)]
        if bad:
            rep.errors.append(f"{label}: plugins_enabled values must be booleans "
                              f"(fields: {', '.join(sorted(bad)[:10])})")
    pc = data.get("plugin_config")
    if isinstance(pc, dict):
        bad = [_name(k) for k, v in pc.items() if not isinstance(v, dict)]
        if bad:
            rep.errors.append(f"{label}: plugin_config entries must be objects "
                              f"(fields: {', '.join(sorted(bad)[:10])})")
    unknown = sorted(_name(k) for k in data if k not in SCHEMA)
    if unknown:
        rep.info.append(f"{label}: unrecognised fields (ignored by JARVIS): {', '.join(unknown[:20])}")

    secrets = sorted(set(_rs.secret_key_paths(data)))
    if secrets:
        rep.plaintext_secret_fields = secrets
        rep.warnings.append(
            f"{label}: plaintext secrets present in fields: {', '.join(secrets)}. "
            "Move them to the macOS Keychain: python3 scripts/migrate_keys_to_keychain.py "
            "(then --remove-plaintext once verified)")


def _check_optional_json(path: Path, rep: Report, label: str, secret_ok: bool) -> None:
    if not path.exists():
        return
    data = _load_json(path, rep, label)
    if data is None:
        return
    secrets = sorted(set(_rs.secret_key_paths(data)))
    if secrets and not secret_ok:
        rep.warnings.append(f"{label}: holds secret-looking fields ({', '.join(secrets)}); "
                            "this file is not meant to contain secrets")
    if secret_ok:
        _check_mode(path, rep, label)
        if secrets:
            rep.plaintext_secret_fields.extend(f"{label}:{s}" for s in secrets)
            rep.info.append(f"{label}: contains credentials in fields: {', '.join(secrets)} "
                            "(keep it 0600; it is gitignored and never backed up)")


def _check_python(rep: Report, version_info) -> None:
    v = tuple(version_info[:2])
    lo, hi = _v.MIN_PYTHON, _v.MAX_TESTED_PYTHON
    if v < lo:
        rep.errors.append(f"Python {v[0]}.{v[1]} is too old; JARVIS needs {lo[0]}.{lo[1]}-{hi[0]}.{hi[1]}")
    elif v > hi:
        rep.warnings.append(f"Python {v[0]}.{v[1]} is newer than the tested {hi[0]}.{hi[1]}; "
                            "some wheels (e.g. PyQt6, audio) may be missing")
    else:
        rep.info.append(f"Python {v[0]}.{v[1]} is supported")


def _check_dirs(root: Path, rep: Report) -> None:
    for d in ("config", "memory"):
        p = root / d
        if not p.is_dir():
            rep.errors.append(f"required directory {d}/ is missing")
        elif not os.access(p, os.W_OK):
            rep.errors.append(f"required directory {d}/ is not writable")
    if not (root / "logs").is_dir():
        rep.info.append("logs/ does not exist yet (created on first run)")
    for rel in ("config/.memory_key",):
        p = root / rel
        if p.exists():
            _check_mode(p, rep, rel)
    certs = root / "config" / "certs"
    if certs.is_dir():
        for f in sorted(certs.glob("*.key")):
            _check_mode(f, rep, f"config/certs/{f.name}")


def validate_config(root: Path | str | None = None, *, config_path: Path | str | None = None,
                    version_info=None) -> Report:
    """Validate the install rooted at `root`. Returns a Report whose strings
    contain field NAMES and paths only - never a configuration value."""
    root = Path(root) if root is not None else ROOT
    cfg = Path(config_path) if config_path is not None else root / "config" / "api_keys.json"
    rep = Report()
    _check_python(rep, version_info or sys.version_info)
    _check_dirs(root, rep)
    _check_api_keys(cfg, rep)
    _check_optional_json(root / "config" / "providers.json", rep, "config/providers.json", secret_ok=False)
    _check_optional_json(root / "config" / "mcp_servers.json", rep, "config/mcp_servers.json", secret_ok=True)
    return rep


def format_report(rep: Report) -> str:
    lines = []
    for tag, items in (("ERROR", rep.errors), ("WARN ", rep.warnings), ("info ", rep.info)):
        lines += [f"[{tag}] {m}" for m in items]
    lines.append(f"Result: {'OK' if rep.ok else 'FAILED'} "
                 f"({len(rep.errors)} error(s), {len(rep.warnings)} warning(s))")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(ROOT), help="project root (default: this checkout)")
    ap.add_argument("--config", default=None, help="path to api_keys.json")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true", help="treat warnings as failures")
    a = ap.parse_args(argv)
    rep = validate_config(a.root, config_path=a.config)
    print(json.dumps(rep.as_dict(), indent=2) if a.json else format_report(rep))
    return rep.exit_code(a.strict)


if __name__ == "__main__":
    raise SystemExit(main())
