# JARVIS Phase 3 Performance Report (Mac M1, 8 GB)

Measured on the development Mac (M1, Python 3.14.0) with fresh processes. The **full app was not launched** (owner instruction), so whole-app RSS and latency are **not measured**. The figures below are component measurements plus an estimate that is labelled as one.

## Import cost per heavy module (RSS delta, cold import, fresh process)

| Module | RSS | Import time | Loaded by |
|---|---|---|---|
| pyautogui | +70.7 MB | 0.89 s | computer_control, computer_settings, send_message, desktop; **required at startup** so the click-spoof guard can wrap it |
| google.genai | +47.2 MB | 0.39 s | Live session, providers |
| PyQt6.QtWidgets | +31.9 MB | 0.19 s | HUD |
| cv2 (OpenCV) | +31.2 MB | 0.32 s | screen_processor (camera); **also imported by pyautogui → pyscreeze** |
| fastapi | +27.7 MB | 0.54 s | dashboard |
| uvicorn | +16.9 MB | 0.12 s | dashboard |
| playwright.async_api | +14.9 MB | 0.17 s | browser_control |
| numpy | +10.5 MB | 0.16 s | audio, avatar |
| sounddevice | +9.5 MB | 0.26 s | audio |
| PIL.Image | +7.6 MB | 0.05 s | screenshots |
| pynvml | +4.7 MB | 0.03 s | NVIDIA GPU meter: **now skipped on macOS** |

Deltas overlap: shared dependencies are counted once in a real process, so these rows cannot simply be summed.

## Measured process figures
- Core + all 62 action tools (`discover_actions`): **~133 MB RSS** in the self-test process. The guard test keeps this under 300 MB.
- Importing the core modules starts **0 background threads** (guard test).
- Background threads at runtime, by design, one each:
  - goal-reconcile, which exits when it is done;
  - scheduler, which also runs maintenance;
  - notify-drain;
  - the live tool pool, at most 8 threads.
- Worker concurrency adapts to load: 3 steps in flight when comfortable, down to 1 under CPU/RAM pressure (Phase 1).

## Estimate (not measured): idle app
Core + tools (~133 MB) plus PyQt6, google.genai, fastapi/uvicorn and sounddevice comes to roughly **250–320 MB before Qt window textures and audio buffers**. This estimate must be replaced by a real measurement in the final real-Mac stage (V3-05).

## Changes and non-changes
- Kept: pyautogui (and therefore OpenCV) load eagerly. A lazy OpenCV import was implemented, measured and **reverted**, because pyscreeze imports cv2 anyway. A lazy pyautogui would weaken the click-spoof fence. Security was chosen over about 100 MB.
- Done: skip pynvml on macOS; dead modules moved out of the import path; memory backfill is bounded to 50 embeddings per 6 h; at most 12 scheduled fires per hour.
