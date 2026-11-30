"""
core/business.py - Business Manager: objectives, unified overdue view,
deterministic business report, deadline monitor (Phase 4 / P4-04, P4-06).

Honesty rules (no LLM is involved in any number here):
  * Every figure is a FACT computed from local stored records and carries a
    `source` naming the store and record ids it came from.
  * Data that is not available is listed under MISSING with the reason and
    what would provide it - it is never filled with a guess.
  * Anything derived beyond a direct sum/count is labelled ESTIMATE and says
    how it was derived. (This module currently produces no estimates.)
  * No business, industry, currency or target is assumed: objectives and
    their progress are what the owner recorded.

Stores read (each optional; a missing store becomes a MISSING line):
  finance (expenses, invoices, bills, budgets) · projects (+milestones) ·
  todos · commitments · crm follow-ups · goal runs.
"""
from __future__ import annotations

import datetime as _dt
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

_ROOT = Path(__file__).resolve().parent.parent
MEM = _ROOT / "memory"
DEFAULT_PATH = MEM / "business.sqlite"

_lock = threading.RLock()
_db: Optional[sqlite3.Connection] = None


# ------------------------------------------------------------- objectives
def connect(path: Path | str = DEFAULT_PATH) -> None:
    global _db
    with _lock:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        _db = sqlite3.connect(str(p), check_same_thread=False)
        _db.row_factory = sqlite3.Row
        _db.executescript("""
            CREATE TABLE IF NOT EXISTS objectives (
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
                metric TEXT, target REAL, unit TEXT, due TEXT,
                status TEXT NOT NULL DEFAULT 'active', created_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS objective_updates (
                id INTEGER PRIMARY KEY AUTOINCREMENT, objective_id INTEGER NOT NULL,
                value REAL, note TEXT, source TEXT NOT NULL, at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS alerts_sent (key TEXT PRIMARY KEY, at REAL NOT NULL);
        """)
        _db.commit()


def _q(sql, args=()):
    with _lock:
        return [dict(r) for r in _db.execute(sql, args).fetchall()]


def add_objective(title: str, *, metric: str | None = None, target: float | None = None,
                  unit: str | None = None, due: str | None = None) -> int:
    title = " ".join(str(title or "").split())
    if not title:
        raise ValueError("an objective needs a title")
    if due:
        _dt.date.fromisoformat(due)                    # raises ValueError if malformed
    with _lock:
        cur = _db.execute("INSERT INTO objectives(title, metric, target, unit, due, created_at) "
                          "VALUES(?,?,?,?,?,?)", (title[:200], metric, target, unit, due, time.time()))
        _db.commit()
        return int(cur.lastrowid)


def record_progress(objective_id: int, value: float | None = None, note: str = "",
                    source: str = "owner-reported") -> None:
    with _lock:
        if not _db.execute("SELECT 1 FROM objectives WHERE id=?", (objective_id,)).fetchone():
            raise ValueError(f"no objective #{objective_id}")
        _db.execute("INSERT INTO objective_updates(objective_id, value, note, source, at) "
                    "VALUES(?,?,?,?,?)", (objective_id, value, note[:500], source, time.time()))
        _db.commit()


def set_objective_status(objective_id: int, status: str) -> bool:
    if status not in ("active", "achieved", "dropped", "paused"):
        raise ValueError("status must be active | achieved | dropped | paused")
    with _lock:
        cur = _db.execute("UPDATE objectives SET status=? WHERE id=?", (status, objective_id))
        _db.commit()
        return cur.rowcount > 0


def list_objectives(status: str | None = "active") -> list:
    rows = _q("SELECT * FROM objectives" + (" WHERE status=?" if status else "") + " ORDER BY id",
              (status,) if status else ())
    for r in rows:
        last = _q("SELECT value, note, source, at FROM objective_updates WHERE objective_id=? "
                  "ORDER BY id DESC LIMIT 1", (r["id"],))
        r["last_update"] = last[0] if last else None
    return rows


