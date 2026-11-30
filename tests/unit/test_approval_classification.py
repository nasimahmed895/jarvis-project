"""approval.classify for verb-dispatcher tools, classify_declared, headless."""
from __future__ import annotations

import pytest

from core import approval, confirm


@pytest.mark.parametrize("action", [
    "list_expenses", "monthly_summary", "list_invoices", "list_subscriptions",
    "subscription_cost", "list_budgets", "budget_status", "upcoming_bills"])
def test_finance_reads_are_lvl1(action):
    assert approval.classify("finance", {"action": action}).level == 1


@pytest.mark.parametrize("action", [
    "add_expense", "add_invoice", "invoice_status", "add_subscription",
    "cancel_subscription", "set_budget", "add_bill", "add_receipt",
    "link_receipt"])
def test_finance_mutations_are_lvl2(action):
    assert approval.classify("finance", {"action": action}).level == 2


@pytest.mark.parametrize("action", ["delete_expense", "pay_bill"])
def test_finance_delete_and_pay_are_lvl3(action):
    assert approval.classify("finance", {"action": action}).level == 3


def test_finance_case_and_whitespace_normalised():
    assert approval.classify("finance", {"action": " Pay_Bill "}).level == 3


@pytest.mark.parametrize("args", [None, {}, {"action": ""},
                                  {"action": "wire_money"}, {"action": 5}])
@pytest.mark.parametrize("tool", ["finance", "crm"])
def test_unknown_or_missing_action_never_lvl1(tool, args):
    assert approval.classify(tool, args).level == 2


@pytest.mark.parametrize("action", [
    "list_contacts", "search", "recent", "due_follow_ups",
    "list_follow_ups", "stats"])
def test_crm_reads_are_lvl1(action):
    assert approval.classify("crm", {"action": action}).level == 1


@pytest.mark.parametrize("action", [
    "add_contact", "update_contact", "set_tier", "log", "add_follow_up",
    "resolve"])
def test_crm_mutations_are_lvl2(action):
    assert approval.classify("crm", {"action": action}).level == 2


def test_crm_delete_is_lvl3():
    assert approval.classify("crm", {"action": "delete_contact"}).level == 3


def test_phantom_crm_write_is_not_a_real_action():
    # "crm.write" never matched a real action; it must not be trusted as LVL1.
    assert approval.classify("crm", {"action": "write"}).level == 2


def test_existing_levels_unchanged():
    assert approval.classify("payment", {}).level == 3
    assert approval.classify("shell", {}).level == 3
    assert approval.classify("web_search", {}).level == 1
    assert approval.classify("browser_control", {"action": "go_to"}).level == 1


@pytest.mark.parametrize("cat", [
    "financial_transaction", "legal_commitment", "employee_decision",
    "irreversible_operation", "record_deletion", "threshold_edit"])
def test_declared_always_lvl3(cat):
    assert approval.classify_declared(cat).level == 3
    assert approval.classify_declared(cat, amount=1, threshold=10**9).level == 3


@pytest.mark.parametrize("cat", ["ad_spend", "pricing_change", "payment"])
def test_declared_threshold(cat):
    assert approval.classify_declared(cat, amount=50, threshold=100).level == 2
    assert approval.classify_declared(cat, amount=100, threshold=100).level == 2
    assert approval.classify_declared(cat, amount=101, threshold=100).level == 3
    # cannot prove it is under the limit -> fail closed
    assert approval.classify_declared(cat).level == 3
    assert approval.classify_declared(cat, amount=5).level == 3
    assert approval.classify_declared(cat, amount="n/a", threshold=1).level == 3


def test_declared_unknown_category_is_lvl2():
    assert approval.classify_declared("brainstorm").level == 2


def test_headless_lvl3_fails_closed_with_real_classifier():
    confirm.bind(show=None, hide=None)
    confirm._show_cb = None
    ran = []
    out = approval.gate("finance", {"action": "delete_expense", "id": 1},
                        title="t", detail="d", run=lambda: ran.append(1) or "x")
    assert ran == [] and "not available" in out


def test_headless_lvl2_finance_still_runs_through():
    confirm._show_cb = None
    out = approval.gate("finance", {"action": "add_expense"}, title="t",
                        detail="d", run=lambda: "ok")
    assert out == "ok"


def test_gate_finance_delete_with_hud_prompts_and_records(tmp_path):
    from core.approval_queue import ApprovalQueue
    q = ApprovalQueue(tmp_path / "a.sqlite")
    confirm.use_queue(q)
    confirm.bind(show=lambda *_: None, hide=lambda: None)
    try:
        ran = []
        out = approval.gate("finance", {"action": "delete_expense", "id": 7},
                            title="Delete expense", detail="#7",
                            run=lambda: ran.append(1) or "x")
        assert out.startswith("[CONFIRMATION_PENDING]") and ran == []
        (row,) = q.pending()
        assert row["tool"] == "finance" and row["category"] == "lvl3"
    finally:
        confirm.bind(show=None, hide=None)
        confirm._pending = None
