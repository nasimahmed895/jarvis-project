# JARVIS Phase 2 Tool Audit

Branch `dev/phase-2`. The authoritative per-tool data is generated, so it cannot drift:
- `docs/JARVIS_TOOL_REGISTRY.md`: every tool, its verbs, approval level, central-policy decision, and untrusted-source / outbound flags (`python3 scripts/tool_inventory.py --markdown ...`; a test keeps it in sync)
- `docs/JARVIS_PHASE_2_TEST_MATRIX.md`: the test status of every tool (`--matrix`)

## Inventory (P2-01)

| | Count |
|---|---|
| File-backed action tools (`actions/*.py`, `core/action_loader`) | 62 |
| Native tools declared in `main.py` `TOOL_DECLARATIONS` | 11 |
| **Total** | **73** (older docs said "72"; `schedule` was added in Phase 1) |
| Actions rejected at load | 0 (7 were rejected before the Phase 0 loader fix) |
| Duplicate tool names | 0 (the loader rejects collisions) |
| Tools without a schema | 0 |

Callers: the live dispatcher `main.py _execute_tool_inner` (the model's tool calls) and the worker `_agent_dispatch` (planned and scheduled steps). Both go through `core/policy.authorize` before any handler runs. Plugins: 0 installed. MCP: no config.

## Contract suite (P2-02): `tests/contract/test_tool_contracts.py`

The suite is parametrised over the live registry, so new tools are covered automatically. No tool performs a real side effect during it: network, subprocess and GUI input are blocked.

| Contract | Meaning | Result |
|---|---|---|
| C1 schema | Gemini-valid types, every property typed, `required` ⊆ properties | all 62 actions + 11 native pass |
| C2 classify | every action verb has an approval level and a policy decision | all pass |
| C3 gated | every LVL3 verb is ASK or DELEGATE, never ALLOW | all pass |
| C4 rejection | an unknown action returns text that does not claim success | 40/40 tools with an `action` parameter pass; 22 tools have no `action` parameter (skipped, listed in the matrix) |
| C5 sources | untrusted-source output is enveloped | all pass |

A tool is not counted as verified because it returns a success-looking string. This suite checks rejection paths and classification, not real-world effect. Real-world effect stays pending for the final stage.

## Broken tools: root causes and fixes (P2-03)

| Tool | Symptom | Root cause | Fix |
|---|---|---|---|
| `youtube_video` | every summary failed | `youtube-transcript-api` 1.x removed the `list_transcripts` classmethod and returns snippet objects instead of dicts; the requirement was unpinned | compat with both APIs; pinned `>=1.0,<2` |
| `weather_report` | "Showing the weather for X" with no data | it only opened a Google search in the browser | real current conditions from Open-Meteo (`core.grounded`), honest about forecasts, failures reported as failures |
| `computer_control.screen_find/click` | clicks landed in the wrong place on Retina | the model got the logical screen size but a 2× physical-pixel image, and its answer was clicked as logical points | `image_to_logical()` maps image pixels to logical points; the prompt states the image size |
| `send_message` (mac) | "Message sent" for messages that may never have left | the verified WhatsApp driver (`plugins/_whatsapp_core.py`) is not in the repo, so every send was blind keystrokes reported as sent | blind paths say "delivery could NOT be verified"; new macOS Messages (iMessage/SMS) path via AppleScript with the recipient and text passed as argv data |
| `credential.login` | **security**: password exfiltration | it typed the stored password into any model-supplied URL, and it was LVL2 (ran headless and unattended without the HUD) | URL must be https on the stored host; login is LVL3 |

## Execution reliability (P2-04)

- `core/tool_result.py`: typed `FailureStr` (the tool tried and it did not work), per-tool timeouts, and a side-effect classification (LVL ≥ 2).
- Live dispatch: every call is bounded by a timeout. A timeout returns a typed failure that says the outcome is UNKNOWN.
- Worker:
  - A typed failure is never a done step.
  - A timed-out side-effect step is failed without a replan.
  - After a crash, a step left `running` that has side effects is failed instead of re-run, which would risk a duplicate send, payment or move.

## Script-execution safety (P2-05)

| Site | Before | After |
|---|---|---|
| `desktop` generated code | `exec` in a restricted globals dict (escapable via dunder walks); the HUD showed 400 characters | AST validator before approval and again before running (no imports, no underscore names or attributes, no exec/eval/open/getattr, no delete/write/rename); the HUD shows the full code; code longer than 1100 characters is refused |
| `open_app` (Windows) | model text sent to `shell=True` and `start …` through cmd: **command injection** | argv / `os.startfile` |
| `dev_agent` | argv list with `shell=True`; project packages installed into JARVIS's interpreter | no shell; a per-project `.venv` |
| guard tests | none | `shell=True` only with a constant command or a reviewed internal-only site; `exec`/`eval` only at the one reviewed site |

Remaining reviewed exception: `dashboard/server.py _ensure_network_access` runs a firewall `.bat` that JARVIS writes itself, from internal values only, on Windows, after the remote opt-in.

## Dependencies (P2-06)

- Removed 6 packages that nothing imports: google-api-python-client, google-auth-oauthlib, tinytuya, paho-mqtt, openpyxl, beautifulsoup4.
- Every cross-platform requirement is now version-bounded. yt-dlp is deliberately unbounded, as documented in the file.
- `pip check` is clean.
- Not done in Phase 2: dead modules `core/installer.py` and `core/tts.py` still contain runtime `pip install` code but are never imported. They are scheduled for removal in Phase 3 (P3.6). `core/wake_word.py` installs openwakeword only when the owner presses the one-time download button.