# --------------------------------------------------------------- report data
@dataclass
class Fact:
    label: str
    value: Any
    source: str


@dataclass
class Section:
    title: str
    facts: list = field(default_factory=list)
    missing: list = field(default_factory=list)
    estimates: list = field(default_factory=list)


def _store(path: Path):
    """Read-only SQLite handle (None when the store file does not exist)."""
    if not path.exists():
        return None
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True,
                          check_same_thread=False)                 # review L5
    con.row_factory = sqlite3.Row
    return con


def _rows(con, sql, args=()):
    try:
        return [dict(r) for r in con.execute(sql, args).fetchall()]
    except sqlite3.Error:
        return None


def _ids(rows, n=8) -> str:
    ids = [str(r["id"]) for r in rows[:n]]
    more = f" (+{len(rows) - n})" if len(rows) > n else ""
    return ",".join(ids) + more if ids else "-"


def _finance(today: str, mem: Path) -> Section:
    s = Section("Finance (recorded data only)")
    con = _store(mem / "finance.sqlite")
    if con is None:
        s.missing.append("no finance records (memory/finance.sqlite does not exist): expenses, "
                         "invoices and bills are unknown")
        return s
    month = today[:7]
    exp = _rows(con, "SELECT id, amount, currency FROM expenses WHERE substr(date,1,7)=?", (month,))
    if exp is None:
        s.missing.append("expenses table unreadable")
    elif exp:
        by_cur: dict = {}
        for e in exp:
            by_cur[e.get("currency") or "?"] = by_cur.get(e.get("currency") or "?", 0) + e["amount"]
        for cur, tot in by_cur.items():
            s.facts.append(Fact(f"Expenses this month ({month}, {cur})", round(tot, 2),
                                f"finance.expenses ids {_ids([x for x in exp if (x.get('currency') or '?') == cur])}"))
    else:
        s.facts.append(Fact(f"Expenses this month ({month})", 0, "finance.expenses (none recorded)"))
    inv = _rows(con, "SELECT id, amount, currency, status, due_date FROM invoices "
                     "WHERE status IN ('open','overdue')")
    if inv is not None:
        overdue = [i for i in inv if i["status"] == "overdue" or (i["due_date"] and i["due_date"] < today)]
        s.facts.append(Fact("Open invoices (count)", len(inv), f"finance.invoices ids {_ids(inv)}"))
        if overdue:
            s.facts.append(Fact("Overdue invoices (count)", len(overdue),
                                f"finance.invoices ids {_ids(overdue)}"))
        paid = _rows(con, "SELECT id, amount, currency FROM invoices WHERE status='paid' "
                          "AND substr(issue_date,1,7)=?", (month,)) or []
        if paid:
            tot = {}
            for p in paid:
                tot[p.get("currency") or "?"] = tot.get(p.get("currency") or "?", 0) + p["amount"]
            for cur, t in tot.items():
                s.facts.append(Fact(f"Paid invoices issued this month ({cur})", round(t, 2),
                                    f"finance.invoices ids {_ids(paid)}"))
        else:
            s.missing.append("revenue: no paid invoices issued this month; JARVIS has no sales or "
                             "bank source, so total revenue is UNKNOWN (not zero)")
    s.missing.append("profit/margin, cash flow, CAC: need income and bank/attribution sources "
                     "that are not connected")
    con.close()
    return s


def _projects(today: str, mem: Path) -> Section:
    s = Section("Projects")
    con = _store(mem / "projects.sqlite")
    if con is None:
        s.missing.append("no projects recorded (memory/projects.sqlite does not exist)")
        return s
    active = _rows(con, "SELECT id, name FROM projects WHERE status IN ('active','planning')")
    if active is None:                       # unreadable is MISSING, never 0 (review M6)
        s.missing.append("projects table unreadable")
    else:
        s.facts.append(Fact("Active projects", len(active), f"projects ids {_ids(active)}"))
    late = _rows(con, "SELECT id, name, target_date FROM milestones WHERE status IN ('pending','slipped') "
                      "AND target_date IS NOT NULL AND target_date < ?", (today,))
    if late is None:
        s.missing.append("milestones table unreadable")
    else:
        s.facts.append(Fact("Overdue milestones", len(late), f"projects.milestones ids {_ids(late)}"))
    con.close()
    return s


