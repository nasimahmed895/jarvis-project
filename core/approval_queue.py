"""
core/approval_queue.py — durable, single-use approval records.

WHY
    core/confirm.py keeps ONE in-memory pending slot. A second request used to
    replace the first silently, nothing was persisted, nobody was recorded as
    the approver and the approval was not tied to the arguments it was granted
    for. This module is the system of record that fixes those four gaps. It
    does not show anything to the user — core/confirm.py (HUD) and a future
    dashboard are the front ends.

ROW
    id, category, tool, args_hash (sha256 of canonical JSON), summary,
    status (pending|approved|denied|expired|superseded|consumed), created_at,
    expires_at, decided_at, approver, step_id (nullable).

LIFECYCLE
    pending -> approved -> consumed          (happy path, single use)
    pending -> denied | expired | superseded (terminal)
    approved -> expired                       (never consumed in time)

WHO MAY APPROVE
    `decide()` is the ONLY transition that grants permission, and it is for
    UI / dashboard code paths ONLY (the HUD's CONFIRM button, a dashboard
    handler). It must never be wired into a tool declaration, a plugin API or
    anything an LLM can invoke. As a second line of defence the approver must
    be one of APPROVERS; labels such as "model" or "agent" are rejected.

All public methods are thread-safe (one lock around one sqlite connection).
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

STATUSES = ("pending", "approved", "denied", "expired", "superseded", "consumed")

#: Human-facing front ends that may record a decision.
APPROVERS = frozenset({"hud"})   # Phase 0 / C4: only the on-screen HUD approves

DEFAULT_TTL_SECONDS = 90.0

_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = _ROOT / "memory" / "approvals.sqlite"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS approvals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    category    TEXT NOT NULL,
    tool        TEXT NOT NULL,
    args_hash   TEXT NOT NULL,
    summary     TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'pending',
    created_at  REAL NOT NULL,
    expires_at  REAL NOT NULL,
    decided_at  REAL,
    approver    TEXT,
    step_id     INTEGER
);
CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status);
CREATE INDEX IF NOT EXISTS idx_approvals_step   ON approvals(step_id);
"""


