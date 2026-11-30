"""
core/migrations.py - numbered, idempotent data migrations (Phase 5 / P5-06).

``MIGRATIONS`` maps a data version N to the function that upgrades the data
from N-1 to N. ``core.version.DATA_VERSION`` is the version the current code
expects; the version the data on disk is at lives in
``memory/data_version.json`` (missing = 0, i.e. an install from before
versioning existed).

Rules for adding a migration:
  * bump ``core.version.DATA_VERSION`` and register ``MIGRATIONS[N]``;
  * a migration must be IDEMPOTENT (safe to run twice - e.g. after a crash
    between the migration and the version stamp);
  * it receives the project root and must only touch memory/ and config/;
  * it never prints or logs a secret value.

``run_pending`` refuses to run unless the caller confirms a backup was made
(scripts/upgrade.py --migrate always makes one first).
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Callable

from core import version as _v

VERSION_FILE_REL = Path("memory") / "data_version.json"


def _baseline(root: Path) -> None:
    """v1: the Phase 0-5 layout. Nothing to transform - this entry only
    stamps pre-versioning installs as version 1."""
    return None


MIGRATIONS: dict[int, Callable[[Path], None]] = {
    1: _baseline,
}


def stored_version(root: Path) -> int:
    p = Path(root) / VERSION_FILE_REL
    try:
        v = json.loads(p.read_text(encoding="utf-8")).get("data_version", 0)
        return int(v) if isinstance(v, int) and v >= 0 else 0
    except (OSError, ValueError, AttributeError):
        return 0


def write_stored_version(root: Path, version: int) -> None:
    p = Path(root) / VERSION_FILE_REL
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".data_version.", suffix=".tmp", dir=str(p.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"data_version": int(version)}, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def validate_registry(registry: dict | None = None, target: int | None = None) -> None:
    """The registry must be exactly 1..target with no gaps."""
    reg = MIGRATIONS if registry is None else registry
    tgt = _v.DATA_VERSION if target is None else target
    if sorted(reg) != list(range(1, tgt + 1)):
        raise RuntimeError(f"migration registry {sorted(reg)} does not cover 1..{tgt}")


def pending(root: Path, registry: dict | None = None, target: int | None = None) -> list[int]:
    reg = MIGRATIONS if registry is None else registry
    tgt = _v.DATA_VERSION if target is None else target
    cur = stored_version(root)
    return [n for n in sorted(reg) if cur < n <= tgt]


def run_pending(root: Path, *, backup_done: bool, registry: dict | None = None,
                target: int | None = None) -> list[int]:
    """Run every pending migration in order, stamping the data version after
    each one. Returns the versions applied. Raises if no backup was made or
    the stored data is NEWER than this code understands."""
    if not backup_done:
        raise RuntimeError("refusing to migrate: make a backup first (scripts/backup.py create)")
    reg = MIGRATIONS if registry is None else registry
    tgt = _v.DATA_VERSION if target is None else target
    validate_registry(reg, tgt)
    root = Path(root)
    cur = stored_version(root)
    if cur > tgt:
        raise RuntimeError(f"data version {cur} is newer than this code ({tgt}); "
                           "upgrade the code or restore an older backup")
    applied = []
    for n in pending(root, reg, tgt):
        reg[n](root)
        write_stored_version(root, n)
        applied.append(n)
    return applied
