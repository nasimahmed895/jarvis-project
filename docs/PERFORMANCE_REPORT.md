# PERFORMANCE_REPORT (2026-11-30) — measured on Apple M1, 8 GB, Python 3.14.0

Only test-process figures were measured. **The application was never launched, so there is no measured app RSS, latency, or voice/UI performance, and no before/after end-user comparison exists.**

| Metric | Baseline (orig + tests) | Now | Note |
|---|---|---|---|
| Full test suite wall time | 23.9 s (793 tests) | 27.6–29.5 s (1206 tests) | +~4 s for +410 tests |
| pytest peak RSS | 238 MB | 224 MB | single process |
| `import core.providers` | — | 85 ms, ~28 MB RSS, no vendor SDKs loaded | measured cycle 1 |
| import of microtask/goals/verification/approval_queue | — | 57 ms | stdlib + sqlite |
| New code size | — | ~4.4k non-test LOC across 39 files vs backup tag (+60 deleted) | cycles 1+2 |
| Disk free | 9.5 GB (96% used) | 10 GB (95%) | limits local model downloads |

## Design-level resource controls (implemented, **not yet wired**)
- `adaptive_inflight`: worst of CPU/RAM → 3 inflight below 60%, 2 at 60–75%, 1 above 75%, minimum at ≥85% (RAM ≥90%).
- Micro-tasks bypass planner/agents (no extra LLM round trips; bounded retries 0.25 s→2 s backoff).
- New stores are sqlite; no new heavy dependencies.

## Unmeasured / required next
App cold-start RSS and steady-state RSS with HUD; Gemini Live latency; provider latency/cost per task (needs keys); whisper.cpp base/small realtime factor on this M1 (no official numbers exist); `ready_steps` SQL change under a large queue (correctness tested, performance not benchmarked).
