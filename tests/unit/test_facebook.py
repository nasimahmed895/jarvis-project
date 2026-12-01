"""Facebook Phase 1 vertical slice: Meta Graph client, token store, Page
provider, local draft store and the `facebook` tool's approval-bound publish.

No test touches the network or the real Keychain: Meta is a recorded fake,
the Keychain is in memory, Pages come from the sandbox provider."""
from __future__ import annotations

import json
import threading
import time

import pytest

from core import approval, confirm, connectors, killswitch, policy, taint
from core.connectors import meta, meta_sandbox
from core.facebook import store as fbstore
from core.tool_result import is_failure


# ------------------------------------------------------------------ fakes
class FakeKeychain:
    def __init__(self, available=True):
        self.items, self.available = {}, available

    def keychain_get(self, name):
        return self.items.get(name)

    def store_secret(self, name, value):
        if not self.available:
            return "file"
        self.items[name] = value
        return "keychain"

    def keychain_delete(self, name):
        return self.items.pop(name, None) is not None


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.content = json.dumps(self._body).encode()

    def json(self):
        return self._body


class FakeHttp:
    """Answers from a list per (METHOD, url-suffix); records every call."""

    def __init__(self, routes=None):
        self.routes, self.calls = routes or {}, []

    def request(self, method, url, params=None, data=None, headers=None, timeout=None):
        self.calls.append({"method": method, "url": url, "params": dict(params or {}),
                           "data": data, "headers": headers or {}})
        for (m, suffix), answers in self.routes.items():
            if m == method and url.split("?")[0].endswith(suffix):
                a = answers.pop(0) if isinstance(answers, list) and len(answers) > 1 else (
                    answers[0] if isinstance(answers, list) else answers)
                if isinstance(a, Exception):
                    raise a
                return a
        return Resp(404, {"error": {"message": "no route", "code": 803}})


def _meta(granted=("pages_show_list", "pages_read_engagement", "pages_manage_posts",
                   "read_insights"), routes=None, expires=None, tasks=("CREATE_CONTENT",)):
    kc = FakeKeychain()
    tok = meta.MetaTokens(keychain=kc)
    tok.save_app("123456789", "app-SECRET")
    tok.save_user("user-SECRET-TOKEN", expires if expires is not None else time.time() + 86400,
                  list(granted))
    tok.save_pages({"111": {"name": "Shop", "category": "Retail", "tasks": list(tasks),
                            "token": "page-SECRET-TOKEN"}})
    http = FakeHttp(routes or {})
    client = meta.GraphClient("v26.0", http=http, sleep=lambda s: None, app_secret="app-SECRET")
    return meta.MetaPages(tok, client), http, kc


# ------------------------------------------------------------------ fixtures
@pytest.fixture
def fb(tmp_path, monkeypatch):
    """Sandbox Facebook + isolated draft store + isolated connectors.json."""
    monkeypatch.setattr(connectors, "CONFIG_PATH", tmp_path / "connectors.json")
    monkeypatch.setattr(connectors, "FB_SANDBOX_PATH", tmp_path / "fb.json")
    meta_sandbox.seed(tmp_path / "fb.json")
    connectors.save_facebook(facebook="sandbox")
    st = fbstore.FacebookStore(tmp_path / "fb.sqlite")
    fbstore.use(st)
    yield st
    fbstore.use(None)
    connectors.reset()


@pytest.fixture
def hud():
    shown, logs = [], []
    confirm.bind(show=lambda title, detail, *a, **k: shown.append((title, detail)),
                 hide=lambda: None, log=logs.append)
    yield shown, logs
    confirm.bind(show=None, hide=None)


def _approve():
    assert confirm.resolve(True, token=confirm.pending_token())


def _wait(pred, s=3.0):
    end = time.monotonic() + s
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def _fb(**p):
    from actions.facebook import facebook
    return facebook(p)


SHOP = "100000000000001"
READONLY = "100000000000002"


# ------------------------------------------------------------------ permissions
def test_permissions_are_least_privilege_per_capability():
    assert meta.permissions_for(["pages.read"]) == ["pages_read_engagement", "pages_show_list"]
    assert "pages_manage_posts" in meta.permissions_for(["pages.publish"])
    assert "read_insights" not in meta.permissions_for(["pages.publish"])
    with pytest.raises(ValueError):
        meta.permissions_for(["profile.post"])


