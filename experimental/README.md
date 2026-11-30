# experimental/ (not loaded by JARVIS)

Moved here in Phase 3 (P3.6) because nothing imports them. They stay as
reference and can be restored with `git mv`. Nothing in this folder is on
any import path or served by the dashboard.

| File | Was | Why moved |
|---|---|---|
| `stt.py` | `core/stt.py` - local speech-to-text | never imported; offline voice is Phase 5 (P5.4) |
| `tts.py` | `core/tts.py` - local text-to-speech | never imported; contained a runtime `pip install` |
| `llm_client.py` | `core/llm_client.py` - pre-router LLM client | superseded by `core/providers` |
| `installer.py` | `core/installer.py` - auto `pip install` at runtime | never imported; runtime installs are a supply-chain risk |
| `app.html.bak` | `dashboard/static/app.html.bak` | stale backup of the dashboard page; not served |
