"""
core/facebook/store.py - local Page post drafts and the publish ledger.

SQLite (memory/facebook.sqlite). Holds only what JARVIS itself wrote: draft
text, target Page id, status, and the post id Meta returned. No tokens, no
data about Facebook users.

Duplicate prevention is enforced HERE, not by the caller:
  * claim() moves a draft draft -> publishing in one UPDATE guarded by the
    status and the content fingerprint. Two concurrent publishes of the same
    draft: exactly one wins.
  * A draft whose publish outcome is UNKNOWN (network failure after the
    request left) is parked as 'unknown' and can never be claimed again
    until the owner checks the Page and resolves it (resolve_unknown).
  * the same content (fingerprint) is refused for the same Page if it was
    published in the last 24 h, whichever draft it came from.
  * a per-Page hourly cap bounds runaway loops.
"""
from __future__ import annotations

import contextlib
import hashlib
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional

_ROOT = Path(__file__).resolve().parent.parent.parent
DB_PATH = _ROOT / "memory" / "facebook.sqlite"

MAX_MESSAGE = 5000            # conservative: well under Facebook's post limit
DUP_WINDOW_S = 24 * 3600

STATUSES = ("draft", "publishing", "published", "unknown")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS fb_drafts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id     TEXT NOT NULL,
    message     TEXT NOT NULL,
    link        TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'draft',
    post_id     TEXT NOT NULL DEFAULT '',
    verified    INTEGER NOT NULL DEFAULT 0,
    created     REAL NOT NULL,
    updated     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS fb_publish_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_id    INTEGER NOT NULL,
    page_id     TEXT NOT NULL,
    fingerprint TEXT NOT NULL,          -- dup_key(): normalised, for the 24 h guard
    provider    TEXT NOT NULL,
    outcome     TEXT NOT NULL,
    post_id     TEXT NOT NULL DEFAULT '',
    at          REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS fb_log_page_at ON fb_publish_log(page_id, at);
