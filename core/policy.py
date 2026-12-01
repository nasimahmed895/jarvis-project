"""
core/policy.py - the central authorization point for tool execution (Phase 0 / C3).

WHY
    Before Phase 0 nothing checked approval centrally. Each action module gated
    its own sensitive verbs, so anything a module forgot (file deletion, sleep,
    logout, game installs, every MCP and plugin tool) ran with no gate at all,
    and approval.classify()'s LVL3 table was advice nobody enforced.

WHERE IT RUNS
    Every tool call passes through `authorize()` at the two dispatch choke
    points in main.py, before any handler runs:

        JarvisLive._execute_tool_inner   (live voice / text / remote turns:
                                          inline tools, actions, MCP, plugins)
        JarvisLive._agent_dispatch       (agent worker / delegated goals)

DECISIONS
    ALLOW     LVL1, or LVL2 native action (recoverable; the module's own
              LVL2 handling and core/undo apply)
    DELEGATE  LVL3 whose module raises its own on-screen confirmation for the
              exact action (listed in SELF_GATED and pinned by a test that
              reads each module); the central gate does not prompt twice
    ASK       LVL3 without a module gate, or any external tool (MCP / plugin)
              the owner has not allow-listed: the call is parked behind the
              HUD confirmation (core/confirm) bound to the exact arguments
    DENY      unknown tool, or an external tool the owner has blocked

    Unattended (worker) steps follow the same table; an ASK there parks the
    step as awaiting_user. Headless (no HUD bound) ASK refuses: confirm.request
    fails closed.

GRANTS (parameter integrity)
    An ASK approval does not re-enter the dispatcher with "approved=True" (a
    flag anyone could pass). It re-enters with a one-time Grant bound to
    (tool, sha256 of canonical args) that expires with the approval TTL.
    `consume_grant()` re-hashes the arguments actually being executed; a
    different tool, changed arguments, a reused or expired grant all fail.

AUDIT
    Every decision and grant use is appended to logs/approval_audit.jsonl:
    tool, key, level, decision, source, attended, args hash - never argument
    values (they can hold message bodies and credentials).
"""
from __future__ import annotations

import copy
import json
import secrets as _secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from core import approval as _approval
from core.refusal import refused as _refused
from core import approval_queue as _aq

ALLOW, DELEGATE, ASK, DENY = "allow", "delegate", "ask", "deny"

# Kinds of tool, decided by the dispatcher from the registry that owns the name.
NATIVE, ACTION, MCP, PLUGIN, UNKNOWN = "native", "action", "mcp", "plugin", "unknown"

# LVL3 keys whose module raises its own core.confirm request for the exact
# action (verified by tests/unit/test_central_policy.py, which reads each
# module). Anything LVL3 not listed here is gated centrally.
SELF_GATED = frozenset({
    "shell", "python_exec", "send_message", "dev_agent",
    "email_manager.send",
    "code_helper.run", "code_helper.build", "code_helper.screen_debug",
    "payment.confirm",
    "finance.delete_expense", "finance.pay_bill",
    "crm.delete_contact",
    "computer_settings.restart", "computer_settings.shutdown",
    "browser_control.start_debug",
    "jobs.apply", "education.enroll",
    "credential.login",                  # approval.gate -> confirm at LVL3 (fails closed)
    "role.create", "role.delete",        # actions/role.py approval.require
    "mode.set",                          # actions/mode.py approval.require
    "gmail.send",                        # actions/gmail.py approval.require (draft-bound)
    "google_calendar.create", "google_calendar.update",  # actions/google_calendar.py
    "facebook.publish", "facebook.resolve",  # actions/facebook.py approval.require (draft-bound)
})

_ROOT = Path(__file__).resolve().parent.parent
_POLICY_PATH = _ROOT / "config" / "approval_policy.json"
AUDIT_PATH = _ROOT / "logs" / "approval_audit.jsonl"

_audit_lock = threading.Lock()

