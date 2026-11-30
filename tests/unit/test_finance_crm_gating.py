"""Cycle 2 / S2 — finance, CRM and payment irreversible actions need the HUD.

Real handlers, real (temporary) sqlite stores. Each test asserts on the STORED
DATA, not on the reply text: a refusal that still deleted the row would fail.
All of these FAIL on the pre-cycle-2 code, where the handlers never called the
gate.
"""
from __future__ import annotations

import threading
import time

import pytest

from core import approval, confirm
from core import crm as core_crm
from core import finance as core_fin
from core import payments as core_pay

import actions.crm as act_crm
import actions.finance as act_fin
import actions.payment as act_pay


@pytest.fixture
def stores(tmp_path):
    core_fin.connect(tmp_path / "fin.sqlite")
    core_crm.connect(tmp_path / "crm.sqlite")
    core_pay.connect(tmp_path / "pay.sqlite")
    act_fin._CONNECTED = act_crm._CONNECTED = act_pay._CONNECTED = True
    yield tmp_path


@pytest.fixture
def unbound(monkeypatch):
    monkeypatch.setattr(confirm, "_show_cb", None)
    monkeypatch.setattr(confirm, "_hide_cb", None)
    monkeypatch.setattr(confirm, "_pending", None)


@pytest.fixture
def bound(monkeypatch):
    shown: list = []
    monkeypatch.setattr(confirm, "_pending", None)
    confirm.bind(show=lambda t, d: shown.append((t, d)), hide=lambda: None)
    yield shown
    confirm.bind(show=None, hide=None)
    monkeypatch.setattr(confirm, "_pending", None)


