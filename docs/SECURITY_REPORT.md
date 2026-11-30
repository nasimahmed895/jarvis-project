# SECURITY_REPORT (as of 2026-11-30)

Verified = confirmed by orchestrator in code/tests. Reported = analyst claim not re-read.

## Fixed in dev (cycle 1; unit-tested with mocks, not against the real HUD/Mail/pyautogui)
- `send_message`, desktop generated-code exec: confirmation required, fail closed, not bypassed by trust mode.
- `shell`, `python_exec`, `email send`, browser `_gate_sensitive`: refuse when no HUD bound (trust mode unchanged).
- "Forget" cascades to the vector index; `grounded` www-prefix bug.
- `.gitignore`: `memory/journal/`, `config/.memory_key`; tracked runtime data untracked.
- Provider layer: keys only from env, redaction (verified by independent smoke), no prompt text in usage log, budget guard.

## Fixed in cycle 2 (branch dev/cycle-2-hardening; reviewed by an independent security-auditor agent; all with regression tests)
- Trust mode: model can no longer enable it (HUD gate, refused headless/unattended); consent-only (no shell/python/email/fill_form/download bypass); ignored in worker steps; leaves no lasting consent grant.
- finance `delete_expense`/`pay_bill`, crm `delete_contact`, payment `confirm`: HUD-gated via `approval.require`; HUD text from DB; payment approval bound to intent snapshot; `confirmed_by` is not proof.
- `code_helper run/build/screen_debug`, `dev_agent`: now LVL3 (were an ungated way to run code).
- `file_controller`: cannot touch core/actions/plugins/memory/config/dashboard, root scripts, sqlite files, credential dirs; cannot delete/move/rename the project or an ancestor.
- Cancellation: approvals revoked (all of a step's, incl. nested), late approvals refused, cancelled steps never dispatched, results discarded.
- Worker-step context now reaches tool threads (`run_in_thread`), without which "unattended" rules did not apply in the real app.

## Open (ordered)
1. ~~Trust mode bypass~~ FIXED in cycle 2. Remaining: HUD click spoofing by the model's click tools (unverified); `trust_site` host string unvalidated; fill_form HUD text shows only a field count.
2. **Worker/pending**: FIXED in cycle 2 (gated steps now park as awaiting_user; cross-unit e2e verified). Remaining: after app restart a pending approval can't be approved (expires).
3. ~~finance/crm ungated~~ FIXED in cycle 2 (verified on stored data).
4. Confirmation spoofing via the model's own click tools — unverified, needs runtime test.
5. ~~Payment `confirmed_by`~~ no longer proof; the HUD is the authority (sandbox keys only).
6. `file_controller` write/delete remain ungated but reversible via the undo stack; secrets, stores and project code are now unreachable. Safe root is still `$HOME`.
7. Dashboard: tokens in memory/never expire; revoke-all leaves live tokens; `/auto-login` unthrottled; `/health` unauthenticated; AES-CBC without MAC; cert SAN lacks Tailscale name (reported).
8. `installer.py` unpinned runtime `pip install`; plugin/action loaders exec any `.py` (reported).
9. `config/api_keys.json` plaintext, mode 0644, read directly by `main.py` (reported).
10. Prompt injection from web/CRM/email text: no defence anywhere.
11. Git history (local) contains personal journal entries; not rewritten — review before pushing.
12. Live Gemini calls WERE made in cycle 2 with the owner's existing key (read in memory only; verified absent from output, evidence log, tree and git history). Recommend rotating that key if it was ever shown on screen elsewhere; any temporary key must be revoked at the provider.

## Digital-operator constraints (design)
No credential/CAPTCHA/MFA bypass; official API first; all publishing/messaging/spend/deploy actions owner-approved; credentials in Keychain only; connectors status-tagged.
