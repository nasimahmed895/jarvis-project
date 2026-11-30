# PROJECT_AUDIT — Jarvis (original, as found 2026-11-30)

Method: three read-only analyst passes over the repository + orchestrator spot-verification by grep/test run. "Verified" = confirmed by the orchestrator in code or by running tests. "Reported" = from an analyst, not independently re-read. The app itself was **not launched**; nothing about live voice/UI behaviour is verified.

## Shape
- ~57k LOC Python. Entry: `python main.py` → PyQt6 HUD (`ui.py`, 8.4k lines) + asyncio runtime (`main.py`, 3.2k lines, one ~2.5k-line `JarvisLive` class). Dashboard: FastAPI/uvicorn on 0.0.0.0:8000/8001 with self-signed TLS.
- Capabilities live in `actions/` (≈70 auto-discovered tool modules), `core/` (engine, stores, voice, safety), `memory/`, `market/` (crypto analysis; unrelated to business), `plugins/`, `dashboard/`.
- Python 3.14.0 system interpreter; core deps import fine (verified). CI targets 3.11/3.12 on Ubuntu with a 5-package subset (PyQt/pyautogui/Playwright never imported in CI).
- Tests: HEAD commit `38fa749` deleted all 104 test files (message mentions only market tests). Restored in dev: baseline **792 passed, 1 failed, 3 skipped** (verified).

## Findings (verified unless marked)
| Area | Finding |
|---|---|
| AI providers | Only Gemini is wired. `core/llm_client.py` has zero callers (verified). Setup UI stores `llm_provider/model/key` but nothing reads them. |
| Voice | Gemini Live (cloud STT+TTS). `core/stt.py`/`tts.py` (Whisper/Vosk/Kokoro) have zero callers (verified). Wake word local (openwakeword). Barge-in disabled in code (reported). Global push-to-talk is Windows-only (reported). |
| Memory | Fernet-encrypted `long_term.json`; sqlite stores; Gemini embeddings (3072-d) with pure-Python cosine scan; not provider-neutral. "Forget" left the vector copy (fixed cycle 1). |
| Agents | planner (≤24 single-tool steps) + worker (deps, repair≤2, replan≤2, crash rehydrate, idempotency). Verification optional; unknown verifier kinds pass silently (reported). Worker ignored the confirmation-pending sentinel (verified). Scheduler exists but is not started (verified). |
| Safety | confirm/approval layers exist; enforced in few places; several gates failed open (fixed in cycle 1); `finance` auto-approved by bare tool name (verified); trust mode bypass (policy open). |
| Dashboard | pairing code + bearer tokens in memory only, never expire, revoke-all doesn't kill live tokens, `/auto-login` unthrottled, `/health` unauthenticated, AES-CBC without MAC (reported). |
| Data hygiene | tracked `memory/todos.sqlite` mutated by tests (verified, fixed); `memory/journal/` not gitignored (verified, fixed); history still holds a journal file with personal events (verified). |
| Resources | disk 96% full (9.3 GB free). pytest peak RSS ≈ 240 MB. App RSS not measured. |
