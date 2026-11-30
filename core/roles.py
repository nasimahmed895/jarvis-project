"""
core/roles.py - role registry for delegated work (Phase 4 / P4-01).

A Role is a bounded job description for an agent: what it is for, which
tools (and tool actions) it may call, the highest approval level it may even
request, and execution limits. Roles constrain DELEGATED work (goal runs and
goal-tree nodes); the live conversation with the owner is unaffected.

Trust model (P4-02):
  * A role is attached to a task by orchestration code (goal runner / goal
    tree) from the owner's request - never from a model-supplied argument,
    and an agent cannot change its task's role.
  * core.policy enforces the role on EVERY dispatch of that task's steps:
    a tool or action outside the allowlist is DENIED, whatever the model says
    about its permissions. Role limits never loosen the central policy - an
    allowed LVL3 action still needs the owner on the HUD.
  * Built-in roles are code (immutable). Owner-defined roles live in
    memory/roles.sqlite and can only be created through an owner-approved
    (LVL3) action.

Patterns in allowed_tools: "tool" (every action of that tool) or
"tool.action" (that action only). Tools that manage autonomy itself
(goal, schedule, agent, role, mode) are never allowed in any role.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = _ROOT / "memory" / "roles.sqlite"

# Never grantable to a role: these widen autonomy or permissions.
NEVER_ALLOWED = frozenset({"goal", "schedule", "agent", "role", "mode", "team", "shell",
                           "python_exec", "dev_agent", "credential", "payment"})
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,40}$")


@dataclass(frozen=True)
class Role:
    id: str
    name: str
    responsibilities: str
    allowed_tools: frozenset
    max_level: int = 2                         # highest approval level it may request
    input_schema: dict = field(default_factory=dict)
    output_schema: dict = field(default_factory=dict)
    max_steps: int = 12
    max_runtime_s: int = 1800
    max_children: int = 0                      # roles never spawn sub-goals by themselves
    builtin: bool = True

    def allows(self, tool: str, key: str) -> bool:
        """True when `tool` / `key` (tool.action) is inside the allowlist."""
        if tool in NEVER_ALLOWED or tool.split("__")[0] == "mcp":
            return False
        return tool in self.allowed_tools or key in self.allowed_tools

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "responsibilities": self.responsibilities,
                "allowed_tools": sorted(self.allowed_tools), "max_level": self.max_level,
                "input_schema": self.input_schema, "output_schema": self.output_schema,
                "max_steps": self.max_steps, "max_runtime_s": self.max_runtime_s,
                "max_children": self.max_children, "builtin": self.builtin}


_TEXT_OUT = {"type": "object", "properties": {"summary": {"type": "string"},
                                              "sources": {"type": "array"}},
             "required": ["summary", "sources"]}


def _r(id_, name, resp, tools, max_level=2, **kw) -> Role:
    return Role(id_, name, resp, frozenset(tools), max_level,
                input_schema={"type": "object", "properties": {"goal": {"type": "string"}},
                              "required": ["goal"]},
                output_schema=_TEXT_OUT, **kw)


BUILTIN: dict[str, Role] = {r.id: r for r in [
    _r("business_manager", "Business Manager",
       "Track business objectives, project health and overdue work; compile status "
       "reports from stored data; propose next actions (does not execute money moves).",
       {"business", "project", "todo", "commitments", "crm.list_contacts", "crm.search",
        "crm.due_follow_ups", "crm.stats", "finance.monthly_summary", "finance.list_invoices",
        "finance.budget_status", "finance.upcoming_bills", "report_gen", "pdf_generate"},
       max_steps=15),
    _r("research_analyst", "Research Analyst",
       "Research a question from public sources and cite them; never acts on findings.",
       {"web_search", "research", "grounded", "market_research", "youtube_video.summarize",
        "file_processor", "report_gen"}, max_level=2),
    _r("project_manager", "Project Manager",
       "Plan and track projects, milestones and tasks; flag overdue items.",
       {"project", "todo", "commitments", "calendar_manager.list",
        "google_calendar.list", "google_calendar.free_slots", "report_gen"}),
    _r("finance_analyst", "Finance Analyst",
       "Summarise recorded expenses, invoices, bills and budgets; label estimates; "
       "never pays, deletes or edits thresholds.",
       {"finance.list_expenses", "finance.monthly_summary", "finance.list_invoices",
        "finance.list_subscriptions", "finance.subscription_cost", "finance.list_budgets",
        "finance.budget_status", "finance.upcoming_bills", "report_gen"}, max_level=2),
    _r("operations_assistant", "Operations Assistant",
       "Keep routine operations moving: todos, reminders, follow-ups, simple records.",
       {"todo", "reminder", "commitments", "crm.add_follow_up", "crm.due_follow_ups",
        "crm.log", "calendar_manager.list", "google_calendar.list",
        "google_calendar.free_slots"}),
    _r("marketing_analyst", "Marketing Analyst",
       "Analyse market and audience information from public sources; drafts only, "
       "never publishes.",
       {"web_search", "research", "market_research", "grounded", "report_gen"}, max_level=2),
    _r("report_generator", "Report Generator",
       "Turn data the other roles produced into a clear report or PDF.",
       {"report_gen", "pdf_generate", "file_processor"}, max_level=2),
]}


# --------------------------------------------------------- active role scope
_current: contextvars.ContextVar[Optional[Role]] = contextvars.ContextVar("jarvis_role", default=None)


@contextlib.contextmanager
def role_scope(role: Optional[Role]):
    tok = _current.set(role)
    try:
        yield
    finally:
        _current.reset(tok)


def current_role() -> Optional[Role]:
    return _current.get()


# ------------------------------------------------------------ owner roles DB
_lock = threading.Lock()
_db: Optional[sqlite3.Connection] = None
_db_path: Optional[Path] = None


def connect(path: Path | str = DEFAULT_PATH) -> None:
    global _db, _db_path
    with _lock:
        p = Path(path)
        if _db is not None and _db_path == p:
            return
        p.parent.mkdir(parents=True, exist_ok=True)
        _db = sqlite3.connect(str(p), check_same_thread=False)
        _db.row_factory = sqlite3.Row
        _db.execute("""CREATE TABLE IF NOT EXISTS roles (
            id TEXT PRIMARY KEY, spec_json TEXT NOT NULL,
            created_at REAL NOT NULL, approved INTEGER NOT NULL DEFAULT 1)""")
        _db.commit()
        _db_path = p


def validate_spec(spec: dict) -> Role:
    """Build a custom Role from an owner spec. Raises ValueError when invalid
    or when it asks for anything a role may never have."""
    rid = str(spec.get("id") or "").strip().lower()
    if not _NAME_RE.match(rid) or rid in BUILTIN:
        raise ValueError("role id must be 3-41 lowercase chars and not a built-in role")
    tools = {str(t).strip() for t in (spec.get("allowed_tools") or []) if str(t).strip()}
    if not tools:
        raise ValueError("a role needs at least one allowed tool")
    bad = sorted(t for t in tools if t.split(".")[0] in NEVER_ALLOWED or t.startswith("mcp__"))
    if bad:
        raise ValueError(f"tools that can never be granted to a role: {bad}")
    lvl = int(spec.get("max_level", 2))
    if lvl not in (1, 2, 3):
        raise ValueError("max_level must be 1, 2 or 3")
    return Role(rid, str(spec.get("name") or rid), str(spec.get("responsibilities") or ""),
                frozenset(tools), lvl,
                input_schema=dict(spec.get("input_schema") or {}),
                output_schema=dict(spec.get("output_schema") or _TEXT_OUT),
                max_steps=max(1, min(int(spec.get("max_steps", 12)), 30)),
                max_runtime_s=max(60, min(int(spec.get("max_runtime_s", 1800)), 7200)),
                max_children=0, builtin=False)


def save_custom(spec: dict) -> Role:
    """Persist an owner-defined role. Callers must have the owner's HUD
    approval (the `role` tool's create action is LVL3)."""
    role = validate_spec(spec)
    connect(_db_path or DEFAULT_PATH)
    with _lock:
        if _db.execute("SELECT 1 FROM roles WHERE id=?", (role.id,)).fetchone():
            raise ValueError(f"role {role.id!r} already exists; delete it first (review L1)")
        _db.execute("INSERT INTO roles(id, spec_json, created_at) VALUES(?,?,?)",
                    (role.id, json.dumps(role.to_dict()), time.time()))
        _db.commit()
    return role


def delete_custom(role_id: str) -> bool:
    if _db is None:
        return False
    with _lock:
        cur = _db.execute("DELETE FROM roles WHERE id=?", (role_id,))
        _db.commit()
        return cur.rowcount > 0


def get(role_id: str) -> Optional[Role]:
    if role_id in BUILTIN:
        return BUILTIN[role_id]
    if _db is None:
        return None
    with _lock:
        row = _db.execute("SELECT spec_json FROM roles WHERE id=?", (role_id,)).fetchone()
    if not row:
        return None
    try:
        return validate_spec({**json.loads(row["spec_json"]), "id": role_id}) \
            if role_id not in BUILTIN else BUILTIN[role_id]
    except Exception:
        return None                             # a tampered row is not a role


def list_roles() -> list[Role]:
    out = list(BUILTIN.values())
    if _db is not None:
        with _lock:
            rows = _db.execute("SELECT id FROM roles ORDER BY id").fetchall()
        out += [r for r in (get(x["id"]) for x in rows) if r is not None]
    return out


# A task tagged with a role id that no longer resolves runs under this: it
# may do nothing (fail closed, P4-02).
DENY_ALL = Role("__unknown__", "Unknown role", "role could not be resolved", frozenset(),
                max_level=1, max_steps=0)


def role_for_task(task_id: Optional[int]) -> Optional[Role]:
    if task_id is None:
        return None
    try:
        from core import tasks
        rid = tasks.role_of(int(task_id))
    except Exception:
        return DENY_ALL                         # cannot tell: fail closed (review M2)
    if not rid:
        return None
    try:
        return get(rid) or DENY_ALL
    except Exception:
        return DENY_ALL


def filter_declarations(role: Role, decls: list) -> list:
    """Declarations a role's planner may see: tools with at least one allowed
    action (the action enum itself is enforced at dispatch)."""
    out = []
    for d in decls:
        name = d.get("name") if isinstance(d, dict) else getattr(d, "name", "")
        if not name or name in NEVER_ALLOWED:
            continue
        if name in role.allowed_tools or any(t.startswith(name + ".") for t in role.allowed_tools):
            out.append(d)
    return out


# ----------------------------------------------- atomic role assignment
_assign = threading.local()


@contextlib.contextmanager
def assign_on_create(role_id: Optional[str]):
    """Tasks created inside this block get `role_id` at INSERT time (via the
    core.tasks create hook), before any step exists - so the worker can never
    pick up a step of a role task while the role is still unset."""
    prev = getattr(_assign, "rid", None)
    _assign.rid = role_id
    try:
        yield
    finally:
        _assign.rid = prev


def _on_task_created(task_id: int) -> None:
    rid = getattr(_assign, "rid", None)
    if rid:
        from core import tasks
        tasks.set_role(int(task_id), rid)


try:
    from core import tasks as _tasks_mod
    _tasks_mod.add_create_hook(_on_task_created)
except Exception:                               # pragma: no cover
    pass
