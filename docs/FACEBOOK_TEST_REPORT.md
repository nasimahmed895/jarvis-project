# Facebook Test Report

Date: 2026-12-01 · Branch `dev/facebook-p0` · Python 3.14.0 · macOS (Darwin 27.2)

## Baseline (clean export of HEAD 48ac171, before any change)

`python3 -m pytest -o addopts="" -q` → **2614 passed, 36 skipped, 0 failed**.
`scripts/selftest.py --brief` → PASS 11/11 (68 actions). `scripts/validate_config.py` → OK, 2 warnings (Python 3.14 newer than tested; plaintext Gemini key in config/api_keys.json — pre-existing).

## After this change

| Gate | Result |
|---|---|
| Full suite | **2702 passed, 35 skipped, 0 failed** (+88 passing) |
| `tests/unit/test_facebook.py` | 72 passed |
| `tests/unit/test_central_policy.py` (SELF_GATED pin incl. facebook.publish/resolve) | passed |
| `tests/contract/test_tool_registry_doc.py` | passed after regenerating `docs/JARVIS_TOOL_REGISTRY.md` |
| `scripts/selftest.py --brief` | PASS 11/11, 69 actions, 141 MB RSS |
| CI lint `ruff==0.17.6 check --select E9,F63,F7,F82 .` | All checks passed |
| `ruff --select F` on new files | All checks passed |
| Independent code review (read-only agent) | 15 findings (0 critical, 1 high, 4 medium) — all fixed, regression tests added |
| Independent security audit (read-only agent) | 14 findings (0 critical) — 12 fixed; 2 need owner decision (see Security Design) |

Skipped count moved 36 → 35; not investigated (no skip markers were added or removed by this change).

## What the Facebook tests cover

Mocked Meta (recorded responses, in-memory Keychain, sandbox Pages); no network:
OAuth helpers (state, scope, no secret in URL, code + long-lived exchange,
declined permissions dropped, fixed-port loopback); client (header auth,
appsecret_proof, path-segment injection, version format, GET retry, POST never
retried, unknown vs definite errors, token/rate/permission mapping, redaction,
cursor pagination); provider (local permission check before network, expired
token, CREATE_CONTENT task, refresh_pages keeps tokens in Keychain, no
plaintext fallback, revoke); store (atomic single-use claim under 8 threads,
identical text and hourly cap under concurrency, guarded transitions, crash
recovery lease, resolve); tool (fail-closed headless, HUD content, publish +
verification, duplicate, changed-after-shown, emergency stop, unknown outcome
lock + resolve, definite failure, read-only role, hourly cap, dry-run default
sends nothing, live path, dry-run switched while pending, follow-up read
crash still reports success, link validation, bidi/zero-width escaping);
policy (levels, DELEGATE, never remembered, taint); config (dry-run only off
on explicit false, `save_config` keeps other keys); connect script refuses
without Keychain; `standing_excluded_hosts`.

## Not executed

- Any call to the real Meta Graph API (no owner app / test Page in this session).
- Real HUD rendering of long / bidi text.
- Voice commands (Bangla/English) end to end.
- `connect_meta.py` interactive flow.
All tracked as V-FB-01…07 in `docs/JARVIS_VALIDATION_REGISTER.md`.
