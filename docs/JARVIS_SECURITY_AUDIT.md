# JARVIS Security Audit (Phase 0)

Date: 2026-11-30 · Branch `dev/phase-0` · Scope: C2 (dashboard), C3 (central approval), C4 (HUD click spoofing), plus the issues found while auditing them.

How it was done:
1. Read-only audits before any change: a dashboard audit, an inventory of every execution path, and a startup trace.
2. The fixes.
3. An **independent adversarial security review** and a **code review** of the full diff. Both were read-only; the reviewers were given the code, not my conclusions.
4. Fixes for every critical, high and medium finding.
5. A full test suite run and a real-app relaunch.

## 1. Pre-change findings (baseline `9060f2b`)

| Area | Finding | Severity |
|---|---|---|
| Dashboard | Bound to `0.0.0.0:8000/8001`, added OS firewall rules on every launch, and fell back silently to plain HTTP on the LAN | High |
| Dashboard | Bearer tokens were in memory only and never expired; "revoke devices" left every session token valid; there was no logout | High |
| Dashboard | `/api/command` and `/ws` hand free text to the model as a user turn. Remote users **could not** approve HUD gates; no route calls `confirm.resolve` | High (mitigated by the HUD gate) |
| Dashboard | `/auto-login` unthrottled; `/health` leaked client and token counts; exception text returned to clients; no body limit; no WebSocket Origin check; AES-CBC without MAC; tokens in query strings | Medium/Low |
| Approval | **No central gate.** Gating lived inside some modules only. MCP and plugin tools, `file_controller` delete/write, `game_updater` (can shut the Mac down), `computer_control` and `download` were all ungated. `classify()` LVL3 was not enforced. Unknown tools were never classified | Critical |
| Approval | `confirm.resolve` failed **open** when the approval queue errored | High |
| Approval | `browser_control start_debug` ran ungated when headless | Medium |
| HUD | `resolve(accepted)` had no binding to the request and no provenance. JARVIS's own pyautogui/osascript click on CONFIRM counted as approval; a stale click could approve a newer request | Critical |
| Logging | Tool arguments and memory values printed to the console | Medium |

## 2. Controls implemented

### C2 Dashboard (`dashboard/server.py`, `dashboard/static/app.html`, `main.py`)
- **Network:** loopback by default. Remote access is opt-in (`JARVIS_DASHBOARD_REMOTE=1`, or `{"remote": true}` in `config/dashboard.json`) and **refused without TLS**. Firewall rules change only after opt-in. The HUD explains how to enable it.
- **Sessions:** `_TokenStore` keeps tokens server-side, with expiry (12 h sessions, 30 d device pairings; both overridable by env) and revocation. `/api/logout` (optionally forgets the device). Revoke-all kills session tokens, device tokens and open sockets. Sockets re-check the token on every inbound message and on every broadcast.
- **Requests:** `/login`, `/auto-login` and `/api/device-login` share the strict bucket. 64 KB body cap, and chunked bodies without a length get 411. Malformed JSON returns 400. Clients get generic error text. Security headers are set (`X-Frame-Options`, `nosniff`, `no-referrer`, `no-store`). WebSockets check Origin. The TLS key file is created as 0600, and an existing key is chmod'ed.
- **Authorization:** remote commands are tagged as remote turns. A remote user cannot approve anything, because only the physical HUD approves (C4), and `approval_queue.APPROVERS == {"hud"}`.

### C3 Central approval gate (`core/policy.py`, `main.py`, `core/confirm.py`, `core/approval.py`)
- `policy.authorize()` runs **before any handler** in both dispatchers: `_execute_tool_inner` (live voice, text and remote turns, covering inline, action, MCP and plugin tools) and `_agent_dispatch` (worker and goals). A test pins that the gate comes before every handler call.
- Decisions:
  - Unknown tool → **DENY**.
  - MCP/plugin → **ASK**, unless the owner allow-lists it in `config/approval_policy.json` (which the model cannot write).
  - LVL3 with its own module gate → **DELEGATE**. A test reads each module to prove the gate exists.
  - Any other LVL3 → **ASK**.
  - Otherwise → **ALLOW**.
- **Grants:** after a human approves, the call re-enters with a one-time grant bound to the tool and the sha256 of the canonical args, with a TTL. Changed args, a different tool, reuse, expiry or a forged grant are all refused. Args are deep-copied at request time.
- **Fail closed:** headless ASK is refused. Queue errors run nothing. A worker refusal **fails** the step; it does not mark it done.
- **Audit:** `logs/approval_audit.jsonl` records the decision, level, key, kind, attended flag and args-hash prefix, plus grant use, approved runs and rejections. Argument values are never recorded.
- The classifier keys only on `action`, the parameter every verb-dispatcher actually reads.

