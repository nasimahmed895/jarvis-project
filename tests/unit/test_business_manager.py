"""Phase 4 / P4-04, P4-06 - Business Manager: reports only from stored data,
every fact sourced, unknowns listed as missing, no invented metrics."""
from __future__ import annotations

import datetime as dt

import pytest

from core import business as biz

pytestmark = pytest.mark.unit
TODAY = "2026-11-30"


@pytest.fixture
def mem(tmp_path):
    biz.connect(tmp_path / "business.sqlite")
    return tmp_path


def _seed(mem):
    from core import commitments, crm, finance, projects
    finance.connect(mem / "finance.sqlite")
    finance.add_expense(12.5, category="software", date="2026-11-03")
    finance.add_expense(7.5, category="software", date="2026-11-20")
    inv = finance.add_invoice("Acme", 300.0, due_date="2026-11-10")
    projects.connect(mem / "projects.sqlite")
    pid = projects.add_project("Website", status="active")
    projects.add_milestone(pid, "Launch", target_date="2026-11-01")
    commitments.connect(mem / "commitments.sqlite")
    commitments.add_commitment("send the deck", due_ts=dt.datetime(2026, 11, 2).timestamp())
    crm.connect(mem / "crm.sqlite")
    return inv


def test_report_with_no_data_lists_everything_as_missing(mem):
    md = biz.report_markdown(biz.collect(TODAY, mem), today=TODAY)
    assert "no business objectives recorded" in md and "JARVIS does not assume any" in md
    assert "no finance records" in md and "no projects recorded" in md
    assert "## Estimates\n- none" in md


def test_report_facts_come_from_stored_records_with_sources(mem):
    inv = _seed(mem)
    oid = biz.add_objective("Grow newsletter", metric="subscribers", target=500, unit="subs",
                            due="2026-12-31")
    biz.record_progress(oid, 120, "owner count")
    md = biz.report_markdown(biz.collect(TODAY, mem), today=TODAY)
    assert "Expenses this month (2026-11, USD): **20.0**" in md and "finance.expenses ids" in md
    assert "Overdue invoices (count): **1**" in md and f"finance.invoices ids {inv}" in md
    assert "Overdue milestones: **1**" in md
    assert "120.0 subs (owner-reported" in md and "business.objectives#" in md
    assert "total revenue is UNKNOWN (not zero)" in md                   # never invented
    assert "profit/margin, cash flow, CAC" in md


def test_unified_overdue_view(mem):
    _seed(mem)
    kinds = sorted(i["kind"] for i in biz.overdue(TODAY, mem))
    assert kinds == ["commitment", "invoice", "milestone"]
    assert all("#" in i["source"] for i in biz.overdue(TODAY, mem))


def test_deadline_monitor_sends_one_capped_digest_per_day(mem):
    _seed(mem)
    got = []
    assert biz.deadline_monitor(got.append, TODAY, mem) == 1
    assert biz.deadline_monitor(got.append, TODAY, mem) == 0              # once a day
    assert len(got) == 1 and got[0].startswith("SYS: Overdue today:")
    assert "1 commitment" in got[0] and "1 invoice" in got[0] and "1 milestone" in got[0]
    assert biz.deadline_monitor(got.append, "2026-12-01", mem) == 1      # next day again


def test_unreadable_store_is_missing_not_zero(mem):
    (mem / "projects.sqlite").write_text("not a database")
    md = biz.report_markdown(biz.collect(TODAY, mem), today=TODAY)
    assert "Active projects: **0**" not in md and "unreadable" in md


def test_progress_source_names_an_agent_inside_a_task(mem, monkeypatch):
    from actions import business as tool
    from core import taint
    oid = biz.add_objective("x")
    monkeypatch.setattr(taint, "current_task_id", lambda: 42)
    tool.business({"action": "record_progress", "id": oid, "value": 3})
    last = biz.list_objectives()[0]["last_update"]
    assert last["source"].startswith("agent:") and "42" in last["source"]


def test_objective_validation(mem):
    with pytest.raises(ValueError):
        biz.add_objective("")
    with pytest.raises(ValueError):
        biz.add_objective("x", due="31/12/2026")
    with pytest.raises(ValueError):
        biz.record_progress(999, 1)


def test_business_manager_role_can_report_but_not_spend():
    from core import roles
    r = roles.get("business_manager")
    assert r.allows("business", "business.report")
    assert not r.allows("finance", "finance.pay_bill") and not r.allows("team", "team.delegate")
