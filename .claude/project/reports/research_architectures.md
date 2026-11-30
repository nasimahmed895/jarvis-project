# Market & technology research (2026-11-30)

Source: design-researcher subagent (WebSearch/WebFetch). Licence/release data from GitHub/PyPI APIs. Not independently re-verified by the orchestrator except where noted. Unverified items marked.

## Assistant / agent frameworks
| Project | Licence | Status | Fit |
|---|---|---|---|
| Open Interpreter | Apache-2.0 | upstream moved to Rust (Codex-based); Python line = community fork | poor |
| Home Assistant Assist / Wyoming | Apache-2.0 / MIT | active (HA 2026.11.3, Wyoming 1.11.0) | tied to HA; borrow protocol ideas only |
| OVOS | Apache-2.0 | 2.1.1 (2025-11) | Pi/embedded target; macOS not documented |
| Mycroft | Apache-2.0 | archived 2021 | dead |
| Leon | MIT | 2.0 unreleased, needs Node 24 | poor |
| Pipecat | BSD-2 | v1.17.0 (2026-11-22), Py 3.11-3.14, Gemini Live/OpenAI Realtime | best option IF voice path is rebuilt later |
| LiveKit Agents | Apache-2.0 | 1.9.0 | needs LiveKit server; heavy for 8 GB |
| Letta | Apache-2.0 | Python server retired | poor |
| mem0 | Apache-2.0 | active; defaults to OpenAI models | not provider-neutral |

## Routing
| Option | Notes |
|---|---|
| LiteLLM | MIT; reported PyPI compromise 2026-03-24 (v1.82.7/1.82.8 credential stealer ~40 min; vendor post + Snyk cited). Machine holds API keys -> avoid. |
| any-llm (Mozilla) | Apache-2.0, wraps official SDKs; Gemini support unconfirmed |
| OpenRouter | hosted, extra third-party hop |
| Direct SDKs | anthropic 2.14.0, openai 3.60.0, google-genai 3.6.1 (all released within 2 weeks) |

**Decision D-001:** thin in-house adapters over official SDKs / HTTP.

## Commercial references
ChatGPT Voice: full-duplex, web search/memory/apps. Claude voice mode: beta, connectors. Gemini Live API: stateful WebSocket 16k in/24k out, barge-in, tools. OpenAI Realtime: speech-to-speech + tools. Siri/Alexa: not researched.

## Local speech (offline fallback; none implemented this cycle)
whisper.cpp (MIT, v1.9.6, Metal; tiny 273 MB / base 388 MB / small 852 MB RAM) preferred over mlx-whisper (stale) and faster-whisper (no Metal). TTS: Kokoro via mlx-audio (the `kokoro` pip pkg needs Python <3.13; project runs 3.14). Piper successor is GPL-3.0. No official M1-8GB realtime-factor numbers exist -> must benchmark locally.

## Remote access
Tailscale Personal plan free (6 users, non-commercial). `tailscale serve --bg` proxies to 127.0.0.1 with auto HTTPS and sets `Tailscale-User-Login` identity headers (tailnet traffic only). FastAPI WS auth: validate token in dependency, reject with 1008 before accept. Flutter: flutter_secure_storage 11.x, web_socket_channel 3.0.3; notifications via foreground-service WS or self-hosted ntfy. Unverified: LAN mTLS, Android foreground-service restrictions.

## Recommendations
1. Routing: in-house adapters (done in unit A).
2. Memory: provider-neutral SQLite store (unit A store.py).
3. Agents: extend existing planner/worker with goal-level verification (cycle 2).
4. Voice: keep Gemini Live; offline fallback = whisper.cpp + mlx-audio Kokoro (cycle 3).
5. Remote: FastAPI on 127.0.0.1 behind `tailscale serve`, per-device expiring tokens (cycle 2/3).
