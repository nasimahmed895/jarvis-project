#!/usr/bin/env python3
"""Safe upgrade helper. It NEVER pulls, merges, pushes, fetches, checks out or
resets anything - it inspects, backs up, and tells you the exact steps.

    python3 scripts/upgrade.py --check                   # dry run (makes a backup)
    python3 scripts/upgrade.py --check --ref origin/main # compare against a ref you fetched
    python3 scripts/upgrade.py --check --target 0.6.0    # compare against a version string
    python3 scripts/upgrade.py --migrate                 # after updating the code: backup + data migrations

--check reports: is the working tree clean, the current version and commit,
the version found at --ref (read with `git show`, read-only) or --target,
the config validation result, which data migrations are pending, and writes
a fresh backup. It then prints the owner's upgrade + rollback steps.

Only read-only git subcommands are ever executed (see READ_ONLY_GIT).
Exit code: 0 = ready, 1 = something needs attention first.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import backup as _backup  # noqa: E402
import validate_config as _vc  # noqa: E402

from core import migrations as _mig  # noqa: E402
from core import version as _v  # noqa: E402

#: The ONLY git subcommands this script may run. Anything else raises.
READ_ONLY_GIT = frozenset({"status", "rev-parse", "show", "describe", "log"})
#: Same rule as scripts/package_release.py: a ref is a plain name, never an
#: option (`--ref=--output=x` must not reach git as `--output=x`).
_SAFE_REF = re.compile(r"^[A-Za-z0-9._/@^~-]{1,100}$")
_VERSION_LINE = re.compile(r'^__version__ = "([^"\r\n]*)"', re.MULTILINE)


class GitWriteRefused(RuntimeError):
    pass


def is_safe_ref(ref: str) -> bool:
    return isinstance(ref, str) and bool(_SAFE_REF.match(ref)) and not ref.startswith("-")


def _git_env() -> dict:
    # GIT_OPTIONAL_LOCKS=0: `git status` must not refresh/rewrite .git/index.
    return {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}


def _git(root: Path, *args: str, runner=None) -> tuple[int, str]:
    if not args or args[0] not in READ_ONLY_GIT:
        raise GitWriteRefused(f"refusing to run non-read-only git command: git {' '.join(args[:1])}")
    run = runner or subprocess.run
    try:
        cp = run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=30,
                 env=_git_env())
    except (OSError, subprocess.SubprocessError) as e:
        return 127, f"{type(e).__name__}"
    return cp.returncode, (cp.stdout or "").strip()


def check(root: Path | str | None = None, *, ref: str | None = None, target: str | None = None,
          make_backup: bool = True, backup_dir: Path | str | None = None, runner=None) -> dict:
    """Read-only upgrade readiness report (plus a backup). Never writes to git."""
    root = Path(root) if root is not None else ROOT
    rep: dict = {"current_version": _v.__version__, "data_version_code": _v.DATA_VERSION,
                 "problems": [], "notes": []}

    rc, out = _git(root, "rev-parse", "--is-inside-work-tree", runner=runner)
    rep["git"] = rc == 0 and out == "true"
    if not rep["git"]:
        rep["notes"].append("not a git checkout: upgrade by replacing the folder from a release tarball")
    else:
        rc, out = _git(root, "status", "--porcelain", "--untracked-files=no", runner=runner)
        dirty = ([line[3:] for line in out.splitlines() if line.strip()] if rc == 0
                 else ["<git status failed>"])
        rep["working_tree_clean"] = not dirty
        if dirty:
            rep["problems"].append(f"working tree has {len(dirty)} uncommitted change(s) to tracked "
                                   f"files (e.g. {', '.join(dirty[:5])}); commit or set them aside first")
        _, rep["branch"] = _git(root, "rev-parse", "--abbrev-ref", "HEAD", runner=runner)
        _, rep["commit"] = _git(root, "rev-parse", "--short", "HEAD", runner=runner)

    if ref is not None and not is_safe_ref(ref):
        rep["problems"].append("invalid --ref (letters, digits, . _ / @ ^ ~ - only; "
                               "may not start with '-'); nothing was run with it")
        ref = None
    if ref and rep["git"]:
        # --end-of-options (git >= 2.24): nothing after it is parsed as an option.
        rc, txt = _git(root, "show", "--end-of-options", f"{ref}:core/version.py", runner=runner)
        m = _VERSION_LINE.search(txt) if rc == 0 else None
        if m and _v.is_valid(m.group(1)):
            target = m.group(1)
            rep["ref"] = ref
        else:
            rep["problems"].append(f"could not read core/version.py at {ref!r} "
                                   "(run `git fetch` yourself first?)")
    if target:
        if not _v.is_valid(target):
            rep["problems"].append(f"target version {target!r} is not valid semver")
        else:
            c = _v.compare_versions(target, _v.__version__)
            rep["target_version"] = target
            rep["comparison"] = {1: "upgrade available", 0: "already at this version",
                                 -1: "target is OLDER (downgrade)"}[c]
            if c < 0:
                rep["problems"].append("target version is older than the installed one")

    vrep = _vc.validate_config(root)
    rep["config_ok"] = vrep.ok
    rep["config_errors"] = list(vrep.errors)
    rep["config_warnings"] = list(vrep.warnings)
    if not vrep.ok:
        rep["problems"].append("config validation failed (python3 scripts/validate_config.py)")

    stored = _mig.stored_version(root)
    rep["data_version_stored"] = stored
    rep["pending_migrations"] = _mig.pending(root)
    if stored > _v.DATA_VERSION:
        rep["problems"].append(f"stored data version {stored} is newer than this code")

    rep["backup"] = None
    if make_backup:
        try:
            p = _backup.create_backup(root, dest_dir=backup_dir, label="pre-upgrade")
            _backup.verify_backup(p)
            rep["backup"] = str(p)
        except Exception as e:                       # report, never hide
            rep["problems"].append(f"backup failed: {type(e).__name__}: {e}")
    rep["ready"] = not rep["problems"]
    return rep


def owner_steps(rep: dict) -> list[str]:
    commit = rep.get("commit") or "<current commit>"
    ref = rep.get("ref") or "origin/main"
    steps = [
        "Quit JARVIS (close the HUD window).",
        f"Backup: {rep.get('backup') or 'python3 scripts/backup.py create'}",
    ]
    if rep.get("git"):
        steps += [
            "git fetch                         # you run this; this script never does",
            f"git log --oneline HEAD..{ref}     # review what will change",
            f"git merge --ff-only {ref}         # or: git checkout <release-tag>",
        ]
    else:
        steps.append("Unpack the new release tarball into a NEW folder and copy memory/ + config/ over "
                     "(or restore the backup into it).")
    steps += [
        "python3 setup.py                  # installs any new dependencies",
        "python3 scripts/upgrade.py --migrate",
        "python3 scripts/validate_config.py",
        "python3 main.py                   # launch and check the HUD comes up",
        f"ROLLBACK: git checkout {commit} (or the old folder), then "
        "python3 scripts/backup.py restore <the pre-upgrade backup> --force --include-security-state",
    ]
    return steps


def migrate(root: Path | str | None = None, backup_dir: Path | str | None = None) -> dict:
    root = Path(root) if root is not None else ROOT
    p = _backup.create_backup(root, dest_dir=backup_dir, label="pre-migrate")
    _backup.verify_backup(p)
    applied = _mig.run_pending(root, backup_done=True)
    return {"backup": str(p), "applied": applied, "data_version": _mig.stored_version(root)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true", help="dry run: report + backup + steps")
    g.add_argument("--migrate", action="store_true", help="backup, then run pending data migrations")
    ap.add_argument("--ref", default=None, help="git ref to compare against (read-only `git show`)")
    ap.add_argument("--target", default=None, help="version string to compare against")
    ap.add_argument("--no-backup", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.migrate:
        try:
            r = migrate(a.root)
        except Exception as e:
            print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
            return 1
        print(f"Backup: {r['backup']}")
        print(f"Applied migrations: {r['applied'] or 'none'}; data version now {r['data_version']}")
        return 0
    rep = check(a.root, ref=a.ref, target=a.target, make_backup=not a.no_backup)
    print(f"Installed version : {rep['current_version']} (data v{rep['data_version_stored']}, "
          f"code expects v{rep['data_version_code']})")
    if rep.get("git"):
        print(f"Git               : {rep.get('branch')} @ {rep.get('commit')}, "
              f"working tree {'clean' if rep.get('working_tree_clean') else 'NOT clean'}")
    if rep.get("target_version"):
        print(f"Target            : {rep['target_version']} -> {rep['comparison']}")
    print(f"Config            : {'OK' if rep['config_ok'] else 'FAILED'} "
          f"({len(rep['config_warnings'])} warning(s))")
    print(f"Pending migrations: {rep['pending_migrations'] or 'none'}")
    print(f"Backup            : {rep['backup'] or 'not made'}")
    for p in rep["problems"]:
        print(f"[PROBLEM] {p}")
    for n in rep["notes"]:
        print(f"[note] {n}")
    print("\nSteps for you (nothing below has been run):")
    for i, s in enumerate(owner_steps(rep), 1):
        print(f"  {i}. {s}")
    print(f"\nResult: {'READY' if rep['ready'] else 'NOT READY'}")
    return 0 if rep["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
