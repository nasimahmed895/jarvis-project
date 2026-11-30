"""Phase 0 / C2 - dashboard security hardening.

Every test drives the real FastAPI app through TestClient (no network)."""
from __future__ import annotations

import time

import pytest

dash = pytest.importorskip("dashboard.server")
from fastapi.testclient import TestClient  # noqa: E402

pytestmark = pytest.mark.unit


@pytest.fixture
def server():
    s = dash.DashboardServer()
    return s


@pytest.fixture
def client(server):
    return TestClient(server.app)


def _login(server, client):
    key = server.new_key()
    r = client.post("/login", json={"pin": key})
    assert r.status_code == 200, r.text
    return r.json()["token"], key


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


# ------------------------------------------------------------ authentication
PROTECTED_GETS = ["/api/data/status", "/api/data/memory", "/api/data/finance",
                  "/api/data/contacts", "/api/files", "/api/v1/metrics"]


@pytest.mark.parametrize("path", PROTECTED_GETS)
def test_unauthenticated_requests_are_rejected(client, path):
    assert client.get(path).status_code == 401
    assert client.get(path, headers=_h("forged-token")).status_code == 401


def test_unauthenticated_command_and_privileged_posts_rejected(client):
    assert client.post("/api/command", json={"text": "shutdown"}).status_code == 401
    assert client.post("/api/revoke-devices").status_code == 401
    assert client.post("/api/logout").status_code == 401
    assert client.post("/api/wake").status_code == 401


def test_valid_login_grants_access_and_pin_is_single_use(server, client):
    tok, key = _login(server, client)
    assert client.get("/api/files", headers=_h(tok)).status_code == 200
    assert client.post("/login", json={"pin": key}).status_code == 401   # reuse


def test_command_from_valid_token_is_queued(server, client):
    tok, _ = _login(server, client)
    r = client.post("/api/command", headers=_h(tok), json={"text": "hello"})
    assert r.status_code == 200
    assert server._command_queue.get_nowait() == "hello"


# ------------------------------------------------------- expiry / revocation
def test_expired_token_is_rejected(server, client, monkeypatch):
    tok, _ = _login(server, client)
    assert client.get("/api/files", headers=_h(tok)).status_code == 200
    real = time.time
    monkeypatch.setattr(dash.time, "time", lambda: real() + dash.TOKEN_TTL_SECS + 5)
    assert client.get("/api/files", headers=_h(tok)).status_code == 401
    monkeypatch.setattr(dash.time, "time", real)
    assert client.get("/api/files", headers=_h(tok)).status_code == 401  # gone for good


def test_logout_revokes_token_immediately(server, client):
    tok, _ = _login(server, client)
    assert client.post("/api/logout", headers=_h(tok)).status_code == 200
    assert client.get("/api/files", headers=_h(tok)).status_code == 401
    assert client.post("/api/command", headers=_h(tok), json={"text": "x"}).status_code == 401


def test_revoke_all_kills_every_session_and_device_token(server, client):
    a, _ = _login(server, client)
    b, _ = _login(server, client)
    key = server.new_key()
    html = client.get(f"/auto-login?key={key}").text
    dev = html.split("jarvis_device_token','")[1].split("'")[0]
    assert client.post("/api/device-login", json={"device_token": dev}).status_code == 200
    r = client.post("/api/revoke-devices", headers=_h(a))
    assert r.status_code == 200 and r.json()["revoked"] == 1
    assert r.json()["sessions_revoked"] >= 3
    for t in (a, b):
        assert client.get("/api/files", headers=_h(t)).status_code == 401
    assert client.post("/api/device-login", json={"device_token": dev}).status_code == 401


def test_expired_device_token_cannot_mint_sessions(server, client, monkeypatch):
    key = server.new_key()
    html = client.get(f"/auto-login?key={key}").text
    dev = html.split("jarvis_device_token','")[1].split("'")[0]
    real = time.time
    monkeypatch.setattr(dash.time, "time", lambda: real() + dash.DEVICE_TOKEN_TTL_SECS + 5)
    assert client.post("/api/device-login", json={"device_token": dev}).status_code == 401