# ---------------------------------------------------------- standing approvals
# One-time grants made the owner re-approve the SAME kind of action over and
# over (and a remote owner cannot). After the owner approves an ASK that is not
# irreversible (level < 3), the approval is remembered for a bounded time,
# scoped to the tool/action and, for anything carrying a URL, the host.
#   * never for LVL3 (irreversible / financial / outbound) - those always ask
#   * expires (default 8 h, config/approval_policy.json "standing_ttl_minutes",
#     0 turns the feature off) and survives restarts via config/approval_standing.json
#   * revocable: clear_standing()
_STANDING_PATH = _ROOT / "config" / "approval_standing.json"
_DEFAULT_STANDING_MINUTES = 480.0
_standing_lock = threading.Lock()
_standing: dict[str, float] | None = None      # scope -> unix expiry


def _standing_minutes() -> float:
    try:
        v = _owner_policy().get("standing_ttl_minutes", _DEFAULT_STANDING_MINUTES)
        return max(0.0, float(v))
    except (TypeError, ValueError):
        return _DEFAULT_STANDING_MINUTES


def _host_of(args: Optional[dict]) -> str:
    try:
        from urllib.parse import urlparse
        u = (args or {}).get("url") or (args or {}).get("host") or ""
        u = str(u)
        return (urlparse(u if "//" in u else "//" + u).hostname or "").lower()
    except Exception:
        return ""


# In-page browser interaction verbs share ONE remembered approval per site:
# approving "click" on facebook.com must not be followed by separate prompts
# for type, scroll ... in the same task. ONLY verbs that run as JavaScript
# inside the page are here: keystroke / shortcut / coord_click / press post
# real OS input (System Events) and could drive the address bar to another
# site, so they are never remembered (security review H1).
_BROWSER_INTERACT = frozenset({
    "click", "smart_click", "hover", "type", "smart_type", "find", "find_close", "scroll",
})
# Tools whose approvals are never remembered, whatever their level: they write
# files, run code or reach people/money, where "same tool" is not "same act".
_NEVER_REMEMBER = frozenset({
    "file_controller", "file_dedupe", "shell", "python_exec", "code_helper", "dev_agent",
    "send_message", "email_manager", "gmail", "google_calendar", "payment", "finance",
    "credential", "social_media", "browser_flow", "downloader", "facebook",
})


def _host_excluded(host: str) -> bool:
    """config/approval_policy.json "standing_excluded_hosts": sites where an
    approved click/type is never remembered, so every in-page action (e.g.
    pressing "Post" on facebook.com) asks again. Matches the host and its
    subdomains. Empty by default: the owner turns it on (Facebook Phase 0)."""
    host = (host or "").lower().strip(".")
    for h in _names(_owner_policy(), "standing_excluded_hosts"):
        h = h.lower().strip().strip(".")
        if h and (host == h or host.endswith("." + h)):
            return True
    return False


def _active_browser_host() -> str:
    try:
        from actions import _mac_chrome as _mc
        if not _mc.available() or not _mc.is_running("chrome"):
            return ""
        return _host_of({"url": _mc.active_url("chrome")})
    except Exception:
        return ""


def _standing_scope(tool: str, key: str, args: Optional[dict],
                    kind: Optional[str] = None) -> Optional[str]:
    """The scope a remembered approval is filed under, or None when this
    call must never be covered by one (security review H1-H4, M5)."""
    tool = str(tool or "")
    if kind in (MCP, PLUGIN) or tool.startswith("mcp__"):
        return None                       # args-blind: one approval would cover every send
    if tool in _NEVER_REMEMBER:
        return None
    if tool == "browser_control":
        args = args or {}
        act = str(args.get("action") or "").lower()
        if act in _BROWSER_INTERACT:
            br = str(args.get("browser") or "chrome").lower()
            if br not in ("chrome", "google chrome"):
                return None               # host is only readable for Chrome
            host = _active_browser_host()  # NEVER from model-supplied args
            if host and _host_excluded(host):
                return None               # owner opted this site out (e.g. facebook.com)
            return f"browser_control.interact@{host}" if host else None
        try:
            from core import taint
            if key in taint.NAVIGATION_KEYS:
                host = _host_of(args)
                return f"{key}@{host}" if host else None
        except Exception:
            pass
        return None                       # OS-input verbs, uploads, fills ...
    try:
        from core import taint
        if taint.needs_owner_when_tainted(key, tool):
            return None                   # outbound / write actions
    except Exception:
        return None
    host = _host_of(args)
    return f"{key}@{host}" if host else str(key or tool)