"""


_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
_LINK_BAD = re.compile(r"[\s\x00-\x1f\x7f]")


def check_link(link: str) -> str:
    """'' or one https URL: no whitespace/control/invisible chars, <= 2048."""
    link = (link or "").strip()
    if not link:
        return ""
    if len(link) > 2048 or _LINK_BAD.search(link) or _INVISIBLE.search(link):
        raise ValueError("the link must be one https URL without spaces or control characters")
    from urllib.parse import urlparse
    u = urlparse(link)
    if u.scheme != "https" or not u.hostname:
        raise ValueError("the link must start with https://")
    return link


def dup_key(page_id: str, message: str, link: str = "") -> str:
    """Loose identity for the 24 h duplicate guard: case, whitespace and
    invisible characters do not make a post 'different'."""
    norm = " ".join(_INVISIBLE.sub("", message or "").casefold().split())
    return fingerprint(page_id, norm, (link or "").strip().casefold())


def fingerprint(page_id: str, message: str, link: str = "") -> str:
    h = hashlib.sha256()
    for part in (str(page_id), message or "", link or ""):
        h.update(part.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


class FacebookStore:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path or DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._db() as c:
            c.executescript(_SCHEMA)

    @contextlib.contextmanager
    def _db(self):
        c = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        c.row_factory = sqlite3.Row
        try:
            yield c
        finally:
            c.close()

    # -------------------------------------------------------------- drafts
    def create(self, page_id: str, message: str, link: str = "") -> dict:
        message = (message or "").strip()
        if not message:
            raise ValueError("a post needs text")
        if len(message) > MAX_MESSAGE:
            raise ValueError(f"post text is longer than {MAX_MESSAGE} characters")
        link = check_link(link)
        now = time.time()
        with self._lock, self._db() as c:
            cur = c.execute("INSERT INTO fb_drafts(page_id,message,link,created,updated) "
                            "VALUES(?,?,?,?,?)", (str(page_id), message, link or "", now, now))
            return self.get(cur.lastrowid, _c=c)

    def get(self, draft_id: int, _c: Optional[sqlite3.Connection] = None) -> dict:
        if _c is None:
            with self._db() as c:
                return self.get(draft_id, _c=c)
        row = _c.execute("SELECT * FROM fb_drafts WHERE id=?", (int(draft_id),)).fetchone()
        if row is None:
            raise KeyError(f"no draft {draft_id}")
        d = dict(row)
        d["fingerprint"] = fingerprint(d["page_id"], d["message"], d["link"])
        return d

    def list(self, status: str = "", limit: int = 20) -> list[dict]:
        q, a = "SELECT * FROM fb_drafts", []
        if status:
            q += " WHERE status=?"
            a.append(status)
        q += " ORDER BY id DESC LIMIT ?"
        a.append(max(1, min(int(limit), 100)))
        with self._db() as c:
            return [dict(r) for r in c.execute(q, a).fetchall()]

    def edit(self, draft_id: int, message: Optional[str] = None,
             link: Optional[str] = None) -> dict:
        d = self.get(draft_id)
        if d["status"] != "draft":
            raise ValueError(f"draft {draft_id} is {d['status']}; only drafts can be edited")
        msg = d["message"] if message is None else (message or "").strip()
        if not msg or len(msg) > MAX_MESSAGE:
            raise ValueError("post text must be 1-5000 characters")
        with self._lock, self._db() as c:
            n = c.execute("UPDATE fb_drafts SET message=?, link=?, updated=? "
                          "WHERE id=? AND status='draft'",
                          (msg, d["link"] if link is None else check_link(link), time.time(),
                           int(draft_id))).rowcount
        if n != 1:
            raise ValueError(f"draft {draft_id} changed state; not edited")
        return self.get(draft_id)

    def delete(self, draft_id: int) -> bool:
        with self._lock, self._db() as c:
            return c.execute("DELETE FROM fb_drafts WHERE id=? AND status='draft'",
                             (int(draft_id),)).rowcount == 1

    # ------------------------------------------------------------- publish
    # Outcomes that count against the duplicate window and the hourly cap.
    _COUNTED = "('published','unknown','publishing')"

    def published_recently(self, page_id: str, message: str, link: str = "",
                           now: Optional[float] = None) -> bool:
        with self._db() as c:
            return self._dup(c, page_id, dup_key(page_id, message, link), now or time.time())

    def count_last_hour(self, page_id: str, now: Optional[float] = None) -> int:
        with self._db() as c:
            return self._recent(c, page_id, now or time.time())

    def _dup(self, c, page_id: str, fp: str, now: float) -> bool:
        return c.execute(f"SELECT 1 FROM fb_publish_log WHERE page_id=? AND fingerprint=? "
                         f"AND outcome IN {self._COUNTED} AND at>=?",
                         (page_id, fp, now - DUP_WINDOW_S)).fetchone() is not None

    def _recent(self, c, page_id: str, now: float) -> int:
        return int(c.execute(f"SELECT COUNT(*) FROM fb_publish_log WHERE page_id=? "
                             f"AND outcome IN {self._COUNTED} AND at>=?",
                             (page_id, now - 3600)).fetchone()[0])

    def claim(self, draft_id: int, fp: str, *, max_per_hour: int = 1_000_000) -> tuple[bool, str]:
        """draft -> publishing, only if the content is still exactly `fp`, the
        same text was not posted (or is not being posted) to the Page in the
        last 24 h, and the Page's hourly cap is not reached. All checks and the
        transition happen in ONE write transaction, and a 'publishing' ledger
        row is written at once, so concurrent claims (threads or processes)
        see each other. Returns (ok, reason)."""
        now = time.time()
        with self._lock, self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                row = c.execute("SELECT page_id,message,link,status FROM fb_drafts WHERE id=?",
                                (int(draft_id),)).fetchone()
                if row is None or row["status"] != "draft":
                    c.execute("ROLLBACK")
                    return False, "it is already being published, or is no longer a draft"
                if fingerprint(row["page_id"], row["message"], row["link"]) != fp:
                    c.execute("ROLLBACK")
                    return False, "the draft changed after it was shown for approval"
                dk = dup_key(row["page_id"], row["message"], row["link"])
                if self._dup(c, row["page_id"], dk, now):
                    c.execute("ROLLBACK")
                    return False, ("identical text was already posted to this Page in the "
                                   "last 24 hours")
                if self._recent(c, row["page_id"], now) >= max_per_hour:
                    c.execute("ROLLBACK")
                    return False, f"the limit of {max_per_hour} posts per hour for this Page was reached"
                n = c.execute("UPDATE fb_drafts SET status='publishing', updated=? "
                              "WHERE id=? AND status='draft' AND page_id=? AND message=? AND link=?",
                              (now, int(draft_id), row["page_id"], row["message"],
                               row["link"])).rowcount
                if n != 1:
                    c.execute("ROLLBACK")
                    return False, "the draft changed while being claimed"
                c.execute("INSERT INTO fb_publish_log(draft_id,page_id,fingerprint,provider,"
                          "outcome,post_id,at) VALUES(?,?,?,?,?,?,?)",
                          (int(draft_id), row["page_id"], dk, "", "publishing", "", now))
                c.execute("COMMIT")
                return True, ""
            except Exception:
                c.execute("ROLLBACK")
                raise

    def finish(self, draft_id: int, outcome: str, *, provider: str, post_id: str = "",
               verified: bool = False) -> bool:
        """Close a claim: publishing -> published | unknown | draft (failed).
        Only a 'publishing' draft can be closed, so a late or duplicate call can
        never move a published/unknown draft back to 'draft'. Returns False
        when nothing was changed."""
        if outcome not in ("published", "unknown", "failed"):
            raise ValueError(outcome)
        status = "draft" if outcome == "failed" else outcome
        now = time.time()
        with self._lock, self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            n = c.execute("UPDATE fb_drafts SET status=?, post_id=?, verified=?, updated=? "
                          "WHERE id=? AND status='publishing'",
                          (status, post_id or "", int(bool(verified)), now,
                           int(draft_id))).rowcount
            if n == 1:
                c.execute("UPDATE fb_publish_log SET outcome=?, provider=?, post_id=? "
                          "WHERE draft_id=? AND outcome='publishing'",
                          (outcome, provider, post_id or "", int(draft_id)))
            c.execute("COMMIT")
        return n == 1

    def log_dry_run(self, draft_id: int, provider: str) -> None:
        """A dry run changes no draft state; it is only recorded."""
        d = self.get(draft_id)
        with self._lock, self._db() as c:
            c.execute("INSERT INTO fb_publish_log(draft_id,page_id,fingerprint,provider,outcome,"
                      "post_id,at) VALUES(?,?,?,?,?,?,?)",
                      (int(draft_id), d["page_id"], dup_key(d["page_id"], d["message"], d["link"]),
                       provider, "dry_run", "",
                       time.time()))

    def resolve_unknown(self, draft_id: int, posted: bool, post_id: str = "") -> dict:
        """Owner checked the Page after an UNKNOWN outcome. posted=True keeps the
        ledger row counted (duplicate window, hourly cap); posted=False frees
        the draft for a new, separately approved publish."""
        with self._lock, self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            n = c.execute("UPDATE fb_drafts SET status=?, post_id=CASE WHEN ?!='' THEN ? "
                          "ELSE post_id END, updated=? WHERE id=? AND status='unknown'",
                          ("published" if posted else "draft", post_id or "", post_id or "",
                           time.time(), int(draft_id))).rowcount
            if n == 1:
                c.execute("UPDATE fb_publish_log SET outcome=?, post_id=CASE WHEN ?!='' THEN ? "
                          "ELSE post_id END WHERE draft_id=? AND outcome='unknown'",
                          ("published" if posted else "failed", post_id or "", post_id or "",
                           int(draft_id)))
            c.execute("COMMIT")
        if n != 1:
            raise ValueError(f"draft {draft_id} is not in the unknown state")
        return self.get(draft_id)

    def recover_interrupted(self, older_than_s: float = 120.0) -> int:
        """A draft left in 'publishing' for longer than any Graph call can take
        (20 s timeout) means the process died mid-call. The outcome is unknown,
        so it is parked (and stays counted), never retried. Fresh claims are
        left alone: another live process may own them."""
        cutoff = time.time() - older_than_s
        with self._lock, self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            ids = [r[0] for r in c.execute("SELECT id FROM fb_drafts WHERE status='publishing' "
                                           "AND updated<?", (cutoff,)).fetchall()]
            for i in ids:
                c.execute("UPDATE fb_drafts SET status='unknown', updated=? WHERE id=?",
                          (time.time(), i))
                c.execute("UPDATE fb_publish_log SET outcome='unknown' WHERE draft_id=? "
                          "AND outcome='publishing'", (i,))
            c.execute("COMMIT")
        return len(ids)


_default: Optional[FacebookStore] = None
_dlock = threading.Lock()


def default() -> FacebookStore:
    global _default
    with _dlock:
        if _default is None:
            _default = FacebookStore()
            _default.recover_interrupted()
        return _default


def use(store: Optional[FacebookStore]) -> None:
    global _default
    with _dlock:
        _default = store