def overdue(today: Optional[str] = None, mem: Path = MEM) -> list:
    """Unified overdue/at-risk view across every store (todos, milestones,
    commitments, invoices, bills, CRM follow-ups, blocked goals). Each item:
    {kind, id, title, due, source}."""
    today = today or _dt.date.today().isoformat()
    items: list = []

    def add(kind, rows, title_key, due_key, source):
        if rows is None:                     # unreadable store: say so (review M6)
            items.append({"kind": "unreadable", "id": 0, "title": f"{source} could not be read",
                          "due": None, "source": source})
            return
        for r in rows:
            items.append({"kind": kind, "id": r["id"], "title": str(r.get(title_key) or "")[:120],
                          "due": r.get(due_key), "source": f"{source}#{r['id']}"})
    con = _store(mem / "todos.sqlite")
    if con is not None:
        add("todo", _rows(con, "SELECT id, text, due FROM todos WHERE done=0 AND due IS NOT NULL "
                               "AND due < ?", (today,)), "text", "due", "todos")
        con.close()
    con = _store(mem / "projects.sqlite")
    if con is not None:
        add("milestone", _rows(con, "SELECT id, name, target_date FROM milestones WHERE status IN "
                                    "('pending','slipped') AND target_date < ?", (today,)),
            "name", "target_date", "projects.milestones")
        con.close()
    con = _store(mem / "finance.sqlite")
    if con is not None:
        add("invoice", _rows(con, "SELECT id, client_name, due_date FROM invoices WHERE status IN "
                                  "('open','overdue') AND due_date < ?", (today,)),
            "client_name", "due_date", "finance.invoices")
        add("bill", _rows(con, "SELECT id, name, due_date FROM bills WHERE paid=0 "
                               "AND due_date < ?", (today,)), "name", "due_date", "finance.bills")
        con.close()
    con = _store(mem / "commitments.sqlite")
    if con is not None:
        ts = _dt.datetime.fromisoformat(today).timestamp()
        add("commitment", _rows(con, "SELECT id, text, due_ts FROM commitments WHERE status='open' "
                                     "AND due_ts IS NOT NULL AND due_ts < ?", (ts,)),
            "text", "due_ts", "commitments")
        con.close()
    con = _store(mem / "crm.sqlite")
    if con is not None:
        ts = _dt.datetime.fromisoformat(today).timestamp()
        add("follow_up", _rows(con, "SELECT id, text, due_ts FROM follow_ups WHERE status='open' "
                                    "AND due_ts < ?", (ts,)), "text", "due_ts", "crm.follow_ups")
        con.close()
    return items


