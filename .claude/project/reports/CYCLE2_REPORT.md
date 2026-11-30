# Cycle 2 Report — Goal Acceptance Engine: operational and safe

Branch `dev/cycle-2-hardening` (from `dev/cycle-1` @ 0a5a842) · 10 commits · 45 files · +2958/−195.
Protected original `jarvis-project` (agentick-mode @ 38fa749): **untouched** (`git status` clean, same HEAD; only its `config/api_keys.json` was *read* in memory for the live test, with the owner's permission).
Plan: `.claude/project/CYCLE2_PLAN.md`. Raw live evidence: `.claude/project/reports/live_evidence.jsonl`.

Status labels: **VERIFIED** (automated test, fakes) · **LIVE-TESTED** (real provider call observed) · **NOT LIVE-TESTED**.
The app itself (voice, HUD, Mac control, browser) was **never launched** this cycle; "wired" means present in `main.py` and import-verified headless.

## 1. Scoreboard against the acceptance criteria

| # | Goal | Result | Evidence |
|---|---|---|---|
| S1 | Trust mode cannot be self-granted, is consent-only, ignored in unattended steps | **DONE — VERIFIED** | 19 tests in `test_trust_mode.py` (15 fail on old code) + trust cases in the review-fix file |
| S2 | Finance/CRM destructive actions + payments always pass the HUD | **DONE — VERIFIED** | 27 tests on stored data (24 fail on old code); real handlers e2e through the real `ActionRegistry` |
| S3 | Cancellation lifecycle + immediate goal reconciliation | **DONE — VERIFIED** | 18 e2e tests (real worker/stores); 4 verified failing on the old commit in a throw-away worktree |
| G1 | Real provider router wired into independent verification | **DONE — WIRED + VERIFIED; independence NOT LIVE-TESTED** | `core/providers/runtime.py`, `main.py` (CRLF kept), 12 unit + 5 router-driven e2e |
| G2 | Verify acceptance, execution, evidence-based completion, restart recovery, cancellation, failure handling | **DONE — VERIFIED** (fakes) and partly **LIVE-TESTED** (Gemini) | see §4 |
| L1/L2 | Live-model tests | **PARTIAL — Gemini only** | 1 provider available; independent-judge test could not run (skipped, not faked) |
| — | Keep suite green, add regression tests | **DONE** | 1277 → **1405 passed**, 13 skipped (4 old + 9 live), 0 failed; 3 consecutive full runs identical |

## 2. What was wrong (verified by reading code, then by failing tests)

1. The model could enable trust mode itself (`browser_control trust_me on`), and trust skipped the HUD for **shell, python_exec, email send, form fills**. Remote dashboard commands reach all of these.
2. `finance`/`crm`/`payment` never called the gate: delete expense / pay bill / delete contact / confirm payment ran for the voice model, worker steps and goal runs. `confirmed_by` was a model-written string.
3. `cancel_task` only flipped rows: running steps kept running and could flip back to *done*; a task with done + cancelled steps was finalised **done**; a cancelled task's parked approval still ran its action when clicked; the owning goal stayed `executing` until a restart. Three cancel entry points (agent tool, dashboard stop) shared this.
4. `router_provider=None` in `main.py`: judged criteria could never be verified in the app.
5. `main._agent_dispatch` used `run_in_executor`, which drops contextvars — the "this is an unattended step" marker never reached tool threads in the real app (would have silently voided S1's step rule).

## 3. What changed

**Trust (S1)** — `actions/browser_control.py`, `shell.py`, `python_exec.py`, `email_manager.py`, `core/confirm.py`
- Trust = first-touch consent for browser/camera/screen only. Everything that acts keeps its HUD gate.
- `trust_me on` / `trust_site` need a HUD confirmation (refused headless and in worker steps). Turning trust **off** stays free.
- Trust ignored in worker steps (`confirm.in_autonomous_step()`), leaves no lasting consent grant, `trust_*` actions no longer demand browser consent first.
- **Behaviour change you should know about:** with trust on, shell / python / email-send / fill_form now prompt every time (they previously ran silently). This is the intended fix; tests that encoded the bypass were rewritten, not loosened.

**Approvals (S2)** — `core/approval.py::require()`, `actions/finance|crm|payment.py`
- One enforcement point: LVL3 verbs park behind the HUD, fail closed headless. HUD text comes from the DB record, not the model. Payment approval is bound to a snapshot of the intent; unknown payment action = LVL3; `confirmed_by` is no longer proof.
- Same class of gap closed for `code_helper run/build/screen_debug` and `dev_agent` (write-then-run was a way around the shell gate) and `file_controller` can no longer touch `core/ actions/ plugins/ memory/ config/ dashboard/`, root scripts, `*.sqlite*`, credential dirs, or delete/move/rename the project or any ancestor.

**Cancellation (S3)** — `core/tasks.py`, `worker.py`, `confirm.py`, `approval_queue.py`, `goal_runner.py`, `actions/goal.py`
- `cancel_task`: idempotent, never rewrites a finished task, sticky `cancelled`, cancel hooks. Worker stops in-flight dispatch, discards late results, never dispatches a step cancelled in between. Approvals of the step (all of them, incl. ones raised from inside a confirmed action) are revoked; a late click runs nothing; a tool thread that outlives the cancel cannot raise a new approval.
- New run status/label **CANCELLED** (evidence still listed; never reported COMPLETED). `goal cancel <id>` action. Goal closes immediately (no restart); restart `reconcile()` also closes goals cancelled while the app was down.
- Behaviour change: an owner-cancelled goal whose criteria all hold is now `CANCELLED` (the old test pinned `COMPLETED`); a task that already finished on its own and is "cancelled" afterwards keeps its real outcome.

**Router (G1)** — `core/providers/runtime.py`, `main.py`
- Lazy shared router; executor identity = `gemini` (the Gemini-driven app). The app's own Gemini key is bridged in-process only (env never written); Anthropic/OpenAI keys come from the real environment only. With only Gemini configured, judged criteria are honestly capped at PARTIAL.

## 4. Live evidence (real calls, real worker, real stores; only the key was the owner's)

Gemini only (Anthropic/OpenAI: no key; `openai` SDK not installed). Total spend ≈ **$0.01** (cap $0.50). Key never printed, never written; scanned: not in output, evidence log, working tree or git history.

| Test | Result | Observed |
|---|---|---|
| L1 real call | **PASS** | `gemini-2.5-flash` (model id valid), 1.36 s, 13→19 tokens, $0.00005 |
| L1 JSON mode | **PASS** | parseable JSON |
| L1 criteria derivation | **PASS** | 2 criteria (1 deterministic + 1 judged), 0 rejected, 7.5 s |
| L1 single provider | **PASS** | judged verdict labelled `same-provider`, capped |
| L2 goal, lying tool | **PASS** | real planner → tool claims success → no file → goal `failed`, never COMPLETED |
| L2 goal, happy path | **PASS** (final run) | real plan → `write_file` ran → `c1` verified by code (`file_exists`, 17 bytes) → `c2` judged `verified/same-provider` → goal `partial` (honest cap) |
| L1 independent judge (true/false statement) | **SKIPPED — NOT LIVE-TESTED** | needs 2 providers |

Real defects live testing found (mocks could not):
- Judge budget 400 tokens: Gemini 2.5 "thinking" ate it and truncated every verdict → every judged criterion was `unverified`. Fixed (`JUDGE_MAX_TOKENS=2048`) and re-verified live.
- Free-tier Gemini 429 (≈5 calls/min) and a 503 "high demand" occurred; the engine behaved correctly (`manual_required` / `unverified`, never invented), but a hard-quota provider will make long goals flaky.
- `delegate()` can return after a fast goal has already finished; the reply said "could not be started" (fixed) and two of my assertions assumed otherwise (fixed).

## 5. Independent reviews (read-only agents) and what they found
Code review + security audit of the diff produced 3 high/medium and ~10 low/medium findings; all fixed and each has a regression test (`test_cycle2_review_fixes.py`, 23 tests): late approval after cancel; nested approval losing its step link; cancel revoking an unrelated owner approval; cancelled step still dispatched; double terminal fire; trust consent leak; `set_task_status(cancelled, result)` rewriting a finished result; goal cancel on an already-ended task; payment "Confirmed" for non-prepared intents; replan after cancel; `code_helper`/`dev_agent` ungated execution; project code writable via `file_controller`.

## 6. Failed / flaky during the cycle (all resolved)
- `test_a_happy_path` flaked once in ~10 full runs: race in the test (`delegate()` returned `verifying`). Found by looping the suite, fixed, 8× e2e loop then 3× full suite clean. A second race in my own new router test was caught by the same loop and fixed.
- I committed once with 2 failing tests (a shell `&&` masked the exit code); fixed in the next commit — noted for honesty.
- Two of my own edits stripped CRLF/lost edits (stash apply; Python rewrite). Caught by `git diff --stat` / the existing CRLF test; no CRLF damage remains.

## 7. Remaining limitations (not fixed)
- **Independent verification is not live-demonstrated**: needs a second provider key (Anthropic/OpenAI). Until then in the real app judged criteria cap at PARTIAL, and only deterministic outcome criteria (file/URL/page/exit) can reach COMPLETED.
- App never launched: voice model has never called `goal`; HUD button path, Mail, pyautogui untested. The HUD-click → `confirm.resolve` path is tested with the real function but not with the Qt UI.
- **Confirmation spoofing via the model's own click tools** (computer_control / pyautogui clicking the HUD button) — unverified, unmitigated.
- A blocking tool already mid-call cannot be interrupted (its result is discarded, its side effect may have happened). Gated actions are protected; ungated ones are not.
- A refused tool (headless) returns a plain string, so its step is `done`; only goal-level verification stops it counting as success.
- `confirm`/approval is process-local: after an app restart a pending approval expires (safe, but the step fails and needs a re-delegate).
- Other open items from SECURITY_REPORT: dashboard token lifetime/revoke, `/auto-login`, AES-CBC without MAC, `installer.py` unpinned pip, plugin/action loaders exec any `.py`, plaintext `api_keys.json`, prompt-injection from web/CRM/email text, `trust_site` host not validated, `fill_form` HUD text shows only a field count.
- Gemini default model `gemini-2.5-flash` confirmed; Anthropic/OpenAI model ids and all prices remain unverified.
- Disk 96 % full; Python 3.14 untested in CI.

## 8. Recommended next goals
1. **Second provider, live**: one Anthropic (or OpenAI) key → run `tests/live` fully; the independent-judge true/false test is the single most important unproven claim.
2. **Launch the real app once** (owner present): call `goal delegate` by voice; confirm the HUD approve/deny/cancel path end to end; record observed behaviour.
3. Close the click-spoofing hole: HUD confirm must only accept input from the Qt widget (e.g. event provenance / require physical key chord), and block computer_control from targeting the HUD window.
4. Make tool refusal a first-class result (`REFUSED` sentinel) so a refused step is `failed`, not `done`.
5. Provider resilience: honour Gemini 429 `retry-after`, add per-model fallback (flash-lite), so goals survive free-tier quotas.
6. Persist approvals across restart (re-hydrate a safe, re-validatable approval instead of expiring).
7. Only then start the Business Manager (still design-only), on top of the now-gated finance/CRM.

## 9. How to reproduce
```
python3 -m pytest -o addopts="--strict-markers"            # 1405 passed, 13 skipped
# live (spends real credit; key read from env or JARVIS_LIVE_ENV_FILE):
JARVIS_LIVE=1 JARVIS_LIVE_ENV_FILE=~/keys.env python3 -m pytest tests/live -v -rs
```
