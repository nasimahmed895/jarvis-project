#!/usr/bin/env python3
"""Move API keys from config/api_keys.json into the macOS Keychain.

    python3 scripts/migrate_keys_to_keychain.py                 # copy + verify only
    python3 scripts/migrate_keys_to_keychain.py --remove-plaintext
    python3 scripts/migrate_keys_to_keychain.py --restore       # rollback

Step 1 copies each secret field into the keychain and verifies it by reading
it back; the plaintext file is NOT changed. Only `--remove-plaintext` (an
explicit owner decision) then deletes the verified fields from the file,
which stays owner-only (0600). `--restore` writes the keychain values back
into the file. No key is ever printed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import secrets  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--remove-plaintext", action="store_true")
    g.add_argument("--restore", action="store_true")
    ap.add_argument("--config", default=str(secrets.CONFIG_PATH))
    a = ap.parse_args(argv)
    if secrets._try_keyring() is None:
        print("No OS keychain is reachable; nothing was changed.")
        return 2
    path = Path(a.config)
    if a.restore:
        rep = secrets.restore_to_file(path)
    else:
        rep = secrets.migrate_plaintext(path, remove=a.remove_plaintext)
    print(json.dumps(rep, indent=2))           # field NAMES only, never values
    return 1 if rep.get("failed") else 0


if __name__ == "__main__":
    raise SystemExit(main())