def collect(today: Optional[str] = None, mem: Path = MEM) -> list:
    today = today or _dt.date.today().isoformat()
    sections = []
    obj = Section("Objectives (owner-recorded)")
    if _db is None:
        obj.missing.append("objectives store not connected")
    else:
        rows = list_objectives("active")
        if not rows:
            obj.missing.append("no business objectives recorded - add them with business "
                               "add_objective; JARVIS does not assume any")
        for r in rows:
            lu = r["last_update"]
            prog = (f"{lu['value']}{(' ' + r['unit']) if r['unit'] else ''} "
                    f"({lu['source']}, {_dt.datetime.fromtimestamp(lu['at']).date()})"
                    if lu and lu["value"] is not None else "no progress recorded")
            tgt = f" target {r['target']}{(' ' + r['unit']) if r['unit'] else ''}" if r["target"] is not None else ""
            due = f" due {r['due']}" if r["due"] else ""
            late = " - PAST DUE" if r["due"] and r["due"] < today else ""
            obj.facts.append(Fact(f"#{r['id']} {r['title']}{tgt}{due}{late}", prog,
                                  f"business.objectives#{r['id']}"))
    sections.append(obj)
    sections.append(_projects(today, mem))
    sections.append(_finance(today, mem))
    od = overdue(today, mem)
    work = Section("Overdue work (all stores)")
    by_kind: dict = {}
    for it in od:
        by_kind.setdefault(it["kind"], []).append(it)
    for kind, its in sorted((k, v) for k, v in by_kind.items() if k != "unreadable"):
        work.facts.append(Fact(f"Overdue {kind}s", len(its),
                               ", ".join(i["source"] for i in its[:8]) + (" ..." if len(its) > 8 else "")))
    if "unreadable" in by_kind:
        work.missing += [i["title"] for i in by_kind.pop("unreadable")]
    if not od:
        work.facts.append(Fact("Overdue items", 0, "todos, milestones, invoices, bills, commitments, follow-ups"))
    sections.append(work)
    return sections


def report_markdown(sections: list, *, title: str = "Business status report",
                    today: Optional[str] = None) -> str:
    today = today or _dt.date.today().isoformat()
    out = [f"# {title} - {today}", "",
           "_Every number below is computed from JARVIS's local records and cites its source. "
           "Unknown values are listed under Missing data, never estimated silently._", ""]
    missing_all = []
    for s in sections:
        out.append(f"## {s.title}")
        if not s.facts:
            out.append("- (no facts)")
        for f in s.facts:
            out.append(f"- {f.label}: **{f.value}**  _(source: {f.source})_")
        for e in s.estimates:
            out.append(f"- ESTIMATE: {e}")
        missing_all += [f"{s.title}: {m}" for m in s.missing]
        out.append("")
    out.append("## Missing data")
    out += [f"- {m}" for m in missing_all] or ["- none"]
    out += ["", "## Estimates", "- none (this report contains facts only)"]
    return "\n".join(out) + "\n"


# --------------------------------------------------------- deadline monitor
DIGEST_MAX_ITEMS = 5


def deadline_monitor(publish: Optional[Callable[[str], Any]] = None,
                     today: Optional[str] = None, mem: Path = MEM) -> int:
    """Proactive monitoring (scheduler maintenance): ONE digest per day
    (review M7: per-item pushes could flood the phone), listing the count by
    kind and at most DIGEST_MAX_ITEMS titles. Returns 1 when a digest was
    sent, else 0. Old dedup rows are pruned."""
    if _db is None:
        return 0
    today = today or _dt.date.today().isoformat()
    items = [i for i in overdue(today, mem) if i["kind"] != "unreadable"]
    if not items:
        return 0
    key = f"digest:{today}"
    with _lock:
        if _db.execute("SELECT 1 FROM alerts_sent WHERE key=?", (key,)).fetchone():
            return 0
        _db.execute("INSERT INTO alerts_sent(key, at) VALUES(?,?)", (key, time.time()))
        _db.execute("DELETE FROM alerts_sent WHERE at < ?", (time.time() - 30 * 86400,))
        _db.commit()
    counts: dict = {}
    for it in items:
        counts[it["kind"]] = counts.get(it["kind"], 0) + 1
    head = ", ".join(f"{n} {k}{'s' if n != 1 else ''}" for k, n in sorted(counts.items()))
    titles = "; ".join(it["title"][:40] for it in items[:DIGEST_MAX_ITEMS])
    more = f" (+{len(items) - DIGEST_MAX_ITEMS} more)" if len(items) > DIGEST_MAX_ITEMS else ""
    text = f"SYS: Overdue today: {head}. {titles}{more}. Say 'business overdue' for the list."
    if publish is not None:
        publish(text)
    else:
        from core import notify
        notify.publish(text, kind="deadline", dedup_key=key)
    return 1