def hash_args(args: Any) -> str:
    """sha256 of the canonical JSON form of `args` (sorted keys, no spaces)."""
    blob = json.dumps(args, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class ApprovalQueue:
    def __init__(self, path: Path | str = DEFAULT_PATH):
        self._path = str(path)
        if self._path != ":memory:":
            Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self._path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(_SCHEMA)
            self._db.commit()

    # ── helpers ─────────────────────────────────────────────────────────────
    @staticmethod
    def _now(now: float | None) -> float:
        return time.time() if now is None else float(now)

    def close(self) -> None:
        with self._lock:
            try:
                self._db.close()
            except Exception:
                pass

    # ── write API ───────────────────────────────────────────────────────────
    def request(self, category: str, tool: str, args: Any = None,
                summary: str = "", *, ttl: float = DEFAULT_TTL_SECONDS,
                step_id: int | None = None, args_hash: str | None = None,
                now: float | None = None) -> int:
        """Record a new pending approval. Returns its id. Does NOT supersede
        older rows — the caller (confirm.py) owns the single-slot policy and
        calls `supersede()` explicitly so the replacement is never silent."""
        t = self._now(now)
        h = args_hash or hash_args(args if args is not None else {})
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO approvals(category, tool, args_hash, summary, "
                "status, created_at, expires_at, step_id) "
                "VALUES(?,?,?,?, 'pending', ?, ?, ?)",
                (str(category), str(tool), h, str(summary)[:500], t,
                 t + float(ttl), step_id),
            )
            self._db.commit()
            return int(cur.lastrowid)

    def decide(self, approval_id: int, approved: bool, approver: str,
               now: float | None = None) -> bool:
        """Record the human's decision. UI / DASHBOARD CODE ONLY — never
        expose this to a tool, plugin or model. Returns True only if the row
        was still pending and unexpired (so a late click cannot approve)."""
        if approver not in APPROVERS:
            raise ValueError(f"approver must be one of {sorted(APPROVERS)}")
        t = self._now(now)
        with self._lock:
            row = self._db.execute(
                "SELECT status, expires_at FROM approvals WHERE id=?",
                (approval_id,)).fetchone()
            if row is None or row["status"] != "pending":
                return False
            if t >= row["expires_at"]:
                self._db.execute(
                    "UPDATE approvals SET status='expired', decided_at=? "
                    "WHERE id=? AND status='pending'", (t, approval_id))
                self._db.commit()
                return False
            self._db.execute(
                "UPDATE approvals SET status=?, decided_at=?, approver=? "
                "WHERE id=? AND status='pending'",
                ("approved" if approved else "denied", t, approver,
                 approval_id))
            self._db.commit()
            return True

    def supersede(self, approval_id: int, now: float | None = None) -> bool:
        """Mark a still-pending row as replaced by a newer request."""
        return self._transition(approval_id, "superseded", self._now(now))

    def expire(self, approval_id: int, now: float | None = None) -> bool:
        """Force a pending row to 'expired' (e.g. the HUD timed out)."""
        return self._transition(approval_id, "expired", self._now(now))

    def revoke(self, approval_id: int, now: float | None = None) -> bool:
        """Withdraw an approval that was never spent: pending OR approved but
        not yet consumed -> expired. A revoked row can no longer be decided or
        consumed, so the action it guarded can never run. Returns True when a
        row changed."""
        t = self._now(now)
        with self._lock:
            cur = self._db.execute(
                "UPDATE approvals SET status='expired', "
                "decided_at=COALESCE(decided_at, ?) "
                "WHERE id=? AND status IN ('pending','approved')",
                (t, approval_id))
            self._db.commit()
            return cur.rowcount > 0

    def _transition(self, approval_id: int, status: str, t: float) -> bool:
        with self._lock:
            cur = self._db.execute(
                "UPDATE approvals SET status=?, decided_at=? "
                "WHERE id=? AND status='pending'", (status, t, approval_id))
            self._db.commit()
            return cur.rowcount > 0

    def expire_due(self, now: float | None = None) -> list[int]:
        """Expire every pending or approved-but-unconsumed row past its
        deadline. Returns the ids that changed."""
        t = self._now(now)
        with self._lock:
            ids = [r["id"] for r in self._db.execute(
                "SELECT id FROM approvals WHERE status IN ('pending','approved')"
                " AND expires_at <= ?", (t,)).fetchall()]
            if ids:
                self._db.executemany(
                    "UPDATE approvals SET status='expired', "
                    "decided_at=COALESCE(decided_at, ?) WHERE id=?",
                    [(t, i) for i in ids])
                self._db.commit()
            return ids

    def consume(self, approval_id: int, args_hash: str,
                now: float | None = None) -> bool:
        """Spend an approval. True exactly once, and only if the row is
        approved, unexpired, and was granted for these exact arguments."""
        t = self._now(now)
        with self._lock:
            cur = self._db.execute(
                "UPDATE approvals SET status='consumed' "
                "WHERE id=? AND status='approved' AND args_hash=? "
                "AND expires_at > ?", (approval_id, args_hash, t))
            self._db.commit()
            return cur.rowcount > 0

    def link_step(self, approval_id: int, step_id: int) -> None:
        with self._lock:
            self._db.execute("UPDATE approvals SET step_id=? WHERE id=?",
                             (step_id, approval_id))
            self._db.commit()

    # ── read API ────────────────────────────────────────────────────────────
    def get(self, approval_id: int) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM approvals WHERE id=?",
                                   (approval_id,)).fetchone()
            return dict(row) if row else None

    def pending(self, now: float | None = None) -> list[dict]:
        t = self._now(now)
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM approvals WHERE status='pending' "
                "AND expires_at > ? ORDER BY id", (t,)).fetchall()
            return [dict(r) for r in rows]

    def for_step(self, step_id: int) -> dict | None:
        """Most recent approval linked to a worker step."""
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM approvals WHERE step_id=? ORDER BY id DESC "
                "LIMIT 1", (step_id,)).fetchone()
            return dict(row) if row else None

    def all_for_step(self, step_id: int) -> list[dict]:
        """EVERY approval linked to a worker step (a step can raise several)."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM approvals WHERE step_id=? ORDER BY id",
                (step_id,)).fetchall()
            return [dict(r) for r in rows]

    def unlinked_since(self, since: float) -> list[dict]:
        """Approvals created at/after `since` that no step has claimed."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM approvals WHERE step_id IS NULL "
                "AND created_at >= ? ORDER BY id", (since,)).fetchall()
            return [dict(r) for r in rows]


# ── process-wide default ────────────────────────────────────────────────────
_default: ApprovalQueue | None = None
_default_lock = threading.Lock()


def get_default() -> ApprovalQueue | None:
    """Lazy shared queue at memory/approvals.sqlite (override the path with
    JARVIS_APPROVALS_DB). Returns None if it cannot be opened, so callers
    degrade to the pre-queue behaviour instead of crashing."""
    global _default
    with _default_lock:
        if _default is None:
            try:
                _default = ApprovalQueue(
                    os.environ.get("JARVIS_APPROVALS_DB") or DEFAULT_PATH)
            except Exception as e:
                print(f"[approval_queue] unavailable: {e}")
                return None
        return _default


def reset_default() -> None:
    """Drop the cached default (tests)."""
    global _default
    with _default_lock:
        if _default is not None:
            _default.close()
        _default = None
