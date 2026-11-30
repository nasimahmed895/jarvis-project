"""derive_criteria: strict validation, vague rejection, manual_required fallback."""
from __future__ import annotations

import pytest

from core import goals
from core.goals import (
    DETERMINISTIC_KINDS, derive_criteria, manual_spec, sanitize_criteria, vague_reason,
)

pytestmark = pytest.mark.unit

GOOD = [
    {"text": "The file /tmp/q3.csv exists and is not empty", "kind": "deterministic",
     "spec": {"kind": "file_exists", "path": "/tmp/q3.csv", "non_empty": True}},
    {"text": "The summary mentions the Friday deadline and Bob", "kind": "judged"},
]


def llm_returning(value):
    calls = []

    def llm(prompt, **kw):
        calls.append((prompt, kw))
        return value
    llm.calls = calls
    return llm


def test_valid_criteria_accepted_and_numbered():
    llm = llm_returning({"criteria": GOOD})
    spec = derive_criteria("save q3 numbers", llm=llm)
    assert spec.criteria_source == "model" and [c.id for c in spec.criteria] == ["c1", "c2"]
    assert spec.criteria[0].kind == "deterministic" and spec.criteria[0].spec["kind"] == "file_exists"
    assert spec.criteria[1].kind == "judged" and spec.criteria[1].spec == {}
    assert "save q3 numbers" in llm.calls[0][0] and llm.calls[0][1]["tier"] == "smart"


@pytest.mark.parametrize("text", ["it works", "Task is done properly", "Everything looks good",
                                  "The job completed successfully", "ok", ""])
def test_vague_criteria_rejected(text):
    assert vague_reason(text) is not None
    crit, rejected, _ = sanitize_criteria([{"text": text, "kind": "judged"}])
    assert crit == [] and len(rejected) == 1


def test_concrete_statements_not_flagged_vague():
    for t in ("The email is addressed to bob@example.com", "File ~/Desktop/a.csv exists",
              "Reply quotes the 'refund' policy"):
        assert vague_reason(t) is None, t


def test_all_vague_means_manual_required_not_invented():
    spec = derive_criteria("do it", llm=llm_returning(
        {"criteria": [{"text": "it works", "kind": "judged"}, {"text": "all good", "kind": "judged"}]}))
    assert spec.criteria_source == "manual_required" and spec.criteria == []
    assert len(spec.rejected) == 2 and spec.blockers


@pytest.mark.parametrize("reply", [None, "garbage", {"nope": 1}, {"criteria": "x"}, []])
def test_model_unavailable_or_unusable_is_manual_required(reply):
    spec = derive_criteria("goal", llm=llm_returning(reply))
    assert spec.criteria_source == "manual_required" and spec.criteria == []
    assert spec.blockers and "owner" in spec.blockers[0]


def test_llm_exception_is_manual_required():
    def boom(prompt, **kw):
        raise RuntimeError("network down")
    spec = derive_criteria("goal", llm=boom)
    assert spec.criteria_source == "manual_required" and "RuntimeError" in spec.blockers[0]


def test_empty_goal_manual_required():
    assert derive_criteria("  ", llm=llm_returning(GOOD)).criteria_source == "manual_required"


def test_unknown_kind_downgraded_to_judged():
    crit, _, warns = sanitize_criteria([
        {"text": "The page /pricing shows the new price 49", "kind": "deterministic",
         "spec": {"kind": "magic_check", "text": "x"}},
        {"text": "Header 'Invoice' appears in the output", "kind": "telepathy"}])
    assert [c.kind for c in crit] == ["judged", "judged"] and all(c.spec == {} for c in crit)
    assert len(warns) == 2


def test_deterministic_missing_params_downgraded():
    crit, _, warns = sanitize_criteria([
        {"text": "Output contains the invoice number", "kind": "deterministic",
         "spec": {"kind": "result_contains"}},
        {"text": "File exists at the configured path somewhere", "kind": "deterministic",
         "spec": {"kind": "file_exists"}}])
    assert [c.kind for c in crit] == ["judged", "judged"] and len(warns) == 2


def test_count_capped_and_duplicates_dropped():
    items = [{"text": f"Item number {i} is present in the report", "kind": "judged"} for i in range(10)]
    items.append({"text": "Item number 1 is present in the report", "kind": "judged"})
    crit, _, warns = sanitize_criteria(items)
    assert len(crit) == goals.MAX_CRITERIA and any("dropped" in w for w in warns)
    crit, rej, _ = sanitize_criteria([items[0], items[0]])
    assert len(crit) == 1 and rej[0]["reason"] == "duplicate"


def test_spec_is_cleaned_to_known_keys():
    crit, _, _ = sanitize_criteria([{"text": "File /tmp/a.txt exists on disk", "kind": "deterministic",
                                     "spec": {"kind": "FILE_EXISTS", "path": "/tmp/a.txt",
                                              "evil": "rm -rf /"}}])
    assert crit[0].spec == {"kind": "file_exists", "path": "/tmp/a.txt"}


def test_manual_spec_uses_same_rules():
    assert manual_spec("g", GOOD).criteria_source == "manual"
    assert manual_spec("g", [{"text": "works", "kind": "judged"}]).criteria_source == "manual_required"


def test_known_kinds_match_worker_verify():
    """Guards drift: every kind we advertise is one worker._verify really handles
    (a failing spec returns False), and a made-up kind now FAILS in the worker
    too (Phase 1 / P1.10) - it used to pass silently."""
    from core import worker
    failing = {
        "result_contains": {"text": "zzz"}, "result_not_empty": {}, "exit_zero": {},
        "stdout_contains": {"text": "zzz"}, "file_exists": {"path": "/nonexistent/zzz"},
    }
    for kind, extra in failing.items():
        ok, _ = worker._verify({"kind": kind, **extra}, "", "t", {})
        assert ok is False, kind
    assert set(failing) <= set(DETERMINISTIC_KINDS)
    assert {"url_contains", "url_changed", "page_contains"} <= set(DETERMINISTIC_KINDS)
    # P1.10: the worker no longer passes an unknown kind silently.
    ok, why = worker._verify({"kind": "made_up"}, "", "t", {})
    assert ok is False and "unknown verifier kind" in why