def standing_note(scope: Optional[str], key: str, level: int) -> str:
    """Text for the HUD so the owner knows what a click on CONFIRM covers."""
    mins = _standing_minutes()
    if not scope or level >= 3 or mins <= 0:
        return ""
    what = ("clicking and typing on " + scope.split("@", 1)[1]
            if scope.startswith("browser_control.interact@") else f"'{scope}'")
    hrs = mins / 60.0
    span = f"{hrs:.0f} h" if hrs >= 1 else f"{mins:.0f} min"
    return f" — CONFIRM also allows {what} for the next {span} without asking."


def _standing_load() -> dict[str, float]:
    global _standing
    if _standing is None:
        try:
            data = json.loads(_STANDING_PATH.read_text(encoding="utf-8"))
            _standing = {str(k): float(v) for k, v in data.items()}
        except Exception:
            _standing = {}
    return _standing


def _standing_save() -> None:
    try:
        _STANDING_PATH.parent.mkdir(parents=True, exist_ok=True)
        _STANDING_PATH.write_text(json.dumps(_standing or {}, indent=2), encoding="utf-8")
    except Exception:
        pass


def remember_approval(scope: Optional[str], level: int) -> bool:
    """Record the owner's approval under `scope` (computed BEFORE the HUD was
    shown, so a redirect cannot move it to a site the owner never saw).
    LVL3 and scope-less calls are never stored."""
    mins = _standing_minutes()
    if not scope or level >= 3 or mins <= 0:
        return False
    now = time.time()
    with _standing_lock:
        st = _standing_load()
        for k in [k for k, v in st.items() if v <= now]:
            st.pop(k, None)
        st[scope] = now + mins * 60.0
        _standing_save()
    return True


def has_standing(scope: Optional[str], level: int, attended: bool = True) -> bool:
    """Only the owner's live conversation may use a remembered approval:
    delegated / scheduled steps always ask (review M5)."""
    if not scope or not attended or level >= 3 or _standing_minutes() <= 0:
        return False
    if _killswitch_active():
        clear_standing()                  # an emergency stop wipes remembered consent
        return False
    with _standing_lock:
        exp = _standing_load().get(scope)
    return bool(exp and exp > time.time())


def clear_standing() -> int:
    """Forget every remembered approval. Returns how many were dropped."""
    with _standing_lock:
        n = len(_standing_load())
        _standing_load().clear()
        _standing_save()
    return n


@dataclass(frozen=True)
class Decision:
    action: str
    level: int
    key: str
    kind: str
    reason: str
    args_hash: str
    attended: bool


@dataclass
class Grant:
    """One-time permission to execute exactly (tool, args) once."""
    tool: str
    args_hash: str
    expires_at: float
    nonce: str = field(default_factory=lambda: _secrets.token_hex(16))
    used: bool = False


_grants: dict[str, Grant] = {}
_grants_lock = threading.Lock()


_UNATTENDED_FORBIDDEN = frozenset({"schedule", "goal", "agent", "role", "mode", "team"})

# Verbs that only stop or remove queued work: allowed during the emergency
# stop so the owner can clear what would run after the reset (review L2).
_STOP_SAFE = frozenset({"goal.cancel", "agent.cancel", "schedule.disable",
                        "schedule.remove", "killswitch.status"})


def _killswitch_active() -> bool:
    try:
        from core import killswitch
        return bool(killswitch.is_active())
    except Exception:
        return False


def _tid_none() -> bool:
    return _task_for_step() is None


def _task_for_step():
    try:
        from core import taint
        return taint.current_task_id()
    except Exception:
        return None


