#!/usr/bin/env python3
"""Store a provider API key in the macOS keychain (never on disk in plaintext).

    python3 scripts/set_provider_key.py anthropic     # prompts, input hidden
    python3 scripts/set_provider_key.py openai --remove

The key is read with getpass (not echoed, not in shell history) and is never
printed. JARVIS's provider router then finds it via core.providers.runtime.
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import secrets as _s  # noqa: E402

NAMES = {"anthropic": "anthropic_api_key", "openai": "openai_api_key"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("provider", choices=sorted(NAMES))
    ap.add_argument("--remove", action="store_true", help="delete the stored key")
    a = ap.parse_args(argv)
    kr = _s._try_keyring()
    if kr is None:
        print("No OS keychain is reachable (install 'keyring'); nothing was stored.")
        return 2
    entry = _s._API_KEY_PREFIX + NAMES[a.provider]
    if a.remove:
        try:
            kr.delete_password(_s._SERVICE_NAME, entry)
            print(f"Removed the {a.provider} key from the keychain.")
        except Exception:
            print(f"No {a.provider} key was stored.")
        return 0
    key = getpass.getpass(f"{a.provider} API key (input hidden): ").strip()
    if not key:
        print("Empty input; nothing was stored.")
        return 1
    kr.set_password(_s._SERVICE_NAME, entry, key)
    print(f"Stored the {a.provider} key in the keychain ({len(key)} characters).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
