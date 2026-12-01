"""
core/connectors/meta_sandbox.py - local stand-in for MetaPages (Facebook P1).

One JSON file, no network. "Publishing" appends to the file's post list.
Every status, Page name and post id says SANDBOX so sandbox data can never be
mistaken for a real Page. Used by the automated tests and by the owner to try
the facebook tool before connecting a Meta app (connectors.json
"facebook": "sandbox").
"""
from __future__ import annotations

import datetime as _dt
import json
import threading
from pathlib import Path

from core.connectors.base import ConnectorError
from core.connectors.meta import Page, PermissionMissing, Post, seg

_lock = threading.Lock()


class SandboxPages:
    name = "sandbox"

    def __init__(self, path: Path):
        self.path = Path(path)
        # Test hooks: make the next publish fail definitely / with unknown outcome.
        self.fail_next: str = ""

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError) as e:
            raise ConnectorError(f"sandbox data unreadable: {e.__class__.__name__}") from None
        data.setdefault("pages", {})
        data.setdefault("posts", [])
        data.setdefault("seq", 1)
        return data

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def status(self) -> dict:
        return {"provider": "sandbox", "connected": True, "validated": False,
                "pages": len(self._load()["pages"]),
                "note": "SANDBOX: local test Pages, nothing reaches Facebook"}

    def list_pages(self) -> list[Page]:
        with _lock:
            pages = self._load()["pages"]
        return [Page(id=pid, name=r.get("name", ""), category=r.get("category", ""),
                     tasks=list(r.get("tasks") or [])) for pid, r in sorted(pages.items())]

    def refresh_pages(self) -> list[Page]:
        return self.list_pages()

    def get_page(self, page_id: str) -> Page:
        for p in self.list_pages():
            if p.id == str(page_id):
                return p
        raise ConnectorError(f"Page {page_id} is not among the connected Pages")

    def page_info(self, page_id: str) -> dict:
        p = self.get_page(seg(page_id, "page id"))
        return {"id": p.id, "name": p.name, "category": p.category,
                "followers_count": 0, "link": ""}

    def list_posts(self, page_id: str, limit: int = 10) -> list[Post]:
        pid = seg(page_id, "page id")
        self.get_page(pid)
        with _lock:
            posts = [x for x in self._load()["posts"] if x["page_id"] == pid]
        posts.sort(key=lambda x: x["created_time"], reverse=True)
        return [Post(id=x["id"], message=x["message"], created_time=x["created_time"])
                for x in posts[:max(1, min(int(limit), 50))]]

    def get_post(self, page_id: str, post_id: str) -> Post:
        for p in self.list_posts(page_id, 50):
            if p.id == post_id:
                return p
        raise ConnectorError("not found")

    def publish(self, page_id: str, message: str, link: str = "") -> str:
        from core.connectors.meta import GraphError
        pid = seg(page_id, "page id")
        page = self.get_page(pid)
        if not page.can("CREATE_CONTENT"):
            raise PermissionMissing(f"your role on Page '{page.name}' does not include "
                                    f"CREATE_CONTENT", kind="permission")
        if self.fail_next:
            mode, self.fail_next = self.fail_next, ""
            if mode == "unknown":
                raise GraphError("network error talking to Meta: Timeout",
                                 definite=False, kind="network")
            raise GraphError("Meta API error 400/100 invalid parameter", code=100, status=400)
        with _lock:
            data = self._load()
            n = int(data["seq"])
            data["seq"] = n + 1
            post_id = f"{pid}_sandbox{n}"
            data["posts"].append({"id": post_id, "page_id": pid,
                                  "message": message + (f"\n{link}" if link else ""),
                                  "created_time": _dt.datetime.now().isoformat(timespec="seconds")})
            self._save(data)
        return post_id

    def insights(self, page_id: str, metrics: list[str], period: str = "day") -> list[dict]:
        pid = seg(page_id, "page id")
        self.get_page(pid)
        n = len(self.list_posts(pid, 50))
        return [{"metric": seg(m, "metric"), "period": period,
                 "values": [{"value": 0, "end_time": "SANDBOX (no real data)"}],
                 "note": f"SANDBOX: {n} sandbox posts"} for m in metrics[:10]]

    def revoke(self) -> bool:
        return True


def seed(path: Path) -> None:
    """Clearly fake Pages for trying the tool (owner-run or tests)."""
    data = {"seq": 1, "posts": [], "pages": {
        "100000000000001": {"name": "[SANDBOX] Demo Shop", "category": "Shopping & retail",
                            "tasks": ["ANALYZE", "ADVERTISE", "MODERATE", "CREATE_CONTENT",
                                      "MANAGE"]},
        "100000000000002": {"name": "[SANDBOX] Read-only Page", "category": "Community",
                            "tasks": ["ANALYZE"]},
    }}
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=1), encoding="utf-8")