def test_logout_forget_device_revokes_pairing_and_its_sessions(server, client):
    key = server.new_key()
    html = client.get(f"/auto-login?key={key}").text
    tok = html.split("jarvis_token','")[1].split("'")[0]
    dev = html.split("jarvis_device_token','")[1].split("'")[0]
    t2 = client.post("/api/device-login", json={"device_token": dev}).json()["token"]
    assert client.post("/api/logout", headers=_h(tok), json={"forget_device": True}).status_code == 200
    assert client.get("/api/files", headers=_h(t2)).status_code == 401
    assert client.post("/api/device-login", json={"device_token": dev}).status_code == 401


# -------------------------------------------------------------- websockets
# Phase 3 / P3-02: the token is the FIRST message, never a URL parameter.
def _auth_ws(ws, tok):
    ws.send_json({"type": "auth", "token": tok})


def test_websocket_rejects_missing_bogus_revoked_and_cross_origin(server, client):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws") as ws:
            _auth_ws(ws, "bogus")
            ws.receive_json()
    tok, _ = _login(server, client)
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws", headers={"origin": "https://evil.example"}) as ws:
            _auth_ws(ws, tok)
            ws.receive_json()
    with pytest.raises(WebSocketDisconnect):                # first message is not auth
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "command", "text": "x"})
            ws.receive_json()
    client.post("/api/logout", headers=_h(tok))
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws") as ws:
            _auth_ws(ws, tok)
            ws.receive_json()


def test_query_string_token_is_ignored(server, client):
    from starlette.websockets import WebSocketDisconnect
    tok, _ = _login(server, client)
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws?token={tok}") as ws:
            ws.send_json({"type": "noop"})                  # no auth message
            ws.receive_json()


def test_websocket_same_origin_accepted_and_commands_queue(server, client):
    tok, _ = _login(server, client)
    with client.websocket_connect("/ws", headers={"origin": "http://testserver"}) as ws:
        _auth_ws(ws, tok)
        ws.send_json({"type": "command", "text": "status"})
        ws.send_json({"type": "noop"})            # round trip so the command is processed
    assert server._command_queue.get_nowait() == "status"


def test_revoked_token_cannot_send_on_open_socket(server, client):
    tok, _ = _login(server, client)
    with client.websocket_connect("/ws") as ws:
        _auth_ws(ws, tok)
        server._tokens.revoke(tok)                 # revoked while connected
        ws.send_json({"type": "command", "text": "rm"})
        from starlette.websockets import WebSocketDisconnect
        with pytest.raises(WebSocketDisconnect) as ei:
            for _ in range(100):                   # skip replayed history, then close
                ws.receive_json()
        assert ei.value.code == 4001
    assert server._command_queue.empty()


# ------------------------------------------------------- download tickets
def test_download_needs_a_single_use_ticket_bound_to_the_file(server, client, tmp_path):
    server._uploads_dir = tmp_path
    (tmp_path / "a.txt").write_text("A")
    (tmp_path / "b.txt").write_text("B")
    tok, _ = _login(server, client)
    assert client.get(f"/uploads/a.txt?token={tok}").status_code == 401      # old way: gone
    assert client.post("/api/download-ticket", json={"name": "a.txt"}).status_code == 401
    t = client.post("/api/download-ticket", headers=_h(tok), json={"name": "a.txt"}).json()["ticket"]
    assert client.get(f"/uploads/b.txt?ticket={t}").status_code == 401        # other file
    t = client.post("/api/download-ticket", headers=_h(tok), json={"name": "a.txt"}).json()["ticket"]
    r = client.get(f"/uploads/a.txt?ticket={t}")
    assert r.status_code == 200 and r.text == "A"
    assert client.get(f"/uploads/a.txt?ticket={t}").status_code == 401        # single use


def test_download_ticket_expires(server, client, tmp_path, monkeypatch):
    server._uploads_dir = tmp_path
    (tmp_path / "a.txt").write_text("A")
    tok, _ = _login(server, client)
    t = client.post("/api/download-ticket", headers=_h(tok), json={"name": "a.txt"}).json()["ticket"]
    real = time.time
    monkeypatch.setattr(dash.time, "time", lambda: real() + 61)
    assert client.get(f"/uploads/a.txt?ticket={t}").status_code == 401


def test_client_never_puts_the_token_in_a_url():
    from pathlib import Path
    html = (Path(dash.__file__).parent / "static" / "app.html").read_text(encoding="utf-8")
    assert "?token=" not in html and "token=${" not in html
    assert "{type:'auth', token:_authToken}" in html and "/api/download-ticket" in html