### C4 Click-spoofing (`core/input_guard.py`, `core/confirm.py`, `ui.py`)
Layers. Each is independent, and every accept must pass all of them:
1. **Binding:** each request has a token, and the banner answers with it. Stale or mismatched answers, accept or cancel, are ignored.
2. **Approver:** only `"hud"`.
3. **Fence:** while an approval is pending, pyautogui input and osascript UI scripting are refused *before posting*. That covers System Events by name or bundle id, script files, stdin, JXA, and `cliclick`/`xdotool`.
4. **Quiet window:** an accept within 1.5 s of JARVIS-originated input, while an automation span is active, or while a UI-scripting child is still alive is rejected. The request stays pending and the human clicks again.
5. **Provenance (macOS):** the CGEvent source PID of the click is read from `NSApp.currentEvent()`. If it is this process or a child, the click is rejected.
6. **Arm delay:** CONFIRM is inert for 600 ms, and CANCEL has default focus.

## 3. Independent review findings and disposition

| # | Finding (reviewer) | Sev | Disposition |
|---|---|---|---|
| R1 | AppleScript injection: `computer_control.focus_window` title and `desktop` wallpaper path were spliced into the script source. A quote led to `do shell script`, giving arbitrary code with no gate. It also allowed a delayed self-click on the HUD | **Critical** | **Fixed.** The value is passed as an `on run argv` data item. Other osascript sites were audited and already escape (`_esc`, `safe`) or use int-coerced values. Tests added |
| R2 | `game_updater {"mode":"list"}` classified as LVL1, but the handler ran its default `update` plus `shutdown_when_done` | High | **Fixed:** the classifier uses `action` only. Test added |
| R3 | LVL2 file writes could reach LaunchAgents, shell rc files, `.pth`, `sitecustomize`, `.claude/settings.json` and `.git/hooks`, all of which lead to code execution | High | **Fixed** in the protected-path rules (also applied to `code_helper` `output_path` and the downloader) |
| R4 | Input-guard gaps: osascript file/stdin/JXA, exited or detached children, stamp only at spawn | Medium | **Fixed** for osascript variants and live children (exit is stamped when detected). Remaining gap: `os.system`, `posix_spawn`, Quartz `CGEventPost` called directly from in-process code, a fully detached grandchild |
| R5 | HUD detail could hide the real target behind long content | Medium | **Fixed:** target fields come first and are never clipped |
| R6 | Chunked body bypassed the 64 KB cap | Medium | **Fixed:** 411. Observed live |
| R7 | Passive WebSocket kept receiving after its token expired | Medium | **Fixed:** checked on broadcast |
| R8 | Code review: unparented arm-delay timer → PyQt6 SIGABRT if the banner closed within 600 ms (reproduced by the reviewer) | **Critical (stability)** | **Fixed:** the timer is parented to the banner |
| R9 | Code review: a worker step refused by policy was marked done | High | **Fixed:** raises `PermissionError` |
| R10 | Low items: approvers set, journal args, goal error redaction, existing key perms, click-guard status when pyobjc is missing, logout re-login, file_processor default after the gate, re-run timeout | Low | **Fixed** |
| R11 | `_origin_ok` has no Host allow-list (DNS rebinding passes Origin==Host, but a token is still required) | Low | **Open** |

## 4. Remaining risks (not fixed in Phase 0)
1. **Not verified live:** the click provenance PID check. A CGEvent *created* in-process carries our PID (observed), but delivery of that field to Qt was not observed, because a real click was not posted. This is defence in depth only; layers 1-4 do not depend on it.
2. **In-process code** (a plugin, or code the owner approved via `python_exec`/`shell`) can still call anything, including `confirm.resolve` with the pending token. This is a trust boundary: plugin installation is owner-controlled, and shell/python are LVL3.
3. **Prompt injection** from web, email or CRM text still steers the model. The gate limits the blast radius but does not detect injection.
4. Tokens still travel in query strings for `/ws` and `/uploads`. They are short-lived now, but a first-message WS auth would be better.
5. AES-CBC app-layer crypto is kept for client compatibility. It adds nothing over TLS; remove it or move to GCM later.
6. LVL2 (recoverable) actions run without a prompt by design (undo stack). `computer_control` typing and clicking in other apps is LVL2.
7. `config/api_keys.json` is still plaintext (mode as created by the setup screen). Moving it to the keychain is a Phase 1 item.
