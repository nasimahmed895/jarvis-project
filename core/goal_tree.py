"""
core/goal_tree.py - goal trees and role-scoped sub-agents (Phase 4 / P4-05).

A tree is a parent goal broken into child nodes. Each node is one goal run
(core.goal_runner, verified as usual) executed under a role (core.roles).

Controls against uncontrolled delegation:
  * Depth is fixed at ONE level: nodes are plain goal runs; roles can never
    call goal / schedule / agent / team tools, so a node cannot spawn work.
  * At most MAX_NODES nodes per tree, MAX_ACTIVE_TREES open trees and
    MAX_CONCURRENT nodes running per tree (8 GB target).
  * Dependencies form a DAG (validated); a node starts only when every
    dependency is COMPLETED. A failed / blocked / cancelled / skipped
    dependency SKIPS the node (no work runs on a broken premise).
  * A node running longer than its role's max_runtime_s is cancelled.
  * Approval boundaries are untouched: each node's steps go through the
    central policy with the node's role scope; LVL3 still needs the HUD.
  * The tree is COMPLETED only when every node completed with verified
    evidence; otherwise PARTIAL / FAILED / BLOCKED / CANCELLED, honestly.

Event-driven: GoalRunner calls on_run_closed() when a node's run closes, and
the scheduler's maintenance hook calls sweep() for runtime limits.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

from core import roles as _roles

_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = _ROOT / "memory" / "goal_tree.sqlite"

MAX_NODES = 8
MAX_ACTIVE_TREES = 3
MAX_CONCURRENT = 2
OPEN_NODE = ("pending", "running")
NODE_DONE_OK = "completed"
TERMINAL_RUN = {"completed", "partial", "failed", "blocked", "cancelled"}

_lock = threading.RLock()
_db: Optional[sqlite3.Connection] = None
_runner_fn = None          # () -> GoalRunner (injected; defaults to goal_runner.get_runner)


def connect(path: Path | str = DEFAULT_PATH) -> None:
    global _db
    with _lock:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        _db = sqlite3.connect(str(p), check_same_thread=False)
        _db.row_factory = sqlite3.Row
        _db.executescript("""
            CREATE TABLE IF NOT EXISTS trees (
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open', created_at REAL NOT NULL,
                closed_at REAL);
            CREATE TABLE IF NOT EXISTS nodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT, tree_id INTEGER NOT NULL,
                key TEXT NOT NULL, role TEXT NOT NULL, goal TEXT NOT NULL,
                criteria_json TEXT NOT NULL DEFAULT '[]', deps_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'pending', run_id INTEGER,
                started_at REAL, finished_at REAL, note TEXT NOT NULL DEFAULT '',
                UNIQUE(tree_id, key));
            CREATE INDEX IF NOT EXISTS idx_nodes_run ON nodes(run_id);
        """)
        _db.commit()


def set_runner_provider(fn) -> None:
    global _runner_fn
    _runner_fn = fn


def _runner():
    if _runner_fn is not None:
        return _runner_fn()
    from core import goal_runner
    return goal_runner.get_runner()


def _rows(sql, args=()):
    with _lock:
        return [dict(r) for r in _db.execute(sql, args).fetchall()]


def _exec(sql, args=()):
    with _lock:
        cur = _db.execute(sql, args)
        _db.commit()
        return cur


# ------------------------------------------------------------- validation
def validate(nodes: list) -> list:
    """Normalise and validate node specs. Raises ValueError."""
    if not isinstance(nodes, list) or not nodes:
        raise ValueError("a tree needs at least one node")
    if len(nodes) > MAX_NODES:
        raise ValueError(f"at most {MAX_NODES} nodes per tree")
    out, keys = [], set()
    for n in nodes:
        if not isinstance(n, dict):
            raise ValueError("each node must be an object")
        key = str(n.get("key") or "").strip()
        if not key or key in keys:
            raise ValueError(f"node keys must be unique and non-empty ({key!r})")
        role = str(n.get("role") or "").strip()
        if _roles.get(role) is None:
            raise ValueError(f"node {key!r}: unknown role {role!r}")
        goal = " ".join(str(n.get("goal") or "").split())
        if not goal:
            raise ValueError(f"node {key!r}: goal is required")
        deps = [str(d) for d in (n.get("deps") or [])]
        crit = n.get("criteria") or []
        if not isinstance(crit, list):
            raise ValueError(f"node {key!r}: criteria must be a list")
        keys.add(key)
        out.append({"key": key, "role": role, "goal": goal[:2000], "deps": deps, "criteria": crit})
    for n in out:
        for d in n["deps"]:
            if d not in keys or d == n["key"]:
                raise ValueError(f"node {n['key']!r}: bad dependency {d!r}")
    # cycle check (Kahn)
    indeg = {n["key"]: len(n["deps"]) for n in out}
    children = {n["key"]: [m["key"] for m in out if n["key"] in m["deps"]] for n in out}
    ready = [k for k, v in indeg.items() if v == 0]
    seen = 0
    while ready:
        k = ready.pop()
        seen += 1
        for c in children[k]:
            indeg[c] -= 1
            if indeg[c] == 0:
                ready.append(c)
    if seen != len(out):
        raise ValueError("dependencies contain a cycle")
    return out


# ---------------------------------------------------------------- lifecycle
def create_tree(title: str, nodes: list) -> int:
    assert _db is not None, "goal_tree.connect() not called"
    spec = validate(nodes)
    if len(_rows("SELECT id FROM trees WHERE status='open'")) >= MAX_ACTIVE_TREES:
        raise ValueError(f"at most {MAX_ACTIVE_TREES} open trees; finish or cancel one first")
    tid = int(_exec("INSERT INTO trees(title, created_at) VALUES(?, ?)",
                    (" ".join(str(title).split())[:200] or "goal tree", time.time())).lastrowid)
    for n in spec:
        _exec("INSERT INTO nodes(tree_id, key, role, goal, criteria_json, deps_json) "
              "VALUES(?,?,?,?,?,?)", (tid, n["key"], n["role"], n["goal"],
                                      json.dumps(n["criteria"]), json.dumps(n["deps"])))
    return tid


def nodes_of(tree_id: int) -> list:
    return _rows("SELECT * FROM nodes WHERE tree_id=? ORDER BY id", (tree_id,))


def get_tree(tree_id: int) -> Optional[dict]:
    r = _rows("SELECT * FROM trees WHERE id=?", (tree_id,))
    return r[0] if r else None


def advance(tree_id: int) -> list:
    """Start every node whose dependencies all COMPLETED (within the
    concurrency cap), skip nodes whose dependencies cannot complete, and
    close the tree when nothing is open. Returns keys started."""
    tree = get_tree(tree_id)
    if tree is None or tree["status"] != "open":
        return []
    started = []
    changed = True
    while changed:                                   # skips can cascade
        changed = False
        ns = nodes_of(tree_id)
        by_key = {n["key"]: n for n in ns}
        for n in ns:
            if n["status"] != "pending":
                continue
            deps = [by_key[d] for d in json.loads(n["deps_json"])]
            if any(d["status"] not in OPEN_NODE + (NODE_DONE_OK,) for d in deps):
                bad = [d["key"] for d in deps if d["status"] not in OPEN_NODE + (NODE_DONE_OK,)]
                _exec("UPDATE nodes SET status='skipped', finished_at=?, note=? WHERE id=?",
                      (time.time(), f"skipped: dependency {', '.join(bad)} did not complete", n["id"]))
                changed = True
    ns = nodes_of(tree_id)
    by_key = {n["key"]: n for n in ns}
    running = sum(1 for n in ns if n["status"] == "running")
    for n in ns:
        if running >= MAX_CONCURRENT:
            break
        if n["status"] != "pending":
            continue
        if not all(by_key[d]["status"] == NODE_DONE_OK for d in json.loads(n["deps_json"])):
            continue
        runner = _runner()
        if runner is None:
            _exec("UPDATE nodes SET note=? WHERE id=?", ("waiting: goal runner not configured", n["id"]))
            break
        _exec("UPDATE nodes SET status='running', started_at=? WHERE id=?", (time.time(), n["id"]))
        try:
            run = runner.delegate(n["goal"], json.loads(n["criteria_json"]) or None, role=n["role"])
        except Exception as exc:
            _exec("UPDATE nodes SET status='failed', finished_at=?, note=? WHERE id=?",
                  (time.time(), f"could not start: {type(exc).__name__}: {str(exc)[:200]}", n["id"]))
            continue
        _exec("UPDATE nodes SET run_id=? WHERE id=?", (run.id, n["id"]))
        started.append(n["key"])
        running += 1
        if run.status in TERMINAL_RUN:              # closed at once (blocked / fast task)
            _apply_run(n["id"], run)
    _maybe_close(tree_id)
    if started:
        # a node that closed synchronously may unblock others
        for n in nodes_of(tree_id):
            if n["status"] == "pending":
                return started + advance(tree_id)
    return started


def _apply_run(node_id: int, run) -> None:
    try:
        from core import verification
        status = verification.effective_status(run)
    except Exception:
        status = getattr(run, "status", "failed")
    status = status if status in TERMINAL_RUN else "failed"
    _exec("UPDATE nodes SET status=?, finished_at=? WHERE id=? AND status='running'",
          (status, time.time(), node_id))


def on_run_closed(run) -> None:
    """GoalRunner close listener: record the node result and advance."""
    if _db is None:
        return
    rows = _rows("SELECT * FROM nodes WHERE run_id=?", (int(run.id),))
    for n in rows:
        _apply_run(n["id"], run)
        advance(n["tree_id"])


def _maybe_close(tree_id: int) -> None:
    ns = nodes_of(tree_id)
    if any(n["status"] in OPEN_NODE for n in ns):
        return
    st = {n["status"] for n in ns}
    if st == {NODE_DONE_OK}:
        final = "completed"
    elif "cancelled" in st and not (st - {"cancelled", "skipped", NODE_DONE_OK}):
        final = "cancelled"
    elif NODE_DONE_OK in st or "partial" in st:
        final = "partial"
    elif st <= {"blocked", "skipped"}:
        final = "blocked"
    else:
        final = "failed"
    _exec("UPDATE trees SET status=?, closed_at=? WHERE id=? AND status='open'",
          (final, time.time(), tree_id))


def cancel(tree_id: int) -> dict:
    """Owner cancel: running node runs are cancelled (their approvals are
    withdrawn by the goal runner), pending nodes never start."""
    runner = _runner()
    for n in nodes_of(tree_id):
        if n["status"] == "running" and n["run_id"] and runner is not None:
            try:
                runner.cancel(int(n["run_id"]), wait=0)
            except Exception:
                pass
            _exec("UPDATE nodes SET status='cancelled', finished_at=? WHERE id=? AND status='running'",
                  (time.time(), n["id"]))
        elif n["status"] == "pending":
            _exec("UPDATE nodes SET status='cancelled', finished_at=? WHERE id=?",
                  (time.time(), n["id"]))
    _maybe_close(tree_id)
    return status(tree_id)


def sweep(now: Optional[float] = None) -> int:
    """Maintenance: cancel nodes past their role's max_runtime_s. Returns
    the number cancelled."""
    if _db is None:
        return 0
    now = now or time.time()
    killed = 0
    runner = _runner()
    for n in _rows("SELECT * FROM nodes WHERE status='running'"):
        role = _roles.get(n["role"])
        limit = role.max_runtime_s if role else 600
        if n["started_at"] and now - n["started_at"] > limit:
            if runner is not None and n["run_id"]:
                try:
                    runner.cancel(int(n["run_id"]), wait=0)
                except Exception:
                    pass
            _exec("UPDATE nodes SET status='cancelled', finished_at=?, note=? WHERE id=?",
                  (now, f"cancelled: exceeded the {limit}s runtime limit of role {n['role']}", n["id"]))
            killed += 1
            advance(n["tree_id"])
    return killed


def status(tree_id: int) -> dict:
    t = get_tree(tree_id)
    if t is None:
        return {}
    ns = nodes_of(tree_id)
    return {"id": t["id"], "title": t["title"], "status": t["status"],
            "progress": f"{sum(n['status'] == NODE_DONE_OK for n in ns)}/{len(ns)} completed",
            "nodes": [{"key": n["key"], "role": n["role"], "status": n["status"],
                       "run_id": n["run_id"], "deps": json.loads(n["deps_json"]),
                       "note": n["note"]} for n in ns]}


def list_trees(limit: int = 20) -> list:
    return _rows("SELECT * FROM trees ORDER BY id DESC LIMIT ?", (int(limit),))


# ------------------------------------------------------------- templates
def template(name: str, topic: str) -> list:
    """Reusable multi-agent patterns (no business assumed; the owner's topic
    fills them in)."""
    topic = " ".join(str(topic or "").split())[:300]
    if not topic:
        raise ValueError("a topic is required")
    if name == "research_report":
        return [
            {"key": "research", "role": "research_analyst",
             "goal": f"Research {topic} from public sources and list the findings with their source URLs",
             "deps": []},
            {"key": "analysis", "role": "research_analyst",
             "goal": f"Compare and critique the findings about {topic}; separate facts from claims",
             "deps": ["research"]},
            {"key": "report", "role": "report_generator",
             "goal": f"Write a short report on {topic} from the analysis, citing every source",
             "deps": ["analysis"]},
        ]
    if name == "business_review":
        return [
            {"key": "status", "role": "business_manager",
             "goal": f"Produce the business status report for {topic} from stored records", "deps": []},
            {"key": "finance", "role": "finance_analyst",
             "goal": f"Summarise recorded finances relevant to {topic}; list missing data", "deps": []},
            {"key": "summary", "role": "report_generator",
             "goal": f"Combine the status and finance summaries for {topic} into one report",
             "deps": ["status", "finance"]},
        ]
    raise ValueError(f"unknown template {name!r}; use research_report or business_review")