# ------------------------------------------------------------------ client
def test_client_puts_token_in_header_never_in_url_and_adds_appsecret_proof():
    prov, http, _ = _meta(routes={("GET", "/111"): Resp(200, {"id": "111", "name": "Shop"})})
    prov.page_info("111")
    c = http.calls[-1]
    assert c["url"] == "https://graph.facebook.com/v26.0/111"
    assert "SECRET" not in c["url"] and "access_token" not in c["params"]
    assert c["headers"]["Authorization"] == "Bearer page-SECRET-TOKEN"
    assert c["params"]["appsecret_proof"] == meta.appsecret_proof("page-SECRET-TOKEN", "app-SECRET")


@pytest.mark.parametrize("bad", ["../me", "111/../../x", "https://evil", "a b", ""])
def test_client_rejects_unsafe_path_segments(bad):
    c = meta.GraphClient(http=FakeHttp())
    with pytest.raises(ValueError):
        c.url(bad)


def test_client_rejects_bad_version():
    with pytest.raises(ValueError):
        meta.GraphClient("26", http=FakeHttp())


def test_reads_retry_transient_errors_then_succeed():
    prov, http, _ = _meta(routes={("GET", "/111"): [Resp(500, {}), Resp(503, {}),
                                                    Resp(200, {"id": "111"})]})
    assert prov.page_info("111")["id"] == "111"
    assert len(http.calls) == 3


def test_writes_are_never_retried_and_report_unknown_outcome():
    prov, http, _ = _meta(routes={("POST", "/111/feed"): Resp(502, {})})
    with pytest.raises(meta.GraphError) as e:
        prov.publish("111", "hello")
    assert e.value.definite is False
    assert len([c for c in http.calls if c["method"] == "POST"]) == 1


def test_network_failure_on_write_is_unknown_not_failed():
    prov, http, _ = _meta(routes={("POST", "/111/feed"): TimeoutError("x")})
    with pytest.raises(meta.GraphError) as e:
        prov.publish("111", "hello")
    assert e.value.definite is False and "TimeoutError" in str(e.value)


def test_error_mapping_token_rate_permission_and_redaction():
    def one(body, status=400):
        prov, _, _ = _meta(routes={("GET", "/111"): Resp(status, body)})
        with pytest.raises(meta.GraphError) as e:
            prov.page_info("111")
        return e.value
    assert isinstance(one({"error": {"code": 190, "message": "expired"}}), meta.TokenInvalid)
    assert isinstance(one({"error": {"code": 4, "message": "slow"}}), meta.RateLimited)
    assert isinstance(one({"error": {"code": 200, "message": "x"}}), meta.PermissionMissing)
    e = one({"error": {"code": 100, "message": "bad access_token=EAAB123 here"}})
    assert e.definite and "EAAB123" not in str(e) and "access_token=***" in str(e)


def test_pagination_follows_cursors_not_next_urls():
    first = Resp(200, {"data": [{"id": "1_1"}], "paging": {
        "cursors": {"after": "CUR"}, "next": "https://graph.facebook.com/x?access_token=LEAK"}})
    second = Resp(200, {"data": [{"id": "1_2"}], "paging": {"cursors": {"after": "Z"}}})
    prov, http, _ = _meta(routes={("GET", "/111/posts"): [first, second]})
    posts = prov.list_posts("111", 10)
    assert [p.id for p in posts] == ["1_1", "1_2"]
    assert http.calls[1]["params"]["after"] == "CUR"
    assert all("LEAK" not in c["url"] for c in http.calls)


# ------------------------------------------------------------------ tokens / provider
def test_permission_checked_locally_before_any_network_call():
    prov, http, _ = _meta(granted=("pages_show_list", "pages_read_engagement"))
    with pytest.raises(meta.PermissionMissing):
        prov.publish("111", "hi")
    with pytest.raises(meta.PermissionMissing):
        prov.insights("111", ["page_media_view"])
    assert http.calls == []


def test_expired_user_token_is_refused_locally():
    prov, http, _ = _meta(expires=time.time() - 10)
    with pytest.raises(meta.TokenInvalid):
        prov.list_posts("111")
    assert http.calls == []