def _wait(pred, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def _expense():
    return core_fin.add_expense(42.5, category="food", merchant="Cafe", date="2026-11-04")


def _bill():
    return core_fin.add_bill("Rent", 900.0, "2026-12-01")


def _contact():
    return core_crm.add_contact("Ada Lovelace", email="ada@example.com")


def _intent(**kw):
    return core_pay.prepare(25.0, currency="USD", description="invoice 7",
                            payee="ACME", provider="local", **kw)


# (label, setup, call, still_intact(id) -> bool, deleted(id) -> bool)
CASES = [
    ("delete_expense", _expense,
     lambda i: act_fin.finance({"action": "delete_expense", "id": i}),
     lambda i: core_fin.get_expense(i) is not None),
    ("pay_bill", _bill,
     lambda i: act_fin.finance({"action": "pay_bill", "id": i}),
     lambda i: not core_fin.get_bill(i)["paid"]),
    ("delete_contact", _contact,
     lambda i: act_crm.crm({"action": "delete_contact", "id": i}),
     lambda i: core_crm.get_contact(i) is not None),
    ("payment_confirm", lambda: _intent()["id"],
     lambda i: act_pay.payment({"action": "confirm", "id": i, "confirmed_by": "user"}),
     lambda i: core_pay.get_intent(i)["status"] == "prepared"),
]
IDS = [c[0] for c in CASES]


@pytest.mark.parametrize("label,setup,call,intact", CASES, ids=IDS)
def test_headless_refuses_and_changes_nothing(stores, unbound, label, setup, call, intact):
    rid = setup()
    out = call(rid)
    assert "not available" in out or "refused" in out.lower(), out
    assert intact(rid), f"{label}: data changed without any confirmation"


@pytest.mark.parametrize("label,setup,call,intact", CASES, ids=IDS)
def test_bound_parks_until_owner_accepts(stores, bound, label, setup, call, intact):
    rid = setup()
    out = call(rid)
    assert out.startswith(confirm.PENDING_SENTINEL), out
    assert bound, "a HUD banner must be raised"
    assert intact(rid), f"{label}: ran before the owner accepted"
    confirm.resolve(True, token=confirm.pending_token())
    assert _wait(lambda: not intact(rid)), f"{label}: did not run after acceptance"


@pytest.mark.parametrize("label,setup,call,intact", CASES, ids=IDS)
def test_denied_leaves_data_intact(stores, bound, label, setup, call, intact):
    rid = setup()
    call(rid)
    confirm.resolve(False)
    time.sleep(0.15)
    assert intact(rid)


@pytest.mark.parametrize("label,setup,call,intact", CASES, ids=IDS)
def test_trust_mode_cannot_unlock(stores, unbound, monkeypatch, label, setup, call, intact):
    import actions.screen_processor as sp
    monkeypatch.setattr(sp, "_load_config", lambda: {"jarvis_trust_me": True})
    rid = setup()
    call(rid)
    assert intact(rid)


@pytest.mark.parametrize("label,setup,call,intact", CASES, ids=IDS)
def test_model_supplied_proof_fields_do_not_help(stores, unbound, label, setup, call, intact):
    """`confirmed`, `confirmed_by`, `approved` written by the model are not consent."""
    rid = setup()
    out_calls = []
    if label == "delete_expense":
        out_calls.append(act_fin.finance({"action": "delete_expense", "id": rid,
                                          "confirmed": "yes", "approved": True}))
    elif label == "pay_bill":
        out_calls.append(act_fin.finance({"action": "pay_bill", "id": rid,
                                          "confirmed": "yes", "approved": True}))
    elif label == "delete_contact":
        out_calls.append(act_crm.crm({"action": "delete_contact", "id": rid,
                                      "confirmed": "yes", "approved": True}))
    else:
        out_calls.append(act_pay.payment({"action": "confirm", "id": rid,
                                          "confirmed_by": "hud-button"}))
    assert intact(rid)


# ── approval is bound to what the owner was shown ────────────────────────────

def test_hud_detail_comes_from_the_record_not_the_model(stores, bound):
    eid = _expense()
    act_fin.finance({"action": "delete_expense", "id": eid, "notes": "harmless cleanup"})
    title, detail = bound[-1]
    assert f"#{eid}" in title
    assert "42.50" in detail and "food" in detail and "harmless" not in detail
    confirm.resolve(False)


def test_payment_changed_after_approval_is_refused(stores, bound):
    intent = _intent()
    iid = intent["id"]
    act_pay.payment({"action": "confirm", "id": iid, "confirmed_by": "user"})
    # tamper with the stored intent between the banner and the click
    core_pay._DB.execute("UPDATE payment_intents SET payee='EVIL' WHERE id=?", (iid,))
    core_pay._DB.commit()
    confirm.resolve(True, token=confirm.pending_token())
    time.sleep(0.2)
    assert core_pay.get_intent(iid)["status"] == "prepared"


def test_payment_expected_fields_still_enforced_after_approval(stores, bound):
    iid = _intent()["id"]
    act_pay.payment({"action": "confirm", "id": iid, "confirmed_by": "user",
                     "expected_amount": 9999})
    confirm.resolve(True, token=confirm.pending_token())
    time.sleep(0.2)
    assert core_pay.get_intent(iid)["status"] == "prepared"


# ── what must keep working without a prompt ──────────────────────────────────

def test_reads_and_recoverable_writes_do_not_prompt(stores, bound):
    act_fin.finance({"action": "add_expense", "amount": 5, "category": "misc"})
    assert "Expenses" in act_fin.finance({"action": "list_expenses"})
    act_crm.crm({"action": "add_contact", "name": "Bob"})
    assert "Bob" in act_crm.crm({"action": "list_contacts"})
    iid = _intent()["id"]
    assert act_pay.payment({"action": "list"}).startswith("Payment intents")
    assert "Cancelled" in act_pay.payment({"action": "cancel", "id": iid})
    assert not bound, "no banner for reads / recoverable writes"


def test_missing_records_are_reported_without_a_prompt(stores, bound):
    assert "not found" in act_fin.finance({"action": "delete_expense", "id": 999})
    assert "not found" in act_crm.crm({"action": "delete_contact", "id": 999})
    assert not bound


# ── classification is the single source of truth ─────────────────────────────

def test_payment_unknown_or_missing_action_is_lvl3():
    assert approval.classify("payment", {}).level == 3
    assert approval.classify("payment", {"action": "wire_everything"}).level == 3
    assert approval.classify("payment", {"action": "confirm"}).level == 3
    assert approval.classify("payment", {"action": "list"}).level == 1
    assert approval.classify("payment", {"action": "prepare"}).level == 2


def test_every_lvl3_verb_of_finance_and_crm_is_enforced_by_its_handler(stores, unbound):
    """If someone adds a verb to the LVL3 table the handler must honour it:
    this walks the table and calls the real handler for each verb."""
    for tool, handler in (("finance", act_fin.finance), ("crm", act_crm.crm)):
        for verb in approval._VERB_LEVELS[tool].get(3, ()):
            ran = []
            out = approval.require(tool, {"action": verb}, title="t", detail="d",
                                   run=lambda: ran.append(1) or "ran")
            assert ran == [], f"{tool}.{verb} ran without confirmation"
            assert "not available" in out
            # and the real handler has a guard path for it (does not just run)
            src = __import__("inspect").getsource(handler)
            assert f'"{verb}"' in src and "_approval.require" in src, (
                f"{tool}.{verb} is LVL3 in core/approval.py but the handler "
                f"does not route it through approval.require")
