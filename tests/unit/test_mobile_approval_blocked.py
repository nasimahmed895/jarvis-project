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
    # every routing form: decorators of any verb, either quote, add_api_route / api_route
    routes = re.findall(r"""@app\.\w+\(\s*['"]([^'"]+)['"]""", src)
    routes += re.findall(r"""(?:add_api_route|api_route|add_websocket_route)\(\s*['"]([^'"]+)['"]""", src)
    assert len(routes) > 20                                       # the scan really saw the routes
    # (/api/data/predictions/resolve resolves a forecast, not an approval)
    assert not [r for r in routes if re.search(r"approv|confirm", r, re.I)]
    # no way to reach confirm.resolve from the dashboard, under any import form
    assert not re.search(r"confirm\s*\.\s*resolve|from\s+core\.confirm\s+import|import\s+core\.confirm|"
                         r"from\s+core\s+import\s+[^\n]*\bconfirm\b", src)


def test_companion_app_has_no_approve_control():
    app = ROOT / "mobile" / "jarvis_companion" / "lib"
    assert app.is_dir(), "companion app missing: this invariant must be re-pinned, not skipped"
    files = list(app.rglob("*.dart"))
    assert files
    for f in files:
        s = f.read_text(encoding="utf-8")
        code = re.sub(r"//[^\n]*", "", s)                         # comments may mention approval
        lits = re.findall(r"""['"]([^'"]*)['"]""", code)
        # any string literal (whole, or a fragment of a concatenated URL) naming approval
        assert not [x for x in lits if re.search(r"approv|confirm(?!ation)|resolve", x, re.I)
                    and ("/" in x or x.lower() in ("approve", "approval", "approvals", "resolve"))], f
