# TEST_REPORT (2026-11-30)

## Results (run from `/Users/pcm1-v4/Desktop/root/project/jarvis-dev`)
| Stage | Command | Result |
|---|---|---|
| Original code + restored tests (baseline) | `python3 -m pytest` | 792 passed, **1 failed** (predictor calendar drift), 3 skipped |
| After cycle-1 (predictor fix, safety, providers) | same | 909 passed, 4 skipped, 0 failed |
| After cycle-2 units (approvals, goals, task engine) | same, run twice | **1202 passed, 4 skipped, 0 failed**, stable across both runs |

Skips (4): 3 pre-existing; 1 live-network provider smoke test (requires `OPENAI_API_KEY`).
Test files: 113 (104 restored + new). New tests this effort: ~410 (suite grew 792 → 1202).
During unit work one test (`test_confirm::test_resolve_notifies_jarvis_when_user_confirms`) failed only in full-suite runs (state leak while U1 was mid-work); fixed by U1's autouse queue-isolation fixture; confirmed green in two consecutive full runs after all units merged.

## Independent checks by the orchestrator (not written by the implementing agents)
1. **Provider smoke** (10 checks, fake adapters): fallback, context carried across provider switch, key redacted from error and usage log, prompts absent from usage log, cross-verify disagree keeps first answer, solo → unverified, budget=0 blocks before call, rotation, session deletion. All pass.
2. **Cross-unit e2e** (real `TaskWorker` + real `confirm` + durable queue + `GoalStore`/`verify_goal`, fake dispatcher, tmp DBs): approve path → step awaiting → dependent blocked → approve → action runs → both steps done → task done; deny path → action not run, step failed, dependent cancelled, task failed, no replan; goal with file+result evidence → COMPLETED; same goal with evidence missing → failed. All pass. (First run failed because my harness gave the worker a different queue file than `confirm` used — harness error, not a defect; recorded because it shows the worker and confirm **must share one queue**.)
3. Import check of all modified modules; CRLF audit (agents had stripped CRLF from 4 files in cycle 1 — caught and restored; cycle 2 files all LF as originally); secret grep of new modules (no key literals, no `api_keys.json` reads).

## Not tested / gaps
- No live provider call; no real HUD/Mail.app/pyautogui; no browser verifier kinds (`url_*`, `page_contains`) against a real browser; app never launched.
- Confirm→worker linking uses a contextvar with a heuristic fallback (newest unlinked queue row) when a dispatcher hops threads; ambiguity with several simultaneous gated steps is only partly covered.
- After app restart a pending approval cannot be approved (callable lost) — it expires and the step fails (by design, untested end-to-end through main.py).
- Goal-criteria and judge prompts were only exercised with fakes.
- CI config unchanged (Ubuntu, py3.11/3.12, 5-package subset) — new tests use stdlib/sqlite only but CI has not been run.
