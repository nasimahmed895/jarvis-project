# SECURITY_REPORT (as of 2026-11-30)

Verified = confirmed by orchestrator in code/tests. Reported = analyst claim not re-read.

## Fixed in dev (cycle 1; unit-tested with mocks, not against the real HUD/Mail/pyautogui)
- `send_message`, desktop generated-code exec: confirmation required, fail closed, not bypassed by trust mode.
- `shell`, `python_exec`, `email send`, browser `_gate_sensitive`: refuse when no HUD bound (trust mode unchanged).
- "Forget" cascades to the vector index; `grounded` www-prefix bug.
- `.gitignore`: `memory/journal/`, `config/.memory_key`; tracked runtime data untracked.
- Provider layer: keys only from env, redaction (verified by independent smoke), no prompt text in usage log, budget guard.

## Open (ordered)
1. **Trust mode** (`jarvis_trust_me`) bypasses shell/python_exec/email/browser-sensitive gates; remote dashboard commands reach it — *owner policy decision pending*.
2. **Worker/pending**: FIXED in cycle 2 (gated steps now park as awaiting_user; cross-unit e2e verified). Remaining: after app restart a pending approval can't be approved (expires).
3. `approval.py` classification fixed per action (cycle 2), but `actions/finance.py`/`crm.py` never call `gate()`, so delete/pay still run ungated until routed through it (verified by U1 report; not re-read).
4. Confirmation spoofing via the model's own click tools — unverified, needs runtime test.
5. Payment `confirmed_by` is a model-supplied string (sandbox keys only).
6. `file_controller` delete/move/write ungated; safe root = `$HOME` (reported).
7. Dashboard: tokens in memory/never expire; revoke-all leaves live tokens; `/auto-login` unthrottled; `/health` unauthenticated; AES-CBC without MAC; cert SAN lacks Tailscale name (reported).
8. `installer.py` unpinned runtime `pip install`; plugin/action loaders exec any `.py` (reported).
9. `config/api_keys.json` plaintext, mode 0644, read directly by `main.py` (reported).
10. Prompt injection from web/CRM/email text: no defence anywhere.
11. Git history (local) contains personal journal entries; not rewritten — review before pushing.
12. No test API credentials were present; no live provider call has been made. If the owner supplies a temporary Gemini key it must be revoked at the provider afterward (deleting the env var does not revoke it).

## Digital-operator constraints (design)
No credential/CAPTCHA/MFA bypass; official API first; all publishing/messaging/spend/deploy actions owner-approved; credentials in Keychain only; connectors status-tagged.
