# JARVIS — Development Cycle 1 Report (2026-11-30)

Status legend: **Completed** (executed + verified) · **Partial** · **Not implemented** · **Failed** · **Not tested**

## A. Executive summary
- Cycle 1 audited the whole project, created a verified backup + isolated worktree, restored the deleted test suite, and implemented two work units: (1) a provider-neutral multi-AI layer (`core/providers`, Claude / OpenAI / Gemini) and (2) high-severity safety fixes.
- Result: tests 792 pass + 1 fail → **909 pass, 4 skipped, 0 fail** (+117 tests). Original project untouched.
- **Not delivered / blocked:** the new router is **not wired into the running app**; **no live provider call was made** (no test API keys in environment); Phases 3–8 not started.
- Owner decisions needed: trust-mode policy; confirm test deletion (38fa749) was unintended; supply temporary Gemini key if live benchmarks are wanted.

## B. Original project audit (evidence: 3 read-only analyst reports, spot-verified by grep)
- ~57k LOC Python; entry `python main.py` (PyQt6 HUD + asyncio; daemon threads; FastAPI dashboard on 0.0.0.0:8000/8001). main.py 3.2k lines, ui.py 8.4k lines (monoliths).
- **Only Gemini is wired.** `core/llm_client.py` (Ollama/OpenAI/Anthropic) has zero callers (verified). Setup UI collects `llm_provider/llm_model/llm_api_key` but they are unused. `core/ai_adapters.py` is browser-selector data, not an LLM adapter.
- Voice = Gemini Live (cloud STT+TTS). `core/stt.py`, `core/tts.py` (Whisper/Vosk/Kokoro) have zero callers (verified). Wake word local (openwakeword). No voice barge-in. Global PTT hotkey is Windows-only.
- Memory: Fernet-encrypted `long_term.json`; sqlite stores; vectors (Gemini embeddings 3072-d, pure-Python cosine scan). Context continuity depends on Gemini resumption handle → not provider-neutral.
- Agents: planner (≤24 steps) + worker with repair/replan; verification optional and weak (unknown verifier kinds pass).
- Safety: confirm/approval layer exists but enforced in few places.
- Tests: HEAD commit 38fa749 deleted all 104 test files (message mentions only market tests).

## C. Architecture analysis
Single-vendor monolith: UI+voice+tools in `JarvisLive` (main.py). Tools dispatched by if/elif chain in `_execute_tool`; actions auto-discovered from `actions/`; plugins/MCP supported (MCP off: no config). Cloud-heavy → modest RAM; main cost is PyQt/avatar/Playwright.

## D. Feature evaluation (reading + tests; no live run of voice/UI performed)
| Area | State |
|---|---|
| Voice | Partial — works via Gemini Live (not run this cycle); no barge-in; no offline mode |
| Memory | Partial — encrypted store OK; forget left vector copy (now fixed); no provider-neutral store (now added, not wired) |
| Web research | Partial — Gemini grounding + DDG fallback; no source ranking; fact_check counts domains only |
| Computer control | Partial — real osascript/pyautogui/Playwright; send_message is keystroke macro |
| Multi-provider | Not present at runtime (now available as library) |
| Safety gates | Partial — see M |

## E. Market & technology research
See `research_architectures.md`. Conclusions: in-house adapters over official SDKs (LiteLLM had a reported March-2026 PyPI compromise — per cited vendor/Snyk posts, not independently verified); keep Gemini Live for voice (Pipecat is the upgrade path); whisper.cpp + mlx-audio Kokoro for offline speech; FastAPI on 127.0.0.1 behind `tailscale serve` for remote. No official M1-8GB realtime-factor numbers exist → must be benchmarked locally.

## F. Architecture changes
New `core/providers/` (adapters, router, guards, store, config, redact). Router modes: manual / auto (heuristic scoring) / rotation / fallback (bounded, circuit breaker) / cross-verify (second vendor, never overwrites first answer) + daily budget guard + usage log. Neutral `ConversationStore` (sqlite) with context-provider hook for memory.

