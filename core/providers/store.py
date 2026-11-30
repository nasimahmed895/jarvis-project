"""
ConversationStore — provider-neutral conversation history on SQLite.

Why it exists: each vendor keeps its own notion of a "session", and none of
them can see the others'. If the history lived inside an SDK object, switching
provider mid-conversation (fallback after a 429, or the user picking another
model) would silently drop the context. Here the history is plain
(role, content) rows keyed by session_id; every request is rebuilt from it, so
whichever provider answers next sees the whole conversation.

Privacy: the file is private user data (memory/*.sqlite is gitignored) and
deletion is user-controlled — delete_session / clear_all really remove rows.

`context_provider` is an optional zero-argument callable returning extra
memory text; it is appended to the system prompt on each build_request. That is
the seam for memory_manager.format_memory_for_prompt. A failing provider is
logged and skipped — memory must never break chat.
"""
from __future__ import annotations

import logging
import sqlite3
import time
from pathlib import Path
from typing import Callable, Optional

from core.providers.types import ChatRequest, Message

log = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "memory" / "conversations.sqlite"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role       TEXT NOT NULL,
    content    TEXT NOT NULL,
    provider   TEXT,
    model      TEXT,
    ts         REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
"""

ContextProvider = Callable[[], str]


class ConversationStore:
    def __init__(self, path: Optional[Path | str] = None,
                 context_provider: Optional[ContextProvider] = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path) if path is not None else DEFAULT_PATH
        self.context_provider = context_provider
        self._clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as con:
            con.executescript(_SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        # One short-lived connection per call: safe across threads, no handle
        # left open on the user's private data.
        con = sqlite3.connect(str(self.path), timeout=10)
        con.row_factory = sqlite3.Row
        return con

    # -- writes --------------------------------------------------------------
    def append(self, session_id: str, role: str, content: str,
               provider: Optional[str] = None, model: Optional[str] = None) -> int:
        Message(role, content)   # validates role / type
        if not session_id:
            raise ValueError("session_id is required")
        with self._conn() as con:
            cur = con.execute(
                "INSERT INTO messages(session_id, role, content, provider, model, ts) "
                "VALUES (?,?,?,?,?,?)",
                (session_id, role, content, provider, model, self._clock()))
            return int(cur.lastrowid)

    def delete_session(self, session_id: str) -> int:
        with self._conn() as con:
            return con.execute("DELETE FROM messages WHERE session_id=?",
                               (session_id,)).rowcount

    def clear_all(self) -> int:
        with self._conn() as con:
            return con.execute("DELETE FROM messages").rowcount

    # -- reads ---------------------------------------------------------------
    def history(self, session_id: str, max_chars: Optional[int] = None) -> list[Message]:
        """Chronological messages. With `max_chars`, keep the NEWEST turns that fit."""
        with self._conn() as con:
            rows = con.execute(
                "SELECT role, content FROM messages WHERE session_id=? ORDER BY id",
                (session_id,)).fetchall()
        msgs = [Message(r["role"], r["content"]) for r in rows]
        if max_chars is None:
            return msgs
        kept: list[Message] = []
        used = 0
        for m in reversed(msgs):
            if used + len(m.content) > max_chars:
                if not kept and max_chars > 0:   # newest turn alone is too long
                    kept.append(Message(m.role, m.content[-max_chars:]))
                break
            kept.append(m)
            used += len(m.content)
        kept.reverse()
        return _start_with_user(kept)

    def sessions(self) -> list[str]:
        with self._conn() as con:
            rows = con.execute("SELECT session_id FROM messages "
                               "GROUP BY session_id ORDER BY MAX(id) DESC").fetchall()
        return [r["session_id"] for r in rows]

    def count(self, session_id: Optional[str] = None) -> int:
        with self._conn() as con:
            if session_id is None:
                return con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            return con.execute("SELECT COUNT(*) FROM messages WHERE session_id=?",
                               (session_id,)).fetchone()[0]

    # -- request building ----------------------------------------------------
    def extra_context(self) -> str:
        if self.context_provider is None:
            return ""
        try:
            return (self.context_provider() or "").strip()
        except Exception as exc:  # noqa: BLE001 - memory must not break chat
            log.warning("context_provider failed: %s", type(exc).__name__)
            return ""

    def build_request(self, session_id: str, user_text: str, *, system: str = "",
                     max_history_chars: Optional[int] = 24000, record: bool = True,
                     **request_kwargs) -> ChatRequest:
        """Append the user turn, then build a ChatRequest from full history."""
        if record:
            self.append(session_id, "user", user_text)
            msgs = self.history(session_id, max_history_chars)
        else:
            msgs = self.history(session_id, max_history_chars) + [Message("user", user_text)]
        extra = self.extra_context()
        full_system = "\n\n".join(p for p in (system.strip(), extra) if p)
        return ChatRequest(messages=msgs, system=full_system, **request_kwargs)


def _start_with_user(msgs: list[Message]) -> list[Message]:
    """Some vendors require the first turn to be from the user."""
    while msgs and msgs[0].role != "user":
        msgs = msgs[1:]
    return msgs