# -------------------------------------------------------- request security
def test_oversize_body_rejected_before_parsing(client):
    r = client.post("/login", content=b"x" * (dash.MAX_BODY_BYTES + 1),
                    headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_malformed_login_body_is_400_not_500(client):
    r = client.post("/login", content=b"[1,2", headers={"content-type": "application/json"})
    assert r.status_code == 400
    assert client.post("/login", json=["x"]).status_code == 400


def test_auto_login_is_rate_limited(client):
    codes = [client.get("/auto-login?key=ZZZZZZ").status_code for _ in range(14)]
    assert 429 in codes


def test_device_login_is_on_the_strict_login_bucket(client):
    codes = [client.post("/api/device-login", json={"device_token": "x"}).status_code
             for _ in range(14)]
    assert 429 in codes and codes[:10].count(401) == 10


def test_health_leaks_nothing(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_security_headers_present(client):
    r = client.get("/login")
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_webhook_failure_does_not_leak_exception_text(client, monkeypatch):
    from core import webhooks

    class Reg:
        def verify(self, *a):
            return True

        def dispatch(self, *a):
            raise RuntimeError("/Users/secret/path token=abc")
    monkeypatch.setattr(webhooks, "default_registry", lambda: Reg())
    r = client.post("/webhook/x", content=b"{}")
    assert r.status_code == 500 and "secret" not in r.text and "abc" not in r.text


# ----------------------------------------------------------- network binding
def test_bind_defaults_to_loopback(monkeypatch, tmp_path):
    monkeypatch.delenv("JARVIS_DASHBOARD_REMOTE", raising=False)
    monkeypatch.setattr(dash, "_DASH_CFG_PATH", tmp_path / "none.json")
    assert dash.remote_access_requested() is False
    assert dash.bind_plan(False, True)[:2] == ("127.0.0.1", False)


def test_remote_requires_tls(monkeypatch):
    monkeypatch.setenv("JARVIS_DASHBOARD_REMOTE", "1")
    assert dash.remote_access_requested() is True
    host, remote, why = dash.bind_plan(True, False)
    assert (host, remote) == ("127.0.0.1", False) and "TLS" in why
    assert dash.bind_plan(True, True)[:2] == ("0.0.0.0", True)


def test_remote_opt_in_via_config_file(monkeypatch, tmp_path):
    monkeypatch.delenv("JARVIS_DASHBOARD_REMOTE", raising=False)
    cfg = tmp_path / "dashboard.json"
    cfg.write_text('{"remote": true}')
    monkeypatch.setattr(dash, "_DASH_CFG_PATH", cfg)
    assert dash.remote_access_requested() is True
    monkeypatch.setenv("JARVIS_DASHBOARD_REMOTE", "0")       # env overrides file
    assert dash.remote_access_requested() is False


def test_urls_are_loopback_until_remote_enabled(server):
    assert "127.0.0.1" in server.get_url()
    server._remote_enabled = True
    assert server._ip in server.get_url()


def test_serve_never_touches_firewall_without_opt_in(server, monkeypatch, tmp_path):
    """serve() with remote off: binds 127.0.0.1 and never calls the firewall helper."""
    import asyncio
    calls, cfgs = [], []
    monkeypatch.delenv("JARVIS_DASHBOARD_REMOTE", raising=False)
    monkeypatch.setattr(dash, "_DASH_CFG_PATH", tmp_path / "none.json")
    monkeypatch.setattr(dash, "_ensure_network_access", lambda port: calls.append(port))
    monkeypatch.setattr(dash, "_ensure_certs", lambda: True)

    class FakeServer:
        def __init__(self, cfg):
            cfgs.append(cfg)

        async def serve(self):
            return None
    monkeypatch.setattr(dash.uvicorn, "Server", FakeServer)
    asyncio.run(server.serve())
    assert calls == [] and cfgs and cfgs[0].host == "127.0.0.1"
    assert server.remote_enabled() is False


def test_token_store_semantics():
    st = dash._TokenStore(ttl=100)
    t = st.issue(device="d1")
    assert t in st and len(st) == 1 and st.meta(t)["device"] == "d1"
    assert st.revoke(t) and t not in st and st.revoke(t) is False
    st.add("legacy")                                     # old set-like API still works
    assert "legacy" in st
    assert st.revoke_all() == ["legacy"] and len(st) == 0
    assert None not in st and "" not in st
