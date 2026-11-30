"""Phase 5 / P5-03: production phone approval is BLOCKED (design only,
docs/JARVIS_PHASE_5_MOBILE_APPROVAL_DESIGN.md). These tests pin that the
HUD stays the only approver until the owner authorizes a reviewed change."""
from __future__ import annotations

import re
from pathlib import Path

from core import confirm

ROOT = Path(__file__).resolve().parent.parent.parent


def test_the_hud_is_the_only_human_approver():
    assert confirm.HUMAN_APPROVERS == frozenset({"hud"})


def test_a_phone_or_dashboard_approver_cannot_accept():
    ran = []
    confirm.bind(show=lambda *a, **k: None, hide=lambda: None)
    try:
        confirm.request(key="t", title="Send email", detail="", run=lambda: ran.append(1) or "x")
        tok = confirm.pending_token()
        for who in ("phone", "dashboard", "android", "remote"):
            assert confirm.resolve(True, approver=who, token=tok) is False
        assert ran == [] and confirm.pending_token() == tok            # still pending on the HUD
        confirm.resolve(False, token=tok)
    finally:
        confirm.bind(show=None, hide=None)


def test_no_dashboard_route_can_resolve_an_approval():
    src = (ROOT / "dashboard" / "server.py").read_text(encoding="utf-8")
    routes = re.findall(r'@app\.(?:post|put|patch|delete|websocket)\("([^"]+)"', src)
    # (/api/data/predictions/resolve resolves a forecast, not an approval)
    assert routes and not [r for r in routes if re.search(r"approv|confirm", r, re.I)]
    assert "confirm.resolve(" not in src and "_confirm.resolve(" not in src


def test_companion_app_has_no_approve_control():
    app = ROOT / "mobile" / "jarvis_companion" / "lib"
    if not app.exists():
        return
    for f in app.rglob("*.dart"):
        s = f.read_text(encoding="utf-8")
        # string literals naming an approval endpoint (comments may mention approval)
        assert not re.search(r"""['"]/api/[^'"\s]*(approv|confirm)[^'"]*['"]""", s, re.I), f
