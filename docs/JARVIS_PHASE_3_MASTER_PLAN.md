# JARVIS Phase 3: Platform and Security Debt (Master Plan)

Branch `dev/phase-3`, cut from `dev/phase-2`. The Phase 2 review fixes were cherry-picked in, so no history was rewritten. Not merged, not pushed. Testing policy from the owner: targeted test files only; the full suite and full-app runs happen only on the owner's command.

| ID | Task | Decision / approach | Commit |
|---|---|---|---|
| P3-01 | macOS Keychain | Setup stores the keys in the Keychain (verified by read-back) and leaves them out of the file. With no Keychain, the file is written 0600 and any stale Keychain copy is cleared. Lookup order: env → Keychain → file. Migration is copy + verify first; `--remove-plaintext` is a separate, explicit owner step; `--restore` rolls back | `890b7f0` |
| P3-02 | Dashboard tokens out of URLs | WebSocket auth by first message; single-use 60 s download tickets bound to a file name | `a76f4d7` |
| P3-03 | `main.py` refactor | Extracted `DispatchMixin` and `lifecycle` into `core/runtime/` with unchanged behaviour. **A larger split was deliberately not done**: the 3.4k-line voice session class cannot be validated without a live run | `4144767` |
| P3-04 | Headless self-test | `scripts/selftest.py`: 11 checks, JSON or brief output, exit code; no HUD, network, LLM or desktop input | `49bdef0` |
| P3-05 | CI | macOS-14 arm64 × Python 3.12/3.13/3.14; `pip check`, ruff correctness lint, self-test, full suite | `653d7e6` |
| P3-06 | Memory / resources | Measured per-module costs; NVIDIA probe skipped on the Mac; guard tests for no background threads at import and a 300 MB budget for core + tools | `6fa5679` |
| P3.6 | Dead code | 4 unreferenced core modules and a stale HTML backup moved to `experimental/` | `28adc30` |
| P3.7 | Memory | Semantic backfill of older memories (bounded, periodic) and a provider-neutral embedder seam. Mid-session refresh deferred (needs the live session) | `5ebf038` |
| P3.8 | Router for the planner | The seam uses the shared app router (fixes an env-only key bug). Automatic: the router is used when 2+ providers have keys; an explicit setting wins | `c1869e8` |
| P3.9 | Periodic reflection | Scheduler maintenance hooks; reflection checked hourly (20 h cooldown) | `b627a33` |
| P3-07 | Security review | Independent review of `dev/phase-2..dev/phase-3` | see the security audit |

Out of scope / deferred:
- Splitting `ui.py` (8.5k lines). It is UI-heavy and only verifiable live.
- Mid-session memory refresh.
- Live CI runs: nothing was pushed, so CI has not run.