def test_publish_requires_create_content_task():
    prov, http, _ = _meta(tasks=("ANALYZE",))
    with pytest.raises(meta.PermissionMissing):
        prov.publish("111", "hi")
    assert http.calls == []


def test_publish_posts_message_to_feed_and_returns_id():
    prov, http, _ = _meta(routes={("POST", "/111/feed"): Resp(200, {"id": "111_9"})})
    assert prov.publish("111", "hello", "https://example.com") == "111_9"
    assert http.calls[-1]["data"] == {"message": "hello", "link": "https://example.com"}


def test_refresh_pages_stores_tokens_in_keychain_only():
    rows = {"data": [{"id": "222", "name": "New", "category": "C", "tasks": ["CREATE_CONTENT"],
                      "access_token": "page2-SECRET"}]}
    prov, http, kc = _meta(routes={("GET", "/me/accounts"): Resp(200, rows)})
    pages = prov.refresh_pages()
    assert [p.id for p in pages] == ["222"]
    assert "page2-SECRET" in kc.items[meta.PAGES_KEY]
    assert "SECRET" not in repr(pages)


def test_no_keychain_means_session_only_never_plaintext():
    kc = FakeKeychain(available=False)
    tok = meta.MetaTokens(keychain=kc)
    assert tok.save_user("tok", time.time() + 99, ["pages_show_list"]) == "session"
    assert kc.items == {} and tok.connected()


def test_revoke_forgets_locally_even_when_meta_unreachable():
    prov, http, kc = _meta(routes={("DELETE", "/me/permissions"): TimeoutError()})
    assert prov.revoke() is False
    assert meta.USER_KEY not in kc.items and meta.PAGES_KEY not in kc.items
    assert not prov.tokens.connected()


def test_status_never_contains_tokens():
    prov, _, _ = _meta()
    s = json.dumps(prov.status())
    assert "SECRET" not in s and '"validated": false' in s


def test_webhook_signature():
    import hashlib
    import hmac
    body = b'{"object":"page"}'
    sig = "sha256=" + hmac.new(b"sec", body, hashlib.sha256).hexdigest()
    assert meta.verify_webhook_signature("sec", body, sig)
    assert not meta.verify_webhook_signature("sec", body + b" ", sig)
    assert not meta.verify_webhook_signature("", body, sig)
    assert not meta.verify_webhook_signature("sec", body, "sha1=abc")