# ----------------------------------------------------------------- policy file
def _owner_policy() -> dict:
    """config/approval_policy.json (owner-edited; protected from the model by
    file_controller's protected-path rules for config/):
        {"allow_external": ["mcp__fs__read_file", "quiz"],
         "deny": ["mcp__fs__write_file"]}"""
    try:
        data = json.loads(_POLICY_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _names(policy: dict, key: str) -> frozenset:
    v = policy.get(key)
    return frozenset(str(x) for x in v) if isinstance(v, list) else frozenset()


# ------------------------------------------------------------------- evaluate
def _attended() -> bool:
    try:
        from core import confirm as _confirm
        return not _confirm.in_autonomous_step()
    except Exception:
        return False


def evaluate(tool: str, args: Optional[dict], *, kind: str,
             attended: Optional[bool] = None) -> Decision:
    """Pure policy decision for one call. Never runs anything."""
    tool = str(tool or "")
    args = dict(args or {})
    ah = _aq.hash_args({"tool": tool, "args": args})
    att = _attended() if attended is None else bool(attended)
    pol = _owner_policy()
    cls = _approval.classify(tool, args)

    def d(action, reason):
        return Decision(action, cls.level, cls.key, kind, reason, ah, att)

    if not tool or kind == UNKNOWN:
        return d(DENY, "unknown tool: not in any registry (deny by default)")
    # P4-03: the owner-selected mode narrows the live conversation's tools;
    # a task carries the mode it was CREATED in (review M1), so work delegated
    # via agent/goal/team cannot escape the mode either.
    try:
        from core import modes as _modes
        _tid = _task_for_step()
        if _tid is None:
            m = _modes.current() if att else None
        else:
            from core import tasks as _tasks_m
            mid = _tasks_m.mode_of(int(_tid))
            m = _modes.MODES.get(mid) if mid else None
        if m is not None and not m.allows(tool):
            return d(DENY, f"not available in {m.id} mode (the owner can switch modes)")
    except Exception:
        pass
    # P4-02: a delegated task runs under the role the orchestrator assigned.
    # The role is read from the task record, never from model arguments, and
    # it can only NARROW what the policy below would allow.
    try:
        from core import roles as _roles
        role = _roles.current_role()
        if role is None:
            role = _roles.role_for_task(_task_for_step())
    except Exception:
        role = None
    if role is not None:
        if not role.allows(tool, cls.key):
            return d(DENY, f"outside the '{role.id}' role's allowed tools")
        if cls.level > role.max_level:
            return d(DENY, f"level {cls.level} exceeds the '{role.id}' role's limit")
    if not att and tool in _UNATTENDED_FORBIDDEN and cls.level >= 2:
        # Review H1: unattended steps (delegated / scheduled work) may not
        # create schedules or delegate further goals - that is how injected
        # work would make itself recurring and self-propagating.
        return d(DENY, "not allowed in unattended work (schedules / goal delegation)")
    if _killswitch_active() and _standing:
        clear_standing()                  # consent given before the stop does not survive it
    if _killswitch_active() and cls.level >= 2 and cls.key not in _STOP_SAFE:
        # Emergency stop (P1.6): nothing that changes anything runs, from any
        # caller (voice, worker, scheduler, remote). Read-only stays allowed
        # so the owner can still ask what state things are in.
        return d(DENY, "the emergency stop is ON, so only read-only actions are allowed. "
                       "The owner must press the red RESUME button (bottom right of the "
                       "HUD, or Ctrl+Shift+K) before anything can be changed. Tell the "
                       "owner exactly this; do not call it an 'urgent issue'")
    if tool in _names(pol, "deny"):
        return d(DENY, "blocked by owner policy")
    if kind in (MCP, PLUGIN):
        if tool in _names(pol, "allow_external") and cls.level < 3:
            return d(ALLOW, "external tool allow-listed by owner")
        return d(ASK, f"unclassified external {kind} tool: owner approval required")
    if cls.level >= 3:
        if cls.key in SELF_GATED or tool in SELF_GATED:
            return d(DELEGATE, "LVL3 with its own on-screen confirmation")
        return d(ASK, "LVL3 irreversible action")
    # P1.7 + review M2: after outside content (web/email/files/MCP) was read
    # in this context, EVERY state-changing action (LVL2) and every
    # navigation that could carry data out needs the owner - the instruction
    # may have come from that content. Owner can relax named tools in
    # config/approval_policy.json {"taint_relaxed": [...]}.
    try:
        from core import taint
        tid = taint.current_task_id()
        src = taint.active(tid) if tid is not None else taint.active()
        if src and tool not in _names(pol, "taint_relaxed") and (
                cls.level == 2 or cls.key in taint.NAVIGATION_KEYS or tool in taint.NAVIGATION_KEYS):
            if has_standing(_standing_scope(tool, cls.key, args, kind), cls.level, att):
                return d(ALLOW, "owner already approved this kind of action (remembered)")
            return d(ASK, f"untrusted content from {src} was read; owner must confirm")
    except Exception:
        pass
    return d(ALLOW, cls.reason)


# --------------------------------------------------------------------- grants
def issue_grant(tool: str, args: Optional[dict], ttl: float) -> Grant:
    g = Grant(tool=str(tool), args_hash=_aq.hash_args({"tool": str(tool), "args": dict(args or {})}),
              expires_at=time.monotonic() + float(ttl))
    with _grants_lock:
        now = time.monotonic()
        for k in [k for k, v in _grants.items() if v.used or v.expires_at <= now]:
            _grants.pop(k, None)
        _grants[g.nonce] = g
    return g


def consume_grant(grant: Any, tool: str, args: Optional[dict]) -> tuple:
    """(ok, reason). Single use; bound to the tool and the exact arguments."""
    if not isinstance(grant, Grant):
        return False, "no grant"
    with _grants_lock:
        live = _grants.get(grant.nonce)
        if live is not grant:
            return False, "grant unknown or revoked"
        if grant.used:
            return False, "grant already used"
        if grant.expires_at <= time.monotonic():
            _grants.pop(grant.nonce, None)
            return False, "grant expired"
        if grant.tool != str(tool):
            return False, "grant is for a different tool"
        if grant.args_hash != _aq.hash_args({"tool": str(tool), "args": dict(args or {})}):
            return False, "arguments changed after approval"
        grant.used = True
        _grants.pop(grant.nonce, None)
    return True, "ok"


def revoke_grant(grant: Any) -> bool:
    if not isinstance(grant, Grant):
        return False
    with _grants_lock:
        return _grants.pop(grant.nonce, None) is not None


# ---------------------------------------------------------------------- audit
def audit(event: str, decision: Optional[Decision] = None, **fields: Any) -> None:
    rec = {"ts": round(time.time(), 3), "event": str(event)}
    if decision is not None:
        rec.update({"tool": decision.key.split(".")[0], "key": decision.key,
                    "level": decision.level, "decision": decision.action,
                    "kind": decision.kind, "attended": decision.attended,
                    "args_hash": decision.args_hash[:16], "reason": decision.reason})
    for k, v in fields.items():
        if k in ("args", "value", "text"):
            continue                      # never argument values
        rec[k] = v if isinstance(v, (int, float, bool)) or v is None else str(v)[:200]
    try:
        with _audit_lock:
            AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(AUDIT_PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass                              # auditing must never break dispatch


# ------------------------------------------------------------- enforcement API
def refusal_text(decision: Decision) -> str:
    return _refused(f"Not done: '{decision.key}' is not permitted ({decision.reason}).")


def authorize(tool: str, args: Optional[dict], *, kind: str, source: str,
              grant: Any = None, run_approved=None, title: str = "",
              detail: str = "") -> tuple:
    """Central gate. Returns (proceed: bool, text: Optional[str]).

    proceed=True  -> the caller executes the tool now (text is None)
    proceed=False -> the caller returns `text` to the model / worker and does
                     NOT execute: a refusal, or the pending-confirmation
                     sentinel (the HUD banner is up; `run_approved(grant)` will
                     execute the exact call if - and only if - a human accepts).
    """
    args = copy.deepcopy(dict(args or {}))
    if grant is not None:
        ok, why = consume_grant(grant, tool, args)
        dec = evaluate(tool, args, kind=kind)
        if ok and _killswitch_active() and dec.action == DENY:
            ok, why = False, "emergency stop is active"       # review L1
        audit("grant_use", dec, source=source, ok=ok, why=why)
        if ok:
            return True, None
        return False, _refused(f"Not done: the approval for '{tool}' is no longer valid ({why}). "
                               f"A fresh confirmation is required.")

    dec = evaluate(tool, args, kind=kind)
    audit("decision", dec, source=source)
    if dec.action in (ALLOW, DELEGATE):
        return True, None
    if dec.action == DENY:
        if _killswitch_active():
            try:
                from core import killswitch as _ks
                _ks.notify_blocked(dec.key)
            except Exception:
                pass
        return False, refusal_text(dec)

    # ASK: park behind the HUD, bound to these exact arguments.
    from core import confirm as _confirm
    if run_approved is None:
        return False, refusal_text(Decision(DENY, dec.level, dec.key, dec.kind,
                                            "no approval path for this caller",
                                            dec.args_hash, dec.attended))
    g = issue_grant(tool, args, ttl=_confirm.TIMEOUT_SECONDS + 5)
    frozen = copy.deepcopy(args)
    # Scope fixed NOW, from what the owner is about to see (review M3).
    scope = _standing_scope(tool, dec.key, frozen, dec.kind) if dec.attended else None

    def _run() -> str:
        audit("approved_run", dec, source=source)
        out = run_approved(g, copy.deepcopy(frozen))
        # Remember only after the approved call ran, so its own grant check
        # still sees the original ASK decision.
        if remember_approval(scope, dec.level):
            audit("approval_remembered", dec, source=source,
                  minutes=_standing_minutes())
        return out

    text = _confirm.request(
        key=f"policy-{dec.key}",
        title=title or f"Allow {_printable(dec.key, 60)}?",
        detail=(detail or _describe(tool, frozen, dec))
               + standing_note(scope, dec.key, dec.level),
        run=_run, category=f"lvl{dec.level}", tool=tool,
        args={"tool": tool, "args": frozen},
    )
    if not str(text).startswith(_confirm.PENDING_SENTINEL):
        revoke_grant(g)                   # nothing was raised: the grant must die
        audit("ask_refused", dec, source=source)
    return False, text


# Argument names that say WHAT is affected. They are shown first and never
# clipped, so a long harmless field cannot push the real target off the HUD.
_TARGET_KEYS = ("action", "goal", "criteria", "cron", "every_minutes", "at",
                "path", "file_path", "dst", "dst_dir", "output_path",
                "url", "host", "to", "recipient", "recipients", "command",
                "code", "id", "amount")


def _describe(tool: str, args: dict, dec: Decision) -> str:
    """HUD detail line: target fields first and in full, then the rest."""
    def j(v):
        try:
            return json.dumps(v, ensure_ascii=False, default=str)
        except Exception:
            return str(v)
    first = [f"{k}={j(args[k])}" for k in _TARGET_KEYS if k in args]
    if "name" in args:                       # a label: capped so it cannot push targets off (M4)
        first.append(f"name={j(str(args['name'])[:60])}")
    rest = {k: v for k, v in args.items() if k not in _TARGET_KEYS and k != "name"}
    tail = j(rest) if rest else ""
    room = max(0, 280 - sum(len(x) + 1 for x in first))
    if len(tail) > room:
        tail = tail[: max(0, room - 3)] + "..." if room > 3 else ""
    return f"{_printable(tool, 60)}: " + " ".join(first + ([tail] if tail else []))


def _printable(text: str, n: int) -> str:
    s = "".join(ch if ch.isprintable() else "?" for ch in str(text))
    return s if len(s) <= n else s[: n - 3] + "..."
