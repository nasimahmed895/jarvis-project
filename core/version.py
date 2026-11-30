"""
core/version.py - THE single source of truth for the JARVIS release version
(Phase 5 / P5-06).

  __version__    the application version, Semantic Versioning 2.0.0
                 (MAJOR.MINOR.PATCH[-PRERELEASE][+BUILD]). Change it ONLY with
                 ``python3 scripts/bump_version.py`` so it stays valid.
  DATA_VERSION   the on-disk data layout version (memory/ + config/). Bump it
                 together with a new entry in ``core.migrations.MIGRATIONS``
                 whenever a stored format changes.

Everything else (backups, release tarball names, upgrade checks) reads these
constants; nothing else hard-codes a version.

Pure stdlib, no side effects on import.
"""
from __future__ import annotations

import re
from typing import NamedTuple

__version__ = "0.5.0-dev"

#: Data/schema version of memory/ and config/. Version 1 = the Phase 0-5
#: layout (one SQLite file per store under memory/, JSON state files,
#: config/api_keys.json + optional config/providers.json).
DATA_VERSION = 1

#: Supported interpreter range (mirrors setup.py MIN_PY / MAX_PY).
MIN_PYTHON = (3, 11)
MAX_TESTED_PYTHON = (3, 13)

# semver.org's official regular expression (numeric identifiers without
# leading zeros, dot-separated pre-release and build identifiers).
_SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?$"
)

BUMP_PARTS = ("major", "minor", "patch", "release")


class Version(NamedTuple):
    major: int
    minor: int
    patch: int
    prerelease: str = ""
    build: str = ""

    def __str__(self) -> str:
        s = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            s += f"-{self.prerelease}"
        if self.build:
            s += f"+{self.build}"
        return s


def parse_version(text: str) -> Version:
    """Parse a semver string. Raises ValueError on anything invalid."""
    if not isinstance(text, str):
        raise ValueError("version must be a string")
    m = _SEMVER_RE.match(text.strip())
    if not m:
        raise ValueError(f"not a valid semantic version: {text!r}")
    return Version(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                   m.group(4) or "", m.group(5) or "")


def is_valid(text: str) -> bool:
    try:
        parse_version(text)
        return True
    except ValueError:
        return False


def _cmp_prerelease(a: str, b: str) -> int:
    # semver §11: a version WITHOUT a pre-release has higher precedence.
    if a == b:
        return 0
    if not a:
        return 1
    if not b:
        return -1
    for x, y in zip(a.split("."), b.split("."), strict=False):
        if x == y:
            continue
        xn, yn = x.isdigit(), y.isdigit()
        if xn and yn:
            return -1 if int(x) < int(y) else 1
        if xn != yn:                       # numeric < alphanumeric
            return -1 if xn else 1
        return -1 if x < y else 1
    la, lb = len(a.split(".")), len(b.split("."))
    return (la > lb) - (la < lb)


def compare_versions(a: str | Version, b: str | Version) -> int:
    """-1 / 0 / 1 by semver precedence (build metadata ignored)."""
    va = a if isinstance(a, Version) else parse_version(a)
    vb = b if isinstance(b, Version) else parse_version(b)
    ca, cb = va[:3], vb[:3]
    if ca != cb:
        return -1 if ca < cb else 1
    return _cmp_prerelease(va.prerelease, vb.prerelease)


def bump(text: str, part: str, pre: str = "") -> str:
    """Return the bumped version.

    major / minor / patch increment that field, zero the lower ones and drop
    any pre-release; ``release`` drops the pre-release only (0.5.0-dev ->
    0.5.0). ``pre`` (e.g. "dev", "rc.1") is then appended as the new
    pre-release label. Build metadata is always dropped."""
    v = parse_version(text)
    if part == "major":
        out = Version(v.major + 1, 0, 0)
    elif part == "minor":
        out = Version(v.major, v.minor + 1, 0)
    elif part == "patch":
        out = Version(v.major, v.minor, v.patch + 1)
    elif part == "release":
        if not v.prerelease:
            raise ValueError(f"{text} is already a release version")
        out = Version(v.major, v.minor, v.patch)
    else:
        raise ValueError(f"unknown part {part!r}; use one of {BUMP_PARTS}")
    if pre:
        out = out._replace(prerelease=pre)
    result = str(out)
    parse_version(result)                  # validates the pre-release label
    return result


def version_info() -> dict:
    return {"version": __version__, "data_version": DATA_VERSION}
