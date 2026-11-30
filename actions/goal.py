"""
Goal delegation action - hand a multi-step objective to JARVIS and get a
VERIFIED, evidence-based outcome back.

Thin wrapper over ``core/goal_runner.py``. The runner is built once by main.py
(``goal_runner.configure(...)``); if that has not happened this action says so
instead of crashing.

Trust boundary: every parameter here is written by the model. Nothing it sends
can switch off independent verification (there is deliberately no "accept
self-verification" parameter) and all input is bounded and type-checked.
"""
from __future__ import annotations

import json
from typing import Any

from core import goal_runner as _gr

MAX_CRITERIA_JSON_CHARS = 4000
_NOT_CONFIGURED = ("The goal engine is not configured in this session, so I cannot "
                   "delegate or inspect goals right now. Nothing was started.")


def _runner():
    return _gr.get_runner()


def _parse_criteria(raw: Any):
    """-> (list | None, error | None). Accepts a JSON string or a list of
    objects / plain strings."""
    if raw is None or raw == "" or raw == []:
        return None, None
    if isinstance(raw, str):
        if len(raw) > MAX_CRITERIA_JSON_CHARS:
            return None, "criteria is too long; give at most 6 short criteria"
        try:
            raw = json.loads(raw)
        except ValueError:
            return None, "criteria must be a JSON list, e.g. [{\"text\": \"...\", \"kind\": \"judged\"}]"
    if not isinstance(raw, list):
        return None, "criteria must be a JSON list"
    for item in raw:
        if not isinstance(item, (dict, str)):
            return None, "each criterion must be an object or a string"
    return raw, None


def _run_id(parameters: dict):
    raw = parameters.get("id")
    if isinstance(raw, bool):
        return None
    try:
        rid = int(raw)
    except (TypeError, ValueError):
        return None
    return rid if rid > 0 else None


def _do_delegate(r, parameters: dict) -> str:
    goal = parameters.get("goal")
    if not isinstance(goal, str) or not goal.strip():
        return "goal delegate: provide a 'goal' string describing the outcome you want."
    criteria, err = _parse_criteria(parameters.get("criteria"))
    if err:
        return f"goal delegate: {err}. Nothing was started."
    try:
        run = r.delegate(goal, criteria)
    except ValueError as e:
        return f"goal delegate: {e}. Nothing was started."
    except Exception as e:
        return f"goal delegate failed ({type(e).__name__}): {str(e)[:200]}. Nothing was started."
    if run.task_ids and run.status in ("executing", "verifying"):
        warn = list(run.feasibility.warnings) if run.feasibility else []
        tail = ("\nNote: " + "; ".join(warn)) if warn else ""
        return (f"Goal #{run.id} accepted and running as task #{run.task_ids[-1]} with "
                f"{len(run.criteria)} acceptance criteria. It is NOT done yet. Results are "
                f"verified with evidence afterwards; do not tell the user it is complete "
                f"until goal report {run.id} says COMPLETED.{tail}")
    if run.task_ids and run.status in ("completed", "partial", "cancelled", "blocked", "failed"):
        # A fast task can finish (and be verified) before delegate() returns.
        from core import verification as _v
        label = _v.LABELS.get(_v.effective_status(run), "ATTEMPTED")
        return (f"Goal #{run.id} was accepted and already finished: {label}. "
                f"Read goal report {run.id} for the evidence before telling the user "
                f"anything; only COMPLETED may be reported as done.")
    why = "; ".join(run.blockers) or "see the report"
    if run.status == "blocked":
        return (f"Goal #{run.id} is BLOCKED and nothing was executed: {why}\n"
                f"Needed from the owner: see goal report {run.id}.")
    return f"Goal #{run.id} could not be started ({run.status}): {why}. Nothing was executed."


def _do_status(r, parameters: dict) -> str:
    rid = _run_id(parameters)
    if rid is None:
        return "goal status: provide a positive integer 'id'."
    st = r.status(rid)
    if st is None:
        return f"No goal run #{rid}."
    lines = [f"Goal #{st['id']}: {st['label']} ({st['status']}) - {st['goal'][:120]}"]
    if st["task"]:
        lines.append(f"Task: {st['task']}")
    for c in st["criteria"]:
        lines.append(f"- [{c['state'].upper()}] {c['id']}: {c['text']}")
    for b in st["blockers"]:
        lines.append(f"Blocker: {b}")
    if st["status"] in ("executing", "verifying", "accepted", "planning"):
        lines.append("Not finished: do not claim completion yet.")
    return "\n".join(lines)


