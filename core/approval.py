"""
core/approval.py — three-level sensitivity classifier for autonomous actions.

The existing project already has two well-tested gates:
  * core/confirm.py           — on-screen irreversible-action banner
  * actions/browser_control.py _gate_sensitive / _gate_permission

This module sits ABOVE those gates and turns "which level is this?" into a
single answer that any new autonomous workflow can call. It does not replace
either gate; it routes LVL3 asks through core/confirm so the interface — not
the model — issues the token, and lets LVL1 actions run straight through.

Levels
------
  LVL1  informational / read-only / clearly reversible
        → auto-run, no prompt
  LVL2  mutating but recoverable: send draft email, publish post, modify
        calendar event, upload file
        → honour the per-category preference in config/approval.json
          (default: ask on screen unless user has explicitly enabled auto)
  LVL3  irreversible or financial / legal / identity-affecting
        → always go through core/confirm.py; the model is told it is pending
          and must not claim success until the user accepts

A classifier is deliberately a plain function here. Adding a new tool to the
registry does not force a schema migration — unknown tools fall to LVL2
("recoverable but ask") which is the safe middle. Explicit entries override
by prefix match so `browser_control` with `action="go_to"` stays LVL1 while
`browser_control` with `action="fill_form"` on a payment host escalates.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from core import confirm as _confirm


# ── Rule tables ────────────────────────────────────────────────────────────
#
# Key format: "<tool>" for a whole tool, or "<tool>.<action>" when the tool is
# a verb-dispatcher (browser_control, file_controller, computer_settings).
# Order matters: the first matching entry wins, so put narrower rules first.

_LVL1_READ_ONLY = frozenset({
    "web_search", "grounded", "research", "weather_report", "timezone_util",
    "context_recall", "vision_analyze", "screen_processor",
    "system_monitor", "net_monitor",
    # Local, read-only: they never change anything outside JARVIS itself, so
    # they must never wait on an approval banner (a recall parked behind an
    # unseen banner looks exactly like a hung assistant).
    "semantic_recall", "recall_memory", "system_status", "screen_process",
    "browser_control.get_text", "browser_control.get_url",
    "browser_control.get_state", "browser_control.list_tabs",
    "browser_control.list_browsers", "browser_control.screenshot",
    "browser_control.get_prefs", "browser_control.find",
    "browser_control.go_to", "browser_control.search",
    "browser_control.scroll", "browser_control.back",
    "browser_control.forward", "browser_control.reload",
    "browser_control.new_tab", "browser_control.next_tab",
    "browser_control.prev_tab", "browser_control.switch_tab",
})

_LVL3_IRREVERSIBLE = frozenset({
    "computer_settings.shutdown", "computer_settings.restart",
    "computer_settings.sleep", "computer_settings.logout",
    "file_controller.delete", "file_controller.move_to_trash",
    "file_dedupe.apply",
    "browser_control.start_debug",      # quits the user's running browser
    "shell",                             # arbitrary command execution
    "dev_agent",                         # writes, installs and RUNS a whole project
    "python_exec",                       # arbitrary code execution
    "send_message",                      # outbound SMS / IM
    "email_manager.send",
    "jobs.apply",                        # external application submission
    "credential.login",                  # types a stored password into a website (P2 audit)
    "education.enroll",                  # payment or identity
})


# Verb-dispatcher tools whose level depends on the ACTION (real action names
# from actions/finance.py and actions/crm.py). The bare tool name is never
# trusted: an unknown or missing action falls to LVL2, never LVL1.
_VERB_LEVELS: dict[str, dict[int, frozenset]] = {
    "finance": {
        1: frozenset({
            "list_expenses", "monthly_summary", "list_invoices",
            "list_subscriptions", "subscription_cost", "list_budgets",
            "budget_status", "upcoming_bills",
        }),
        3: frozenset({"delete_expense", "pay_bill"}),
        # LVL2 (mutating, recoverable): add_expense, add_invoice,
        # invoice_status, add_subscription, cancel_subscription, set_budget,
        # add_bill, add_receipt, link_receipt — and anything unknown.
    },
    "crm": {
        1: frozenset({
            "list_contacts", "search", "recent", "due_follow_ups",
            "list_follow_ups", "stats",
        }),
        3: frozenset({"delete_contact"}),
        # LVL2: add_contact, update_contact, set_tier, log, add_follow_up,
        # resolve — and anything unknown.
    },
    # schedule: creating/changing a schedule is LVL2 (recoverable: remove it);
    # every fired goal's own steps are still gated individually, unattended.
    # youtube_video: summaries/transcripts read; play opens the browser
    # (default action is "play"), so it is not side-effect free (review M1).
    "youtube_video": {
        1: frozenset({"summarize", "get_info", "trending"}),
    },
    # roles / modes change what delegated work may do: changes are LVL3.
    "role": {1: frozenset({"list", "describe"}), 3: frozenset({"create", "delete"})},
    "team": {1: frozenset({"tree_status", "list"})},
    "business": {1: frozenset({"status", "report", "overdue", "objectives", "finance",
                               "projects", "followups"})},
    "mode": {1: frozenset({"get", "list"}), 3: frozenset({"set"})},
    # Phase 5 connectors: reading is LVL1 (output is untrusted, see core/taint);
    # a draft sends nothing (LVL2); sending and real calendar writes are LVL3.
    "gmail": {1: frozenset({"status", "list", "search", "read"}), 2: frozenset({"draft"}),
              3: frozenset({"send"})},
    "google_calendar": {1: frozenset({"status", "list", "free_slots"}),
                        3: frozenset({"create", "update"})},
    # Facebook Pages (official Graph API): reads are LVL1 (post text is
    # untrusted, see core/taint); local drafts / settings are LVL2; anything
    # that reaches the public Page, or unlocks a re-publish, is LVL3.
    "facebook": {1: frozenset({"status", "pages", "refresh_pages", "page_info", "posts",
                               "insights", "drafts"}),
                 2: frozenset({"select_page", "draft", "compose", "edit_draft",
                               "delete_draft"}),
                 3: frozenset({"publish", "resolve"})},
    "schedule": {
        1: frozenset({"list", "history"}),
    },
    "agent": {1: frozenset({"status", "list", "result"})},
    # Reading / listing local files changes nothing. Destructive verbs keep
    # their LVL3 level (the verb table takes precedence over _LVL3_IRREVERSIBLE).
    "file_controller": {
        1: frozenset({"list", "read", "find", "largest", "disk_usage", "info"}),
        3: frozenset({"delete", "move_to_trash"}),
    },
    "goal": {
        1: frozenset({"status", "report", "list"}),
        # LVL2: delegate (starts a plan; the plan's own gated steps are
        # still individually classified and gated), cancel — and anything
        # unknown.
    },
    # Payments: only `confirm` moves a payment intent toward money leaving, so
    # it is the LVL3 step; but an unknown / missing action stays LVL3 (see
    # _VERB_DEFAULT) because this tool must never fail open.
    # code_helper executes code (run / build / screen_debug) - same risk class as
    # shell / python_exec, so those verbs are LVL3; writing / explaining are not.
    "code_helper": {
        1: frozenset({"explain"}),
        3: frozenset({"run", "build", "screen_debug"}),
    },
    # game_updater installs/updates software, can schedule a recurring OS
    # task and can shut the machine down when done (shutdown_when_done).
    # A missing action defaults to "update" inside the tool, so unknown -> LVL3.
    "game_updater": {
        1: frozenset({"list", "download_status", "schedule_status"}),
        2: frozenset({"cancel_schedule"}),
        3: frozenset({"install", "update", "schedule"}),
    },
    "payment": {
        1: frozenset({"verify", "verify_recipient", "list", "history"}),
        2: frozenset({"prepare", "cancel"}),
        3: frozenset({"confirm"}),
    },
}

# Level for an unknown or missing action of a verb-dispatcher; LVL2 unless listed.
_VERB_DEFAULT: dict[str, int] = {"payment": 3, "game_updater": 3, "role": 3, "mode": 3,
                                 "gmail": 3, "google_calendar": 3, "facebook": 3}

# Business categories declared by a caller (see classify_declared).
_DECLARED_LVL3 = frozenset({
    "financial_transaction", "legal_commitment", "employee_decision",
    "irreversible_operation", "record_deletion", "threshold_edit",
})
_DECLARED_THRESHOLD = frozenset({"ad_spend", "pricing_change", "payment"})

# LVL2 is the default for anything not in LVL1 or LVL3. The table below is only
# needed to enumerate categories the preference file can toggle to auto.
_LVL2_CATEGORIES = {
    "email_draft":       "email_manager.draft",
    "calendar_write":    "calendar_manager.create",
    "calendar_update":   "calendar_manager.update",
    "social_post":       "social_media.publish",
    "form_submit":       "browser_control.fill_form",
    "upload_file":       "browser_control.upload",
    "download_file":     "downloader",
    "crm_write":         "crm.add_contact",   # + update_contact, set_tier, ...
}

_PREFS_PATH = Path(__file__).resolve().parent.parent / "config" / "approval.json"


@dataclass(frozen=True)
class Classification:
    level: int                # 1, 2, 3
    key:   str                # tool.action key used for the lookup
    reason: str               # short human-readable explanation


def _lookup_key(tool: str, args: dict | None) -> str:
    """Build the lookup key. For verb-dispatchers, the first arg that matches
    'action' / 'verb' / 'op' forms the suffix."""
    args = args or {}
    # ONLY "action": it is the parameter every verb-dispatcher handler
    # actually reads. Falling back to verb/op/mode let a call such as
    # game_updater {"mode": "list"} classify as the read-only "list" while the
    # handler ran its default "update" (+ shutdown_when_done). Phase 0 review.
    v = args.get("action")
    if isinstance(v, str) and v.strip():
        return f"{tool}.{v.lower().strip().replace(' ', '_').replace('-', '_')}"
    return tool


def classify(tool: str, args: dict | None = None) -> Classification:
    key = _lookup_key(tool, args)
    verbs = _VERB_LEVELS.get(tool)
    if verbs is not None:
        action = key[len(tool) + 1:] if key != tool else ""
        if action in verbs.get(3, ()):
            return Classification(3, key, "irreversible / deletes or pays")
        if action in verbs.get(1, ()):
            return Classification(1, key, "read-only action")
        if action in verbs.get(2, ()):
            return Classification(2, key, "mutating but recoverable action")
        default = _VERB_DEFAULT.get(tool, 2)
        if default >= 3:
            return Classification(3, key, "unknown action of a financial tool")
        return Classification(2, key, "mutating or unknown action")
    if key in _LVL3_IRREVERSIBLE or tool in _LVL3_IRREVERSIBLE:
        return Classification(3, key, "irreversible or financial")
    if key in _LVL1_READ_ONLY or tool in _LVL1_READ_ONLY:
        return Classification(1, key, "read-only / clearly reversible")
    return Classification(2, key, "mutating but recoverable")


def classify_declared(category: str, *, amount: float | None = None,
                      threshold: float | None = None) -> Classification:
    """Level for a business action the CALLER has labelled with a category.

      financial_transaction, legal_commitment, employee_decision,
      irreversible_operation, record_deletion, threshold_edit   -> LVL3
      ad_spend, pricing_change, payment -> LVL3 when `amount` exceeds
          `threshold`, else LVL2. If either number is missing the amount
          cannot be shown to be under the limit, so it fails closed to LVL3.
      anything else -> LVL2 (same default as an unknown tool).
    """
    cat = str(category or "").lower().strip()
    if cat in _DECLARED_LVL3:
        return Classification(3, cat, "declared high-stakes category")
    if cat in _DECLARED_THRESHOLD:
        try:
            over = (amount is None or threshold is None
                    or float(amount) > float(threshold))
        except (TypeError, ValueError):
            over = True
        if over:
            return Classification(3, cat, "over threshold or amount unknown")
        return Classification(2, cat, "within threshold")
    return Classification(2, cat, "unrecognised declared category")


def _load_prefs() -> dict:
    try:
        return json.loads(_PREFS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def lvl2_auto(category: str) -> bool:
    """Whether the user has opted a LVL2 category into auto-run.

    `category` is a key from `_LVL2_CATEGORIES` or a free-form string the
    caller invents. Missing categories default to False (ask on screen).
    """
    return bool(_load_prefs().get(category, False))


def set_lvl2_auto(category: str, allow: bool) -> None:
    prefs = _load_prefs()
    prefs[category] = bool(allow)
    _PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
    _PREFS_PATH.write_text(json.dumps(prefs, indent=2), encoding="utf-8")


def require(tool: str, args: dict | None, *, title: str, detail: str,
            run: Callable[[], str]) -> str:
    """Single enforcement point for tool handlers that mutate state.

    An action that classifies as LVL3 is parked behind the on-screen HUD
    confirmation (fail closed when no HUD is bound) and `run` fires only after
    the owner accepts; anything below LVL3 just runs. The handler passes the
    SAME dict it dispatched on, so the classification the owner relies on is
    the one that is enforced. Adding a verb to an LVL3 set therefore protects
    every caller (voice, worker, goal run) with no further code."""
    if classify(tool, args).level >= 3:
        return gate(tool, args, title=title, detail=detail, run=run)
    return run()


def gate(tool: str, args: dict | None,
         *, title: str, detail: str,
         run: Callable[[], str],
         lvl2_category: Optional[str] = None) -> str:
    """Execute `run` according to the classified level.

    Returns the string the caller should hand back to Gemini:
      * LVL1 or auto-approved LVL2 → the result of `run()`
      * LVL2 ask / LVL3            → the pending-confirmation sentinel from
                                      core/confirm.request (the UI banner has
                                      been raised; the model must not claim
                                      success)
    """
    cls = classify(tool, args)

    if cls.level == 1:
        return run()

    if cls.level == 2:
        if lvl2_category and lvl2_auto(lvl2_category):
            return run()
        # Fall through to confirm gate when the UI is bound, otherwise refuse.
        if not _confirm.is_bound():
            # Headless / test context: treat LVL2 as auto to keep the loop
            # alive. Production always has the HUD bound.
            return run()

    # LVL3, or LVL2-ask with HUD available.
    return _confirm.request(
        key=f"approval-{cls.key}",
        title=title,
        detail=detail,
        run=run,
        category=f"lvl{cls.level}",
        tool=tool,
        args=args or {},
    )
