# TEST_REPORT (2026-11-30)

## Results (run from `/Users/pcm1-v4/Desktop/root/project/jarvis-dev`)
| Stage | Command | Result |
|---|---|---|
| Original code + restored tests (baseline) | `python3 -m pytest` | 792 passed, **1 failed** (predictor calendar drift), 3 skipped |
| After cycle-1 (predictor fix, safety, providers) | same | 909 passed, 4 skipped, 0 failed |
| After cycle-2 units (approvals, goals, task engine) | same, run twice | 1202 passed, 4 skipped, 0 failed |
| After goal delegation + outcome-anchored rule | same, run twice | **1277 passed, 4 skipped, 0 failed**, identical both runs; `tests/e2e` stable over 3 extra runs |

| **Cycle 2** (hardening, +128 tests) | `python3 -m pytest -o addopts="--strict-markers"` ×3 | **1405 passed, 13 skipped, 0 failed**, identical 3 runs; e2e dir stable over 8 extra loops |

Cycle-2 detail: `test_trust_mode` 19 · `test_finance_crm_gating` 27 · `test_goal_cancellation` (e2e) 18 · `test_goal_real_actions` (e2e) 9 · `test_goal_via_router` (e2e) 5 · `test_provider_runtime` 12 · `test_file_controller_protected` 13 · `test_cycle2_review_fixes` 24 · live (opt-in) 9. Regression value proven by running the new tests against old code: trust 15/19 fail, finance/crm 24/27 fail, cancel-path tests time out / fail. Live results and real defects found: `.claude/project/reports/CYCLE2_REPORT.md` §4. Skips now 13 = 4 old + 9 live (need `JARVIS_LIVE=1` + keys).

Skips (4, before cycle 2): 3 pre-existing; 1 live-network provider smoke test (requires `OPENAI_API_KEY`).
Test files: ~125 (104 restored + new, incl. `tests/e2e/`). New tests this effort: ~485 (suite grew 792 → 1277).
During unit work one test (`test_confirm::test_resolve_notifies_jarvis_when_user_confirms`) failed only in full-suite runs (state leak while U1 was mid-work); fixed by U1's autouse queue-isolation fixture; confirmed green in two consecutive full runs after all units merged.

## Independent checks by the orchestrator (not written by the implementing agents)
1. **Provider smoke** (10 checks, fake adapters): fallback, context carried across provider switch, key redacted from error and usage log, prompts absent from usage log, cross-verify disagree keeps first answer, solo → unverified, budget=0 blocks before call, rotation, session deletion. All pass.
2. **Cross-unit e2e** (real `TaskWorker` + real `confirm` + durable queue + `GoalStore`/`verify_goal`, fake dispatcher, tmp DBs): approve path → step awaiting → dependent blocked → approve → action runs → both steps done → task done; deny path → action not run, step failed, dependent cancelled, task failed, no replan; goal with file+result evidence → COMPLETED; same goal with evidence missing → failed. All pass. (First run failed because my harness gave the worker a different queue file than `confirm` used — harness error, not a defect; recorded because it shows the worker and confirm **must share one queue**.)
3. Import check of all modified modules; CRLF audit (agents had stripped CRLF from 4 files in cycle 1 — caught and restored; cycle 2 files all LF as originally); secret grep of new modules (no key literals, no `api_keys.json` reads).

4. **Weak-criteria probe (found a real hole):** a goal whose only criterion was `result_not_empty` or `result_contains "ok"` was accepted and could reach COMPLETED on any tool output. Fixed at the single gate (`goals.can_complete`): at least one verified outcome-anchored criterion (file/URL/page/exit code/independent judge) is now required; 14 new tests; report states why a run was not accepted.
5. Headless `import main` OK (`QT_QPA_PLATFORM=offscreen`); real action discovery finds the `goal` tool (54 tools); `goal.delegate` = LVL2, `goal.status/report/list` = LVL1.

## Not tested / gaps
- **App never launched; voice model has never called the `goal` tool.** Whether the live model uses it sensibly is unknown.
- Criteria are proposed by the same model that executes (owner can supply them); the outcome-anchored rule limits but does not eliminate self-serving criteria.
- No live provider call; no real HUD/Mail.app/pyautogui; no browser verifier kinds (`url_*`, `page_contains`) against a real browser; app never launched.
- Confirm→worker linking uses a contextvar with a heuristic fallback (newest unlinked queue row) when a dispatcher hops threads; ambiguity with several simultaneous gated steps is only partly covered.
- After app restart a pending approval cannot be approved (callable lost) — it expires and the step fails (by design, untested end-to-end through main.py).
- Goal-criteria and judge prompts were only exercised with fakes.
- CI config unchanged (Ubuntu, py3.11/3.12, 5-package subset) — new tests use stdlib/sqlite only but CI has not been run.