## G. Files
Commits on `dev/cycle-1` (base tag `backup/pre-cycle-1`):
- `24c758d` restore tests+pytest.ini (104 files); `core/predictor.py`; untrack `memory/todos.sqlite`, journal jsonl.
- `0c417e1` safety: `actions/{send_message,shell,python_exec,email_manager,desktop,browser_control}.py`, `core/{vectors,grounded}.py`, `memory/memory_manager.py`, `tests/unit/test_safety_gates.py`.
- `9e672bc` providers: `core/providers/*.py` (11 files, 1,477 LOC), `config/providers.example.json`, `scripts/bench_providers.py`, `tests/unit/test_providers_*.py` + `_providers_fakes.py`, `.gitignore` (+`memory/journal/`, `config/.memory_key`).
- Uncommitted state docs: `.claude/project/{STATE,DECISIONS}.md`, `reports/*`.
Total vs backup tag (non-test, non-doc): 27 files, +1,762/−9.

## H. Implemented features
| Feature | Status |
|---|---|
| Provider adapters Claude/OpenAI/Gemini (mocked-transport tests) | Completed (unit-level) |
| Manual / auto / rotation / fallback / cross-verify / budget / breaker | Completed (unit-level + independent smoke) |
| Provider-neutral context store + deletion | Completed (unit-level) |
| send_message / desktop-exec confirmation gates; fail-closed shell/python/email/browser-sensitive | Completed (unit-level; not exercised against real HUD/Mail/pyautogui) |
| Forget cascades to vector index; vector delete/purge | Completed (unit-level) |
| Predictor calendar-drift bug; grounded `lstrip("www.")` bug | Completed |
| Wiring router into planner/worker/voice | **Not implemented** |
| Live Gemini/OpenAI/Claude calls, benchmarks | **Not tested** (no keys) |

## I. Testing results
- Baseline (orig code + restored tests): 792 passed, 1 failed, 3 skipped, 23.9 s.
- Now: **909 passed, 4 skipped, 0 failed**, ~25 s. (4th skip = network smoke test requiring OPENAI_API_KEY.)
- Independent smoke (`scratchpad/smoke_providers.py`, 10 checks, all pass): fallback to second provider; context carried across switch; key redacted from error and usage log; no prompt text in usage log; cross-verify returns `disagree` while keeping first answer; solo → `unverified`; budget=0 blocks before any call; rotation alternates; session deletion works.
- Import check of all modified modules: OK. Regression suite included (tests/regression import smoke).

## J. Before / after
| Metric | Before | After |
|---|---|---|
| Tests passing | 792 (1 fail) | 909 (0 fail) |
| Live providers | 1 (Gemini) | 1 live path + 3 adapters (library, not wired) |
| `import core.providers` | n/a | 85 ms, ~28 MB RSS, no SDKs loaded |
| Full suite time | 23.9 s | ~25 s |
No runtime/latency/answer-quality comparison exists — **no improvement in end-user behaviour is claimed** because the router is unwired and nothing was benchmarked live.

## K. API usage and dev cost
See `model_usage.md`. Dev subagents ~442k tokens total (harness-reported). No Jarvis-runtime API calls; no credits purchased; no budget change. Dollar cost not exposed by the harness.

## L. Mac M1 resource use
pytest peak RSS ~240 MB, suite 24 s. Provider layer adds 28 MB import. App RSS not measured (UI not launched). Disk: 9.3 GB free (96% full) — watch before installing models.

