# JARVIS Phase 3 Completion Report: Platform and Security Debt

Branch `dev/phase-3` (from `dev/phase-2`; the Phase 2 review fixes were cherry-picked). Not merged, not pushed.

| ID | Task | Status | Evidence |
|---|---|---|---|
| P3-01 | macOS Keychain | IMPLEMENTED · UNIT TESTED · SECURITY REVIEWED · HARDWARE VALIDATION PENDING (real Keychain prompt) | `test_keychain_secrets.py`, `test_phase3_security_review.py` |
| P3-02 | Dashboard token security | IMPLEMENTED · UNIT TESTED (TestClient on the real app) · SECURITY REVIEWED | `test_dashboard_security.py` |
| P3-03 | `main.py` refactor | IMPLEMENTED · UNIT TESTED (partial by design; see master plan) | `core/runtime/*`; the dispatch harness uses the real mixin |
| P3-04 | Headless self-test | IMPLEMENTED · UNIT TESTED; run locally: 11/11 ok | `scripts/selftest.py`, `test_selftest.py` |
| P3-05 | macOS CI | IMPLEMENTED; **never run** (nothing pushed). The lint step passes locally | `.github/workflows/macos.yml`, `test_ci_config.py` |
| P3-06 | Memory / resources | IMPLEMENTED · UNIT TESTED; component measurements in the performance report; whole-app RSS **not measured** | `test_resource_footprint.py` |
| P3.6 | Dead code | IMPLEMENTED | `experimental/` |
| P3.7 | Memory backfill / embedder seam | IMPLEMENTED · UNIT TESTED; mid-session refresh DEFERRED | `test_memory_backfill.py` |
| P3.8 | Router for the planner (automatic, consent-based) | IMPLEMENTED · UNIT TESTED | `test_llm_seam.py` |
| P3.9 | Periodic reflection | IMPLEMENTED · UNIT TESTED | `test_scheduler_goals.py` |
| P3-07 | Security review | DONE: 0 critical, 0 high, 3 medium, 7 low, all fixed (CI SHA pinning open) | `JARVIS_PHASE_3_SECURITY_AUDIT.md` |

## Testing
Owner policy: targeted tests only, with no full suite or full app unless asked. The last broad targeted run covered the contract suite, all e2e tests, the provider tests, every security-review regression file and the import smoke: **780 passed, 22 skipped, 0 failed**. The Phase 3 files themselves: 136 passed.

## Incident
A unit test printed the owner's real Gemini key while the new resolver was being added (details in the security audit). The cause is fixed for the whole suite. **Rotating the key is recommended.**

## Pending real-Mac checks (validation register V3-xx)
V3-01 setup stores the key in the Keychain (macOS prompt) · V3-02 migrate `--remove-plaintext` and `--restore` on the real config · V3-03 phone dashboard: WebSocket first-message auth and ticket downloads · V3-04 `scripts/selftest.py` on the target Mac · V3-05 measured idle and active RSS of the full app · V3-06 first CI run on GitHub (3.12/3.13/3.14) · V3-07 planner via the router with a second provider key · V3-08 reflection and backfill after a day of uptime.
