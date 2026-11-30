# KNOWN_LIMITATIONS (2026-11-30, after cycle 2 hardening)

- **Independent verification NOT live-tested:** only a Gemini key was available. Live: real call, JSON mode, criteria derivation, single-provider cap, lying-tool goal, happy-path goal (all Gemini). The two-provider judge test is skipped until a second key exists; with Gemini only, judged criteria cap at PARTIAL by design.
- **App never launched.** The goal tool, HUD approve/deny/cancel and worker have only been exercised by tests (real worker/stores, fake HUD callbacks). A tool already mid-call cannot be interrupted on cancel (result discarded; side effect may have happened).
- **HUD click spoofing** by the model's own click tools (computer_control/pyautogui) is unverified and unmitigated.
- A refused (headless) tool returns a string, so its step is `done`; only goal-level verification prevents a false success.
- Approvals are process-local: after restart a pending approval expires and the step fails.
- Free-tier Gemini quota (429 ≈ 5 calls/min) and 503s were hit live; no retry-after / per-model fallback yet.
- Trust mode now skips ONLY first-touch consent; shell/python/email/fill_form/downloads always prompt (owner-visible behaviour change).
- (older items below; items about router being unwired / finance-crm not gated are now FIXED — see CYCLE2_REPORT)

- Model id `gemini-2.5-flash` verified live; Anthropic/OpenAI ids and ALL prices remain unverified. The app (voice, UI, Mac control, browser) was never launched.
- Provider "verify" sends the question + answer to a second vendor (privacy trade-off).
- Circuit-breaker/latency state is in-memory only.
- New fail-closed gates make headless/CLI/dashboard-only runs refuse shell/python/email/send/desktop-exec/browser-sensitive actions (they used to run).
- Browser `_gate_permission` still allows a call headless for interactive callers (no lasting grant is recorded any more); unattended worker steps are refused.
- Business Manager, Digital Operator, Android client, role registry: **design only / not implemented**. All business/social/website connectors: `not_implemented`.
- No offline voice mode; local STT/TTS modules are dead code; no voice barge-in; global push-to-talk is Windows-only.
- Memory/context are Gemini-dependent (embeddings, resumption handle); only the new neutral store is provider-agnostic and it is unwired.
- Disk 96% full; free space (9.3 GB) limits local model downloads.
- Test suite deletion in `38fa749` unexplained; restored only in the dev branch.
- Python 3.14 is untested in CI (CI: 3.11/3.12 on Ubuntu with a 5-package subset).
- No measured runtime numbers for the app (RSS, latency); only pytest figures.
