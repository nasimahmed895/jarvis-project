#!/usr/bin/env python3
"""Build a source release tarball from COMMITTED code only.

    python3 scripts/package_release.py                 # -> dist/jarvis-<version>-<sha>.tar.gz (+ .sha256)
    python3 scripts/package_release.py --out /path/to/dir --ref v0.5.0

The archive comes from `git archive <ref>`, so untracked and ignored files
(config/api_keys.json, memory/*.sqlite, .env, certificates...) can never be
included. As defence in depth the result is then filtered and verified:

  * any secret-bearing path (core.release_safety.is_secret_path) in the
    committed tree is a hard FAILURE - it means a secret was committed;
  * user-data files under memory/ that happen to be tracked (e.g. runtime
    state) are dropped from the release and listed;
  * the final tarball is re-read and must contain no config/api_keys.json,
    no memory/ data and no .env, and no absolute or '..' paths.

A <name>.sha256 file (`shasum -a 256 -c` compatible) is written next to it.
Not built here: a py2app / .app bundle (future work).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import re
import subprocess
import sys
import tarfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import release_safety as _rs  # noqa: E402
from core import version as _v  # noqa: E402

_VERSION_LINE = re.compile(r'^__version__ = "([^"\r\n]*)"', re.MULTILINE)
_SAFE_REF = re.compile(r"^[A-Za-z0-9._/@^~-]{1,100}$")


class PackageError(Exception):
    pass


def _git(root: Path, *args: str, binary: bool = False):
    cp = subprocess.run(["git", "-C", str(root), *args], capture_output=True, timeout=300)
    if cp.returncode != 0:
        raise PackageError(f"git {args[0]} failed: {cp.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return cp.stdout if binary else cp.stdout.decode("utf-8", "replace").strip()


def _release_version(root: Path, ref: str) -> tuple[str, bool]:
    """Version recorded IN the ref; falls back to the working tree's
    core/version.py (flagged) when the ref predates core/version.py."""
    try:
        m = _VERSION_LINE.search(_git(root, "show", f"{ref}:core/version.py"))
        if m and _v.is_valid(m.group(1)):
            return m.group(1), True
    except PackageError:
        pass
    return _v.__version__, False


def _strip_prefix(name: str, prefix: str) -> str:
    return name[len(prefix):] if name.startswith(prefix) else name


def forbidden_reason(rel: str) -> str | None:
    """Why `rel` (path relative to the project root) must not ship, or None."""
    p = PurePosixPath(rel)
    if rel.startswith("/") or ".." in p.parts:
        return "unsafe path"
    if _rs.is_secret_path(rel):
        return "secret file"
    if _rs.is_memory_data(rel):
        return "memory/ user data"
    return None


def verify_release(tarball: Path | str, prefix: str | None = None) -> list[str]:
    """Return a list of problems found in a built release (empty = clean)."""
    problems = []
    with tarfile.open(tarball, "r:gz") as tar:
        for m in tar.getmembers():
            name = m.name
            if prefix is not None:
                if not (name == prefix.rstrip("/") or name.startswith(prefix)):
                    problems.append(f"{name}: outside the release prefix")
                    continue
                name = _strip_prefix(name, prefix)
            if not name or m.isdir():
                continue
            why = forbidden_reason(name)
            if why:
                problems.append(f"{name}: {why}")
            if m.islnk() or (m.issym() and (m.linkname.startswith("/") or ".." in m.linkname.split("/"))):
                problems.append(f"{name}: link points outside the release")
    return problems


def build_release(out_dir: Path | str, root: Path | str | None = None, ref: str = "HEAD") -> dict:
    root = Path(root) if root is not None else ROOT
    if not _SAFE_REF.match(ref) or ref.startswith("-"):
        raise PackageError(f"invalid ref {ref!r}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    sha = _git(root, "rev-parse", "--short=10", f"{ref}^{{commit}}")
    version, from_ref = _release_version(root, ref)
    stem = f"jarvis-{version}-g{sha}"
    prefix = f"{stem}/"
    raw = _git(root, "archive", "--format=tar", f"--prefix={prefix}", ref, binary=True)

    dropped, fatal = [], []
    tarball = out / f"{stem}.tar.gz"
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as src, \
            tarfile.open(tarball, "w:gz") as dst:
        for m in src.getmembers():
            rel = _strip_prefix(m.name, prefix)
            if m.isdir() or not rel:
                dst.addfile(m)
                continue
            why = forbidden_reason(rel)
            if why == "memory/ user data":
                dropped.append(rel)
                continue
            if why:
                fatal.append(f"{rel}: {why}")
                continue
            dst.addfile(m, src.extractfile(m) if m.isfile() else None)
    if fatal:
        tarball.unlink(missing_ok=True)
        raise PackageError("committed tree contains files that must never ship "
                           f"(revoke/rotate and remove them from git history): {fatal[:10]}")
    problems = verify_release(tarball, prefix)
    if problems:
        tarball.unlink(missing_ok=True)
        raise PackageError(f"release verification failed: {problems[:10]}")

    digest = hashlib.sha256(tarball.read_bytes()).hexdigest()
    sha_file = out / f"{tarball.name}.sha256"
    sha_file.write_text(f"{digest}  {tarball.name}\n", encoding="utf-8")
    return {"tarball": str(tarball), "sha256_file": str(sha_file), "sha256": digest,
            "version": version, "version_from_ref": from_ref, "commit": sha, "ref": ref,
            "dropped_memory_files": dropped}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(ROOT / "dist"), help="output directory (default: dist/)")
    ap.add_argument("--ref", default="HEAD", help="git ref to package (default: HEAD)")
    a = ap.parse_args(argv)
    try:
        r = build_release(a.out, ROOT, a.ref)
    except (PackageError, OSError, subprocess.SubprocessError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"Release : {r['tarball']}")
    print(f"SHA-256 : {r['sha256']}  ({r['sha256_file']})")
    print(f"Version : {r['version']} @ {r['commit']}")
    if not r["version_from_ref"]:
        print("WARNING : core/version.py is not committed at this ref; the name uses the "
              "working-tree version")
    for d in r["dropped_memory_files"]:
        print(f"Dropped tracked runtime data: {d}")
    print("Verified: no config/api_keys.json, no memory/ data, no .env, no secret files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
