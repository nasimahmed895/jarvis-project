#!/usr/bin/env python3
"""Bump the JARVIS version in core/version.py (the single source of truth).

    python3 scripts/bump_version.py                  # print the current version
    python3 scripts/bump_version.py patch            # 0.5.0 -> 0.5.1
    python3 scripts/bump_version.py minor --pre dev  # 0.5.1 -> 0.6.0-dev
    python3 scripts/bump_version.py release          # 0.6.0-dev -> 0.6.0
    python3 scripts/bump_version.py --set 1.0.0-rc.1
    python3 scripts/bump_version.py patch --dry-run

Every new value is validated as Semantic Versioning 2.0.0 before the file is
touched, and a version may never go backwards (use --allow-downgrade to
override deliberately). The file is rewritten atomically and only the
``__version__ = "..."`` line changes. Nothing is committed or tagged.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import version as _v  # noqa: E402

VERSION_FILE = ROOT / "core" / "version.py"
_LINE_RE = re.compile(r'^__version__ = "([^"\r\n]*)"(\r?)$', re.MULTILINE)


def read_version(path: Path = VERSION_FILE) -> str:
    m = _LINE_RE.search(Path(path).read_text(encoding="utf-8"))
    if not m:
        raise ValueError(f"no __version__ line in {path}")
    return m.group(1)


def write_version(new: str, path: Path = VERSION_FILE) -> None:
    _v.parse_version(new)
    p = Path(path)
    raw = p.read_bytes().decode("utf-8")
    text, n = _LINE_RE.subn(lambda m: f'__version__ = "{new}"{m.group(2)}', raw, count=1)
    if n != 1:
        raise ValueError(f"no __version__ line in {p}")
    fd, tmp = tempfile.mkstemp(prefix=".version.", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "wb") as fh:          # binary: keep line endings as-is
            fh.write(text.encode("utf-8"))
        os.chmod(tmp, os.stat(p).st_mode & 0o777)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def compute(current: str, part: str | None, set_to: str | None, pre: str,
            allow_downgrade: bool = False) -> str:
    if set_to:
        new = str(_v.parse_version(set_to))
    else:
        new = _v.bump(current, part, pre=pre)
    if not allow_downgrade and _v.compare_versions(new, current) < 0:
        raise ValueError(f"{new} is lower than the current {current} (use --allow-downgrade)")
    return new


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("part", nargs="?", choices=_v.BUMP_PARTS)
    ap.add_argument("--set", dest="set_to", metavar="VERSION")
    ap.add_argument("--pre", default="", metavar="LABEL",
                    help="pre-release label to append, e.g. dev or rc.1")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--allow-downgrade", action="store_true")
    ap.add_argument("--file", default=str(VERSION_FILE), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    path = Path(a.file)
    try:
        current = read_version(path)
        _v.parse_version(current)
        if not a.part and not a.set_to:
            print(current)
            return 0
        if a.part and a.set_to:
            raise ValueError("give either a part or --set, not both")
        new = compute(current, a.part, a.set_to, a.pre, a.allow_downgrade)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if a.dry_run:
        print(f"{current} -> {new} (dry run, nothing written)")
        return 0
    write_version(new, path)
    print(f"{current} -> {new}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
