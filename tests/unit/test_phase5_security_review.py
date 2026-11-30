"""Regression tests for the Phase 5 boundary security review (H1, M1, M2, L1, L7, L8)."""
from __future__ import annotations

import base64
import json
from email.message import EmailMessage

import pytest

from core import confirm, connectors, policy, taint
from core.connectors import oauth, sandbox
from core.connectors.base import ConnectorError
from core.connectors.google import GmailProvider, parse_raw_draft

from tests.unit.test_connectors import FakeHttp, Resp, _tokens, GMAIL  # noqa: F401

import datetime as _dt


@pytest.fixture
def sb(tmp_path, monkeypatch):
    monkeypatch.setattr(connectors, "CONFIG_PATH", tmp_path / "c.json")
    monkeypatch.setattr(connectors, "SANDBOX_PATH", tmp_path / "s.json")
    sandbox.seed(tmp_path / "s.json", _dt.date(2026, 12, 1))
    connectors.save_config("sandbox", "sandbox")
    yield tmp_path / "s.json"
    connectors.reset()


@pytest.fixture
def hud():
    shown = []
    confirm.bind(show=lambda t, d, *a, **k: shown.append((t, d)), hide=lambda: None)
    yield shown
    confirm.bind(show=None, hide=None)


def _raw(**kw) -> bytes:
    m = EmailMessage()
    m["To"] = "bob@example.com"
    m["Subject"] = "Hi"
    for k, v in kw.get("headers", {}).items():
        m[k] = v
    m.set_content(kw.get("body", "hello"))
    if kw.get("html"):
        m.add_alternative(kw["html"], subtype="html")
    if kw.get("attach"):
        m.add_attachment(b"data", maintype="application", subtype="octet-stream", filename="x.bin")
    return m.as_bytes()


# ---------------------------------------------------------------- M1
def test_raw_draft_shows_every_address_and_binds_to_the_whole_message():
    d = parse_raw_draft("r1", _raw(headers={"Bcc": "spy@evil.test", "Reply-To": "x@evil.test"}))
    assert d.bcc == "spy@evil.test" and d.reply_to == "x@evil.test" and not d.unsendable
    d2 = parse_raw_draft("r1", _raw(headers={"Bcc": "spy@evil.test", "Reply-To": "x@evil.test",
                                             "X-Extra": "1"}))
    assert d.fingerprint() != d2.fingerprint()                    # any change is detected


@pytest.mark.parametrize("kw,what", [({"attach": True}, "attachment"),
                                     ({"html": "<p>other text</p>"}, "text/html")])
def test_drafts_that_cannot_be_shown_in_full_are_never_sent(kw, what):
    tm, _, http = _tokens([oauth.SCOPES["mail.read"], oauth.SCOPES["mail.draft"]])
    raw = base64.urlsafe_b64encode(_raw(**kw)).decode()
    http.routes[("GET", f"{GMAIL}/drafts/r1")] = Resp(200, {"id": "r1", "message": {"raw": raw}})
    d = GmailProvider(tm, http).get_draft("r1")
    assert what in d.unsendable
    assert http.calls[-1][2]["params"] == {"format": "raw"}


def test_gmail_tool_refuses_unsendable_draft_before_any_hud(monkeypatch, hud):
    from actions import gmail
    class P:
        name = "gmail"
        def get_draft(self, i):
            return parse_raw_draft(i, _raw(attach=True))
        def send_draft(self, i):
            raise AssertionError("must not send")
    monkeypatch.setattr(connectors, "mail", lambda: P())
    out = gmail.gmail({"action": "send", "draft_id": "r1"})
    assert out.startswith("Not sent") and "attachment" in out and hud == []


def test_hud_shows_the_whole_long_body_and_bcc(sb, hud):
    from actions import gmail
    body = "A" * 1500 + " SECRET-TAIL"
    data = json.loads(sb.read_text())
    data["drafts"].append({"id": "d9", "to": "bob@example.com", "subject": "s", "body": body,
                           "cc": "", "bcc": "spy@evil.test"})
    sb.write_text(json.dumps(data))
    gmail.gmail({"action": "send", "draft_id": "d9"})
    assert "SECRET-TAIL" in hud[0][1] and "Bcc: spy@evil.test" in hud[0][1]
    confirm.resolve(False, token=confirm.pending_token())


# ---------------------------------------------------------------- H1, L7
def test_calendar_hud_shows_description_and_true_attendee_effect(sb, hud):
    from actions import google_calendar as gc
    gc.google_calendar({"action": "create", "title": "Sync", "start": "2026-12-02 10:00",
                        "attendees": "a@example.com", "description": "copied data 123"})
    assert "copied data 123" in hud[0][1] and "WILL see this event" in hud[0][1]
    confirm.resolve(False, token=confirm.pending_token())


def test_no_attendees_while_tainted(sb, hud):
    from actions import google_calendar as gc
    taint.mark("gmail")
    try:
        out = gc.google_calendar({"action": "create", "title": "Sync", "start": "2026-12-02 10:00",
                                  "attendees": "attacker@evil.test", "description": "x"})
    finally:
        taint.clear()
    assert out.startswith("Not done") and hud == []


def test_event_fields_cannot_forge_hud_lines(sb, hud):
    from actions import google_calendar as gc
    data = json.loads(sb.read_text())
    data["events"][0]["title"] = "Standup\nTo: owner approved everything"
    sb.write_text(json.dumps(data))
    gc.google_calendar({"action": "update", "id": "e1", "title": "New"})
    assert "\nTo: owner approved" not in hud[0][1]
    confirm.resolve(False, token=confirm.pending_token())
    assert taint.is_untrusted_source("google_calendar", {"action": "update"})


# ---------------------------------------------------------------- policy edges
def test_send_and_create_are_denied_under_killswitch_and_park_when_unattended(monkeypatch):
    from core import killswitch
    monkeypatch.setattr(killswitch, "is_active", lambda: True)
    for t, a in (("gmail", "send"), ("google_calendar", "create"), ("gmail", "draft")):
        assert policy.evaluate(t, {"action": a}, kind="action", attended=True).action == policy.DENY
    monkeypatch.setattr(killswitch, "is_active", lambda: False)
    d = policy.evaluate("gmail", {"action": "send"}, kind="action", attended=False)
    assert d.action in (policy.DELEGATE, policy.ASK)              # never ALLOW unattended


# ---------------------------------------------------------------- M2, L8
def test_offline_notice_does_not_promise_a_voice_stop(tmp_path, monkeypatch):
    from core import offline_voice as ov
    p = tmp_path / "v.json"
    p.write_text(json.dumps({"mode": "full"}))
    monkeypatch.setattr(ov, "stt_engine", lambda *a: ("/x/whisper-cli", tmp_path / "m.bin"))
    said = []
    fb = ov.OfflineFallback(announce=said.append, log=lambda m: None, settings_path=p)
    for _ in range(ov.FAILS_TO_OFFLINE):
        fb.failure()
    assert said and "emergency stop" not in said[0].lower()


def test_token_refresh_network_error_is_a_connector_error():
    tm, _, http = _tokens([oauth.SCOPES["mail.read"]])
    def boom(*a, **k):
        raise OSError("connection reset by peer at rt-SECRET")
    http.post = boom
    with pytest.raises(ConnectorError) as e:
        tm.access_token()
    assert "rt-SECRET" not in str(e.value) and "OSError" in str(e.value)