# ------------------------------------------------------------------ store
def test_claim_is_single_use_even_under_concurrency(tmp_path):
    st = fbstore.FacebookStore(tmp_path / "s.sqlite")
    d = st.create("1", "hello")
    wins = []
    ts = [threading.Thread(target=lambda: wins.append(st.claim(d["id"], d["fingerprint"])[0]))
          for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert wins.count(True) == 1


def test_claim_refuses_changed_content(tmp_path):
    st = fbstore.FacebookStore(tmp_path / "s.sqlite")
    d = st.create("1", "hello")
    st.edit(d["id"], "hello!!")
    ok, why = st.claim(d["id"], d["fingerprint"])
    assert ok is False and "changed" in why


def test_interrupted_publish_is_parked_as_unknown(tmp_path):
    st = fbstore.FacebookStore(tmp_path / "s.sqlite")
    d = st.create("1", "hello")
    assert st.claim(d["id"], d["fingerprint"])[0]
    st2 = fbstore.FacebookStore(tmp_path / "s.sqlite")       # "restart"
    assert st2.recover_interrupted() == 0                    # fresh claim: maybe still live
    assert st2.recover_interrupted(older_than_s=-1) == 1
    assert st2.get(d["id"])["status"] == "unknown"
    assert st2.claim(d["id"], d["fingerprint"])[0] is False
    # the parked attempt still counts against duplicates and the hourly cap
    assert st2.published_recently("1", "hello") and st2.count_last_hour("1") == 1


def test_store_validates_text(tmp_path):
    st = fbstore.FacebookStore(tmp_path / "s.sqlite")
    with pytest.raises(ValueError):
        st.create("1", "   ")
    with pytest.raises(ValueError):
        st.create("1", "x" * 5001)


# ------------------------------------------------------------------ tool + approval
def test_classification_and_central_policy():
    assert approval.classify("facebook", {"action": "posts"}).level == 1
    assert approval.classify("facebook", {"action": "draft"}).level == 2
    assert approval.classify("facebook", {"action": "publish"}).level == 3
    assert approval.classify("facebook", {"action": "resolve"}).level == 3
    assert approval.classify("facebook", {"action": "delete_post"}).level == 3   # unknown -> 3
    d = policy.evaluate("facebook", {"action": "publish", "draft_id": 1},
                        kind=policy.ACTION, attended=True)
    assert d.action == policy.DELEGATE
    assert policy._standing_scope("facebook", "facebook.publish",
                                  {"action": "publish"}) is None
    assert taint.is_untrusted_source("facebook", {"action": "posts"})
    assert taint.needs_owner_when_tainted("facebook.publish", "facebook")


def test_not_connected_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(connectors, "CONFIG_PATH", tmp_path / "none.json")
    connectors.reset()
    assert "not connected" in _fb(action="status")


def test_draft_publishes_nothing_and_publish_fails_closed_headless(fb):
    out = _fb(action="draft", page_id=SHOP, message="Hello from the shop")
    assert "Draft #1" in out and "Nothing was published" in out
    out = _fb(action="publish", draft_id=1)                 # no HUD bound
    assert "not done" in out.lower() or "cannot confirm" in out.lower()
    assert _fb(action="posts", page_id=SHOP) == "No posts."
    assert fb.get(1)["status"] == "draft"


def test_publish_after_hud_approval_is_verified_and_single_use(fb, hud):
    shown, logs = hud
    _fb(action="draft", page_id=SHOP, message="Eid sale: 20% off")
    _fb(action="publish", draft_id=1)
    assert shown and "[SANDBOX] Demo Shop" in shown[-1][1] and "Eid sale" in shown[-1][1]
    _approve()
    assert _wait(lambda: fb.get(1)["status"] == "published")
    d = fb.get(1)
    assert d["verified"] == 1 and d["post_id"].startswith(SHOP + "_sandbox")
    assert "Eid sale" in _fb(action="posts", page_id=SHOP)
    assert "already published" in _fb(action="publish", draft_id=1)


def test_identical_text_is_not_posted_twice_in_24h(fb, hud):
    for _ in range(2):
        _fb(action="draft", page_id=SHOP, message="Same text")
    _fb(action="publish", draft_id=1)
    _approve()
    assert _wait(lambda: fb.get(1)["status"] == "published")
    _fb(action="publish", draft_id=2)
    _approve()
    assert _wait(lambda: any("identical text" in str(l) for l in hud[1]))
    assert fb.get(2)["status"] == "draft"


def test_draft_changed_after_approval_shown_is_not_published(fb, hud):
    _fb(action="draft", page_id=SHOP, message="Original")
    _fb(action="publish", draft_id=1)
    fb.edit(1, "Swapped text the owner never saw")
    _approve()
    assert _wait(lambda: any("changed after it was shown" in str(l) for l in hud[1]))
    assert _fb(action="posts", page_id=SHOP) == "No posts."


def test_emergency_stop_cancels_a_pending_publish_approval(fb, hud):
    _fb(action="draft", page_id=SHOP, message="Stop me")
    _fb(action="publish", draft_id=1)
    assert confirm.pending_token()
    killswitch.trigger("test")
    try:
        assert confirm.pending_token() == ""
    finally:
        killswitch.reset()
    assert fb.get(1)["status"] == "draft"
    assert _fb(action="posts", page_id=SHOP) == "No posts."


def test_publish_rechecks_emergency_stop_at_run_time(fb, hud, monkeypatch):
    _fb(action="draft", page_id=SHOP, message="Stop me late")
    _fb(action="publish", draft_id=1)
    monkeypatch.setattr(killswitch, "is_active", lambda: True)
    confirm.resolve(True, token=confirm.pending_token())   # confirm and _do both refuse
    time.sleep(0.3)
    assert fb.get(1)["status"] == "draft"
    assert _fb(action="posts", page_id=SHOP) == "No posts."


def test_unknown_outcome_locks_draft_until_owner_resolves(fb, hud):
    _fb(action="draft", page_id=SHOP, message="Maybe posted")
    connectors.facebook().fail_next = "unknown"
    _fb(action="publish", draft_id=1)
    _approve()
    assert _wait(lambda: fb.get(1)["status"] == "unknown")
    assert "UNKNOWN" in _fb(action="publish", draft_id=1)
    _fb(action="resolve", draft_id=1, posted=False)
    _approve()
    assert _wait(lambda: fb.get(1)["status"] == "draft")


def test_definite_api_failure_returns_draft_to_editable(fb, hud):
    _fb(action="draft", page_id=SHOP, message="Rejected")
    connectors.facebook().fail_next = "definite"
    _fb(action="publish", draft_id=1)
    _approve()
    assert _wait(lambda: any("Not published" in str(l) for l in hud[1]))
    assert fb.get(1)["status"] == "draft"


def test_read_only_role_cannot_publish(fb, hud):
    _fb(action="draft", page_id=READONLY, message="x")
    assert "cannot create content" in _fb(action="publish", draft_id=1)
    assert hud[0] == []


def test_hourly_cap(fb, hud):
    connectors.save_facebook(facebook_max_posts_per_hour=1)
    _fb(action="draft", page_id=SHOP, message="one")
    _fb(action="draft", page_id=SHOP, message="two")
    _fb(action="publish", draft_id=1)
    _approve()
    assert _wait(lambda: fb.get(1)["status"] == "published")
    _fb(action="publish", draft_id=2)
    _approve()
    assert _wait(lambda: any("limit of 1 posts per hour" in str(l) for l in hud[1]))


def test_unknown_page_is_refused(fb):
    out = _fb(action="draft", page_id="999", message="x")
    assert is_failure(out) and "not among the connected Pages" in out


def test_select_page_and_default(fb):
    assert "Default Page" in _fb(action="select_page", page_id=SHOP)
    assert "Draft #1" in _fb(action="draft", message="uses default page")
    assert fb.get(1)["page_id"] == SHOP


def test_meta_provider_dry_run_is_default_and_sends_nothing(tmp_path, monkeypatch, hud):
    monkeypatch.setattr(connectors, "CONFIG_PATH", tmp_path / "connectors.json")
    connectors.save_facebook(facebook="meta")
    assert connectors.facebook_config()["facebook_dry_run"] is True
    prov, http, _ = _meta(routes={("POST", "/111/feed"): Resp(200, {"id": "111_1"})})
    monkeypatch.setattr(connectors, "facebook", lambda: prov)
    st = fbstore.FacebookStore(tmp_path / "fb.sqlite")
    fbstore.use(st)
    try:
        _fb(action="draft", page_id="111", message="dry")
        _fb(action="publish", draft_id=1)
        assert "DRY RUN" in hud[0][-1][1]
        _approve()
        assert _wait(lambda: any("DRY RUN" in str(l) for l in hud[1]))
        assert [c for c in http.calls if c["method"] == "POST"] == []
        assert st.get(1)["status"] == "draft"
    finally:
        fbstore.use(None)
        connectors.reset()


def test_meta_publish_live_path_with_dry_run_off(tmp_path, monkeypatch, hud):
    monkeypatch.setattr(connectors, "CONFIG_PATH", tmp_path / "connectors.json")
    connectors.save_facebook(facebook="meta", facebook_dry_run=False)
    prov, http, _ = _meta(routes={
        ("POST", "/111/feed"): Resp(200, {"id": "111_7"}),
        ("GET", "/111_7"): Resp(200, {"id": "111_7", "message": "live text"})})
    monkeypatch.setattr(connectors, "facebook", lambda: prov)
    st = fbstore.FacebookStore(tmp_path / "fb.sqlite")
    fbstore.use(st)
    try:
        _fb(action="draft", page_id="111", message="live text")
        _fb(action="publish", draft_id=1)
        _approve()
        assert _wait(lambda: st.get(1)["status"] == "published")
        assert st.get(1)["post_id"] == "111_7" and st.get(1)["verified"] == 1
        assert len([c for c in http.calls if c["method"] == "POST"]) == 1
    finally:
        fbstore.use(None)
        connectors.reset()


# ------------------------------------------------------------------ config
def test_dry_run_only_disabled_by_explicit_false(tmp_path):
    p = tmp_path / "c.json"
    for v in (None, 0, "false", "no"):
        p.write_text(json.dumps({"facebook": "meta", "facebook_dry_run": v}))
        assert connectors.facebook_config(p)["facebook_dry_run"] is True, v
    p.write_text(json.dumps({"facebook": "meta", "facebook_dry_run": False}))
    assert connectors.facebook_config(p)["facebook_dry_run"] is False


def test_save_config_keeps_facebook_settings(tmp_path):
    p = tmp_path / "c.json"
    connectors.save_facebook(p, facebook="sandbox", facebook_page="1")
    connectors.save_config("none", "none", p)
    assert connectors.facebook_config(p)["facebook"] == "sandbox"
    with pytest.raises(ValueError):
        connectors.save_facebook(p, facebook_token="x")
    connectors.reset()


# ------------------------------------------------------------------ standing approvals
def test_owner_can_exclude_sites_from_remembered_browser_approvals(monkeypatch):
    monkeypatch.setattr(policy, "_active_browser_host", lambda: "www.facebook.com")
    scope = policy._standing_scope("browser_control", "browser_control.click",
                                   {"action": "click"})
    assert scope == "browser_control.interact@www.facebook.com"     # default unchanged
    monkeypatch.setattr(policy, "_owner_policy",
                        lambda: {"standing_excluded_hosts": ["facebook.com"]})
    assert policy._standing_scope("browser_control", "browser_control.click",
                                  {"action": "click"}) is None
    monkeypatch.setattr(policy, "_active_browser_host", lambda: "notfacebook.com")
    assert policy._standing_scope("browser_control", "browser_control.click",
                                  {"action": "click"}) is not None


# ------------------------------------------------------------------ OAuth helpers
def test_auth_url_has_state_and_minimal_scope_and_no_secret():
    url = meta.build_auth_url("123456", "http://127.0.0.1:8765/", "ST", ["pages_show_list"])
    assert url.startswith("https://www.facebook.com/v26.0/dialog/oauth?")
    assert "state=ST" in url and "scope=pages_show_list" in url and "secret" not in url


def test_code_exchange_long_lived_and_granted_permissions():
    http = FakeHttp({
        ("GET", "/oauth/access_token"): [Resp(200, {"access_token": "short"}),
                                         Resp(200, {"access_token": "long", "expires_in": 100})],
        ("GET", "/me/permissions"): Resp(200, {"data": [
            {"permission": "pages_show_list", "status": "granted"},
            {"permission": "pages_manage_posts", "status": "declined"}]}),
    })
    c = meta.GraphClient(http=http, sleep=lambda s: None, app_secret="app-SECRET")
    assert meta.exchange_code(c, "1", "sec", "CODE", "http://127.0.0.1:1/") == "short"
    assert "Authorization" not in http.calls[0]["headers"]
    assert "appsecret_proof" not in http.calls[0]["params"]
    tok, exp = meta.long_lived(c, "1", "sec", "short")
    assert tok == "long" and exp > time.time()
    assert meta.granted_permissions(c, "long") == ["pages_show_list"]


def test_app_id_must_be_numeric():
    with pytest.raises(ValueError):
        meta.MetaTokens(keychain=FakeKeychain()).save_app("abc", "s")


def test_loopback_catcher_fixed_port():
    import socket
    import urllib.request
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()

    def browser(redirect):
        assert redirect == f"http://127.0.0.1:{port}/"
        threading.Thread(target=lambda: urllib.request.urlopen(
            redirect + "?state=S1&code=C1", timeout=5).read(), daemon=True).start()
    from core.connectors import oauth
    res = oauth.catch_redirect("S1", timeout_s=5, on_ready=browser, port=port)
    assert res["code"] == "C1"


# ------------------------------------------------------------------ review regressions
def test_late_finish_cannot_reopen_published_or_unknown(tmp_path):
    st = fbstore.FacebookStore(tmp_path / "s.sqlite")
    d = st.create("1", "hello")
    assert st.claim(d["id"], d["fingerprint"])[0]
    assert st.finish(d["id"], "published", provider="x", post_id="1_2")
    assert st.finish(d["id"], "failed", provider="x") is False
    assert st.get(d["id"])["status"] == "published" and st.get(d["id"])["post_id"] == "1_2"


def test_concurrent_claims_of_identical_text_post_once(tmp_path):
    st = fbstore.FacebookStore(tmp_path / "s.sqlite")
    ds = [st.create("1", "same words") for _ in range(6)]
    wins = []
    ts = [threading.Thread(target=lambda d=d: wins.append(st.claim(d["id"], d["fingerprint"])[0]))
          for d in ds]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert wins.count(True) == 1


def test_concurrent_claims_respect_hourly_cap(tmp_path):
    st = fbstore.FacebookStore(tmp_path / "s.sqlite")
    ds = [st.create("1", f"text {i}") for i in range(6)]
    wins = []
    ts = [threading.Thread(target=lambda d=d: wins.append(
        st.claim(d["id"], d["fingerprint"], max_per_hour=2)[0])) for d in ds]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert wins.count(True) == 2


def test_resolve_posted_true_keeps_it_counted(tmp_path):
    st = fbstore.FacebookStore(tmp_path / "s.sqlite")
    d = st.create("1", "hello")
    st.claim(d["id"], d["fingerprint"])
    st.finish(d["id"], "unknown", provider="x")
    r = st.resolve_unknown(d["id"], True, "1_5")
    assert r["status"] == "published" and r["post_id"] == "1_5"
    assert st.published_recently("1", "hello")
    with pytest.raises(ValueError):
        st.resolve_unknown(d["id"], False)


def test_publish_reports_success_when_follow_up_read_crashes(fb, hud, monkeypatch):
    _fb(action="draft", page_id=SHOP, message="Real post")
    prov = connectors.facebook()

    def boom(*a, **k):
        raise ValueError("invalid post id")
    monkeypatch.setattr(prov, "get_post", boom)
    _fb(action="publish", draft_id=1)
    _approve()
    assert _wait(lambda: fb.get(1)["status"] == "published")
    assert _wait(lambda: any("Published draft #1" in str(l) and "NOT verified" in str(l)
                             for l in hud[1]))
    assert fb.get(1)["verified"] == 0


def test_dry_run_switched_while_pending_refuses(tmp_path, monkeypatch, hud):
    monkeypatch.setattr(connectors, "CONFIG_PATH", tmp_path / "connectors.json")
    connectors.save_facebook(facebook="meta", facebook_dry_run=False)
    prov, http, _ = _meta(routes={("POST", "/111/feed"): Resp(200, {"id": "111_1"})})
    monkeypatch.setattr(connectors, "facebook", lambda: prov)
    st = fbstore.FacebookStore(tmp_path / "fb.sqlite")
    fbstore.use(st)
    try:
        _fb(action="draft", page_id="111", message="x")
        _fb(action="publish", draft_id=1)              # shown as LIVE
        connectors.save_facebook(facebook_dry_run=True)
        monkeypatch.setattr(connectors, "facebook", lambda: prov)
        _approve()
        assert _wait(lambda: any("dry-run setting changed" in str(l) for l in hud[1]))
        assert [c for c in http.calls if c["method"] == "POST"] == []
    finally:
        fbstore.use(None)
        connectors.reset()


def test_resolve_shows_and_binds_post_id(fb, hud):
    _fb(action="draft", page_id=SHOP, message="m")
    connectors.facebook().fail_next = "unknown"
    _fb(action="publish", draft_id=1)
    _approve()
    assert _wait(lambda: fb.get(1)["status"] == "unknown")
    _fb(action="resolve", draft_id=1, posted=True, post_id="123_9")
    assert "Post id: 123_9" in hud[0][-1][1]
    _approve()
    assert _wait(lambda: fb.get(1)["status"] == "published")
    assert fb.get(1)["post_id"] == "123_9"


def test_all_facebook_reads_of_outside_text_are_untrusted():
    for a in ("posts", "page_info", "pages", "refresh_pages", "insights"):
        assert taint.is_untrusted_source("facebook", {"action": a}), a


def test_app_secret_is_read_at_call_time():
    kc = FakeKeychain()
    tok = meta.MetaTokens(keychain=kc)
    tok.save_app("123456789", "old")
    tok.save_user("u", time.time() + 99, list(meta.permissions_for(["pages.read"])))
    tok.save_pages({"111": {"name": "S", "tasks": [], "token": "pt"}})
    prov = meta.MetaPages(tok)
    http = FakeHttp({("GET", "/111"): Resp(200, {"id": "111"})})
    prov.client._http = http
    tok.save_app("123456789", "new")
    prov.page_info("111")
    assert http.calls[-1]["params"]["appsecret_proof"] == meta.appsecret_proof("pt", "new")


def test_forget_can_include_app():
    kc = FakeKeychain()
    tok = meta.MetaTokens(keychain=kc)
    tok.save_app("123456789", "s")
    tok.save_user("u", 0, [])
    tok.forget(include_app=True)
    assert kc.items == {}


def test_connect_script_refuses_without_keychain(monkeypatch, tmp_path):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "connect_meta", Path(__file__).resolve().parents[2] / "scripts" / "connect_meta.py")
    cm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cm)
    monkeypatch.setattr(connectors, "CONFIG_PATH", tmp_path / "c.json")
    kc = FakeKeychain()
    tok = meta.MetaTokens(keychain=kc)
    monkeypatch.setattr(connectors, "meta_tokens", lambda: tok)
    monkeypatch.setattr(cm.getpass, "getpass", lambda *_: "sec")
    monkeypatch.setattr(cm.oauth, "catch_redirect",
                        lambda *a, **k: {"code": "C", "redirect_uri": "http://127.0.0.1:1/"})
    monkeypatch.setattr(cm.meta, "exchange_code", lambda *a: "short")
    monkeypatch.setattr(cm.meta, "long_lived", lambda *a: ("long", time.time() + 99))
    monkeypatch.setattr(cm.meta, "granted_permissions", lambda *a: ["pages_show_list"])
    orig = kc.store_secret
    kc.store_secret = lambda n, v: "file" if n == meta.USER_KEY else orig(n, v)
    assert cm.main(["--app-id", "123456789", "--read"]) == 1
    assert connectors.facebook_config()["facebook"] == "none"
    assert not tok.connected()
    connectors.reset()