def _do_report(r, parameters: dict) -> str:
    rid = _run_id(parameters)
    if rid is None:
        return "goal report: provide a positive integer 'id'."
    rep = r.report(rid)
    return rep if rep is not None else f"No goal run #{rid}."


def _do_list(r, parameters: dict) -> str:
    runs = r.list_runs(20)
    if not runs:
        return "No goals have been delegated yet."
    from core import verification as _v
    return "\n".join(
        f"#{g.id} [{_v.LABELS.get(_v.effective_status(g), 'ATTEMPTED')}] {g.goal[:100]}"
        for g in runs)


def _do_cancel(r, parameters: dict) -> str:
    rid = _run_id(parameters)
    if rid is None:
        return "goal cancel: provide a positive integer 'id'."
    before = r.get(rid)
    if before is None:
        return f"No goal run #{rid}."
    was_open = before.status in ("accepted", "planning", "executing", "verifying")
    run = r.cancel(rid)
    if run is None:
        return f"No goal run #{rid}."
    if not was_open:
        return (f"Goal #{rid} was already finished ({run.status}); nothing to cancel. "
                f"See goal report {rid}.")
    if run.status == "cancelled":
        return (f"Goal #{rid} CANCELLED. Running steps were stopped and any pending "
                f"approvals withdrawn. A tool already mid-call cannot be interrupted, so "
                f"check goal report {rid} for what was actually achieved before the cancel.")
    return (f"Goal #{rid}: cancel requested but the run is still {run.status}; "
            f"check goal status {rid}.")


_ACTIONS = {"delegate": _do_delegate, "status": _do_status,
            "report": _do_report, "list": _do_list, "cancel": _do_cancel}


def goal(parameters: dict, player=None, speak=None) -> str:
    """Dispatch goal actions. Never raises."""
    params = parameters if isinstance(parameters, dict) else {}
    action = str(params.get("action") or "").strip().lower()
    fn = _ACTIONS.get(action)
    if fn is None:
        return f"goal: unknown action {action!r}. Actions: delegate | status | report | list | cancel"
    r = _runner()
    if r is None:
        return _NOT_CONFIGURED
    try:
        return fn(r, params)
    except Exception as e:
        return f"goal {action} failed ({type(e).__name__}): {str(e)[:200]}"


TOOL = {
    "name": "goal",
    "description": (
        "Delegate a multi-step objective and get a VERIFIED, evidence-based outcome. "
        "Use 'delegate' when the owner hands you a goal that needs several steps or "
        "tools ('prepare X and save it to Y', 'research A then write B'); NOT for a "
        "single simple request - just do those directly. JARVIS derives checkable "
        "acceptance criteria, plans, runs the steps in the background (risky steps "
        "still ask the owner for approval), then verifies every criterion against "
        "real evidence and produces a report. delegate returns immediately: the goal "
        "is NOT done. NEVER tell the owner a goal is complete or successful until "
        "'report' shows COMPLETED; PARTIALLY COMPLETED, ATTEMPTED or BLOCKED must be "
        "reported as exactly that, with what is missing. If the owner has measurable "
        "success conditions pass them as 'criteria'; if no usable criteria exist the "
        "goal is BLOCKED and you must ask the owner what 'done' means. Use 'status' "
        "for progress, 'report' for the evidence report, 'list' for recent goals, "
        "'cancel' (with id) when the owner tells you to stop a goal: it stops running "
        "steps, withdraws pending approvals and closes the goal as CANCELLED."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action":   {"type": "STRING", "description": "delegate | status | report | list | cancel"},
            "goal":     {"type": "STRING", "description": "For delegate: the outcome the owner wants, in plain language."},
            "criteria": {"type": "STRING", "description": (
                "For delegate, optional: JSON list of acceptance criteria the owner stated, "
                "e.g. [{\"text\": \"File ~/q3.csv exists\", \"kind\": \"deterministic\", "
                "\"spec\": {\"kind\": \"file_exists\", \"path\": \"/Users/me/q3.csv\"}}] "
                "or plain strings (checked by an independent model).")},
            "id":       {"type": "INTEGER", "description": "Goal run id for status / report / cancel."},
        },
        "required": ["action"],
    },
    "handler": goal,
}