## M. Security assessment
Fixed: send_message ungated; fail-open gates (shell, python_exec, email send, browser sensitive) now refuse without HUD; desktop `exec` gated; forgotten facts recallable.
**Open (not fixed):**
1. `jarvis_trust_me` bypasses shell/python_exec/email/browser-sensitive gates; remote dashboard commands reach them (owner policy).
2. `confirm` may be defeatable by model screen-click tools (unverified, needs runtime test).
3. Payment `confirmed_by` is model-supplied string (sandbox keys only).
4. file_controller delete/move/write ungated (`_SAFE_ROOTS` = $HOME).
5. Dashboard: tokens never expire / lost on restart; revoke-all doesn't invalidate live tokens; `/auto-login` unthrottled; `/health` unauthenticated; AES-CBC without MAC (TLS is real protection); cert SAN lacks Tailscale name.
6. `installer.py` unpinned runtime pip installs; plugin/action loaders exec any .py (no signing).
7. `config/api_keys.json` plaintext mode 0644 (gitignored); `main.py` reads it directly.
8. Git history (local, incl. agent checkpoint refs) contains `memory/journal/2026-11-05.jsonl` (38 lines of personal events) — review before any push; history NOT rewritten.
9. `_gate_permission` in browser_control still grants implicitly headless (test depends on it).

## N. Known bugs / limitations
- Provider layer: model ids (`claude-sonnet-5-5` per environment, `gemini-2.5-flash`, `gpt-4o-mini`) and price tables are **unverified guesses** (overridable in config); OpenAI payload quirks for o-series unverified; Gemini SDK usage matched only by field inspection.
- Latency EWMA and breaker state in-memory only.
- Verify mode sends question+answer to a second vendor (privacy implication; make opt-in per task).
- New refusals when HUD unbound may surprise headless/dashboard-only flows.
- `tests/` deletion rationale unknown.

## O. Remaining tasks (by charter phase)
P1 split main.py `_execute_tool`, centralise approval enforcement in dispatcher · P2 wire router into planner/decide/reflection/worker behind a config flag, route embeddings/memory through store, live benchmarks · P3 goal-level verification, make unknown verifier kinds fail · P4 voice barge-in, offline whisper.cpp fallback, persistent neutral memory · P5 gate file ops, shell deny-list → allow-list, test confirm spoofing · P6 persistent expiring per-device tokens, Tailscale serve, cert SAN · P7 Flutter client · P8 benchmark suite.

## P. Recommended cycle 2
(1) Owner decisions below. (2) Wire router behind flag + live benchmark with temporary Gemini key and (if desired) Claude/OpenAI test keys with a small budget. (3) Centralised approval gate + remaining security items 2–4. (4) Dashboard token hardening (prerequisite for Android). Estimated: one cycle, moderate budget.

## Q. Commands
```
cd /Users/pcm1-v4/Desktop/root/project/jarvis-dev
python3 -m pytest -p no:cacheprovider -W ignore          # 909 passed, 4 skipped
python3 scripts/bench_providers.py --dry-run             # no calls
# live (only with temporary keys, capped):
GEMINI_API_KEY=... python3 scripts/bench_providers.py --max-calls 8 --budget-usd 0.05
git log --oneline backup/pre-cycle-1..HEAD
```
Run the app from the dev worktree only if you accept the new refusals: `python3 main.py` (not run this cycle).

## R. Rollback
Original `/Users/pcm1-v4/Desktop/root/project/jarvis-project` (branch agentick-mode, 38fa749) was never modified. Discard dev work: `git worktree remove ../jarvis-dev && git branch -D dev/cycle-1`. Restore from backup: `git clone /Users/pcm1-v4/Desktop/root/project/jarvis-backups/jarvis-pre-cycle-1.bundle` (verified) or the working-tree tgz (secrets excluded: `config/api_keys.json`, `config/certs`). Tag `backup/pre-cycle-1`.

## Addendum (post-cycle, found during business-manager design review)
- **Worker ignores `[CONFIRMATION_PENDING]`** (absent from worker.py/main.py): a worker plan step that calls a gated tool (e.g. `send_message`, desktop exec after cycle 1) is recorded as done while the user has not yet confirmed, and dependent steps continue. Cycle-1 gates stop the action but do not stop the plan. Fix planned in B0-2.
- `approval.py` classifies all `finance` actions LVL1 (auto-run) by bare tool name; scheduler is not started by main.py. Both added to B0.

## Credential notice
No temporary Gemini credential was present or used. If you provide one, it must be **revoked at the provider console** when testing ends — deleting the env var does not revoke it.