# ------------------------------------------------------------------ security audit regressions
@pytest.mark.parametrize("bad", ["http://example.com", "javascript:alert(1)", "https://a.com/\nProvider: sandbox",
                                 "https://a.com/x y", "https://a\u202e.com", "https://" + "a" * 2050])
def test_link_must_be_one_clean_https_url(tmp_path, bad):
    st = fbstore.FacebookStore(tmp_path / "s.sqlite")
    with pytest.raises(ValueError):
        st.create("1", "hi", bad)


def test_hud_shows_invisible_and_bidi_characters_and_size(fb, hud):
    msg = "Safe text" + "\n" * 40 + "hidden\u202epayload\u200b"
    _fb(action="draft", page_id=SHOP, message=msg, link="https://example.com/p")
    _fb(action="publish", draft_id=1)
    detail = hud[0][-1][1]
    assert "<U+202E>" in detail and "<ZWSP>" in detail and "\u202e" not in detail
    assert "blank lines collapsed" in detail and f"[{len(msg)} characters" in detail
    assert "LINK TO SITE: example.com" in detail


def test_duplicate_guard_ignores_case_whitespace_and_invisible_chars(tmp_path):
    st = fbstore.FacebookStore(tmp_path / "s.sqlite")
    a = st.create("1", "Big Sale today")
    b = st.create("1", "big  sale\u200b TODAY ")
    assert st.claim(a["id"], a["fingerprint"])[0]
    st.finish(a["id"], "published", provider="x", post_id="1_1")
    ok, why = st.claim(b["id"], b["fingerprint"])
    assert not ok and "identical text" in why


def test_resolve_rejects_malformed_post_id(fb, hud):
    _fb(action="draft", page_id=SHOP, message="m")
    connectors.facebook().fail_next = "unknown"
    _fb(action="publish", draft_id=1)
    _approve()
    assert _wait(lambda: fb.get(1)["status"] == "unknown")
    assert "Not done" in _fb(action="resolve", draft_id=1, posted=True, post_id="../evil")


def test_webhook_signature_non_ascii_header_is_false_not_crash():
    assert meta.verify_webhook_signature("sec", b"x", "sha256=\u00e9\u00e9") is False


def test_redaction_covers_bearer_and_exchange_tokens():
    out = meta._redact("Bearer EAABsecretTOKEN123 fb_exchange_token=abc code=xyz")
    assert "secretTOKEN" not in out and "abc" not in out and "xyz" not in out


def test_api_version_rejects_trailing_newline(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"facebook_api_version": "v26.0\n"}))
    assert connectors.facebook_config(p)["facebook_api_version"] == meta.DEFAULT_VERSION
    with pytest.raises(ValueError):
        meta.GraphClient("v26.0\n")
