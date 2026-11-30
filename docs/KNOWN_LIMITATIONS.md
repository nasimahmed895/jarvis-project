# KNOWN_LIMITATIONS (2026-11-30)

- **Only goal delegation is wired into the app** (8 lines in `main.py`, import-verified, never run live). The provider router is still unwired (`router_provider=None`), so judged criteria cannot be verified in the app and a goal with one is at best PARTIAL. No end-user improvement is claimed until it is exercised live.
- **No live testing:** the app (voice, UI, Mac control, browser) was never launched in this effort; no provider API was called (no keys). Model ids/prices in `core/providers` are unverified guesses.
- Provider "verify" sends the question + answer to a second vendor (privacy trade-off).
- Circuit-breaker/latency state is in-memory only.
- New fail-closed gates make headless/CLI/dashboard-only runs refuse shell/python/email/send/desktop-exec/browser-sensitive actions (they used to run).
- Browser `_gate_permission` still grants implicitly headless (an existing test depends on it).
- Business Manager, Digital Operator, Android client, role registry: **design only / not implemented**. All business/social/website connectors: `not_implemented`.
- No offline voice mode; local STT/TTS modules are dead code; no voice barge-in; global push-to-talk is Windows-only.
- Memory/context are Gemini-dependent (embeddings, resumption handle); only the new neutral store is provider-agnostic and it is unwired.
- Disk 96% full; free space (9.3 GB) limits local model downloads.
- Test suite deletion in `38fa749` unexplained; restored only in the dev branch.
- Python 3.14 is untested in CI (CI: 3.11/3.12 on Ubuntu with a 5-package subset).
- No measured runtime numbers for the app (RSS, latency); only pytest figures.
