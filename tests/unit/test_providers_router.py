"""Router behaviour: modes, fallback bounds, breaker, budget, cross-verify."""
from __future__ import annotations

import json

import pytest

from core.providers.config import ProviderConfig
from core.providers.router import ProviderRouter, parse_verdict
from core.providers.types import (
    AuthError, BadRequestError, BudgetExceeded, RateLimitError, UnavailableError,
)
from tests.unit._providers_fakes import (
    AGREE, DISAGREE, FakeAdapter, FakeClock, make_req, make_router,
)

pytestmark = pytest.mark.unit

ORDER = ["a", "b", "c"]


def trio(**scripts):
    return [FakeAdapter(n, scripts.get(n, ("from-" + n,))) for n in ORDER]


# ------------------------------------------------------------------- modes
def test_fallback_uses_first_in_order():
    r, _ = make_router(trio(), order=ORDER)
    resp = r.chat(make_req())
    assert (resp.provider, resp.text, resp.attempts) == ("a", "from-a", 1)


def test_fallback_respects_custom_order():
    r, _ = make_router(trio(), order=["c", "b", "a"])
    assert r.chat(make_req()).provider == "c"


def test_manual_uses_named_provider_and_does_not_fail_over():
    ads = trio(b=(UnavailableError("down"),))
    r, _ = make_router(ads, order=ORDER, mode="manual", manual_provider="b")
    with pytest.raises(UnavailableError):
        r.chat(make_req())
    assert len(ads[0].calls) == 0 and len(ads[2].calls) == 0
    assert r.chat(make_req(), provider="c").provider == "c"


def test_manual_unknown_or_unconfigured_provider():
    ads = trio()
    ads[1].configured = False
    r, _ = make_router(ads, order=ORDER, mode="manual")
    with pytest.raises(BadRequestError):
        r.chat(make_req())                       # no provider named at all
    with pytest.raises(BadRequestError):
        r.chat(make_req(), provider="zzz")
    with pytest.raises(AuthError):
        r.chat(make_req(), provider="b")         # no key


def test_unknown_mode_rejected():
    r, _ = make_router(trio(), order=ORDER)
    with pytest.raises(BadRequestError):
        r.chat(make_req(), mode="chaos")


def test_rotation_round_robin_and_skips_unconfigured():
    ads = trio()
    r, _ = make_router(ads, order=ORDER, mode="rotation", rotation=ORDER)
    assert [r.chat(make_req()).provider for _ in range(4)] == ["a", "b", "c", "a"]
    ads[1].configured = False
    seen = {r.chat(make_req()).provider for _ in range(4)}
    assert seen == {"a", "c"}


def test_rotation_fails_over_within_rotated_list():
    ads = trio(b=(UnavailableError("x"),))
    r, _ = make_router(ads, order=ORDER, mode="rotation", rotation=ORDER)
    r.chat(make_req())                     # a
    resp = r.chat(make_req())              # starts at b, fails, goes to c
    assert (resp.provider, resp.attempts) == ("c", 2)


def test_auto_prefers_capability_match():
    ads = [FakeAdapter("a", caps={"fast"}), FakeAdapter("b", caps={"reasoning", "code"}),
           FakeAdapter("c", caps={"vision"})]
    r, _ = make_router(ads, order=ORDER, mode="auto")
    assert r.chat(make_req(task_type="code")).provider == "b"
    assert r.chat(make_req(task_type="vision")).provider == "c"
    assert r.chat(make_req(task_type="fast")).provider == "a"


def test_auto_prefers_cheaper_and_faster_when_capabilities_tie():
    ads = [FakeAdapter("a", price=(10, 10)), FakeAdapter("b", price=(0.1, 0.1))]
    r, _ = make_router(ads, order=["a", "b"], mode="auto")
    assert r.chat(make_req()).provider == "b"
    # Observed latency also matters: make b very slow, a fast, equal prices.
    ads = [FakeAdapter("a", latency=50), FakeAdapter("b", latency=20000)]
    r, _ = make_router(ads, order=["b", "a"], mode="auto")
    r._ewma.update({"a": 50.0, "b": 20000.0})
    assert r.chat(make_req()).provider == "a"


def test_auto_demotes_open_circuit_and_falls_back():
    ads = [FakeAdapter("a", (RateLimitError("429"),), caps={"code"}),
           FakeAdapter("b", caps=())]
    r, _ = make_router(ads, order=["a", "b"], mode="auto")
    assert r.chat(make_req(task_type="code")).provider == "b"   # a failed -> b
    assert r.chat(make_req(task_type="code")).provider == "b"   # a demoted
    assert len(ads[0].calls) == 1


def test_auto_makes_no_extra_provider_calls_for_routing():
    ads = trio()
    r, _ = make_router(ads, order=ORDER, mode="auto")
    r.chat(make_req())
    assert sum(len(a.calls) for a in ads) == 1


# ---------------------------------------------------------------- fallback
def test_fallback_moves_past_retryable_errors():
    ads = trio(a=(RateLimitError("429"),), b=(UnavailableError("503"),))
    r, _ = make_router(ads, order=ORDER)
    resp = r.chat(make_req())
    assert (resp.provider, resp.attempts) == ("c", 3)


def test_fallback_attempts_are_bounded():
    ads = [FakeAdapter(n, (UnavailableError("x"),)) for n in "abcd"]
    r, _ = make_router(ads, order=list("abcd"), max_attempts=2)
    with pytest.raises(UnavailableError) as ei:
        r.chat(make_req())
    assert sum(len(a.calls) for a in ads) == 2
    assert len(ei.value.errors) == 2 and ei.value.retryable


def test_each_provider_tried_at_most_once_per_call():
    ads = [FakeAdapter("a", (UnavailableError("x"),))]
    r, _ = make_router(ads, order=["a"], max_attempts=5)
    with pytest.raises(UnavailableError):
        r.chat(make_req())
    assert len(ads[0].calls) == 1


def test_auth_error_skips_provider_without_retrying_it():
    ads = trio(a=(AuthError("bad key"),))
    r, clock = make_router(ads, order=ORDER)
    assert r.chat(make_req()).provider == "b"
    assert len(ads[0].calls) == 1
    assert r.chat(make_req()).provider == "b"     # a stays out (auth cooldown)
    assert len(ads[0].calls) == 1


def test_bad_request_raises_immediately_without_failover():
    ads = trio(a=(BadRequestError("too long"),))
    r, _ = make_router(ads, order=ORDER)
    with pytest.raises(BadRequestError):
        r.chat(make_req())
    assert len(ads[1].calls) == 0
    # and a bad request must not open the breaker
    assert r.breaker.state("a") == "closed"


def test_no_configured_provider_is_a_clear_error():
    ads = trio()
    for a in ads:
        a.configured = False
    r, _ = make_router(ads, order=ORDER)
    with pytest.raises(UnavailableError, match="no provider"):
        r.chat(make_req())


def test_disabled_provider_is_never_called():
    ads = trio()
    r, _ = make_router(ads, order=ORDER, enabled={"a": False})
    assert r.chat(make_req()).provider == "b"
    assert not ads[0].calls


# --------------------------------------------------------- circuit breaker
def test_circuit_opens_then_half_open_then_closes():
    ads = trio(a=(RateLimitError("429"), "recovered"))
    r, clock = make_router(ads, order=ORDER)
    assert r.chat(make_req()).provider == "b"
    assert r.breaker.state("a") == "open"
    clock.advance(299)
    assert r.chat(make_req()).provider == "b" and len(ads[0].calls) == 1
    clock.advance(2)                                  # quota cooldown (300s) over
    assert r.breaker.state("a") == "half_open"
    assert r.chat(make_req()).provider == "a"         # the probe succeeds
    assert r.breaker.state("a") == "closed"


def test_half_open_probe_failure_reopens():
    ads = trio(a=(UnavailableError("x"),))
    r, clock = make_router(ads, order=ORDER)
    r.chat(make_req())
    clock.advance(31)                                 # unavailable cooldown 30s
    assert r.breaker.state("a") == "half_open"
    r.chat(make_req())                                # probe fails again
    assert r.breaker.state("a") == "open"
    assert len(ads[0].calls) == 2


def test_half_open_allows_only_one_probe():
    r, clock = make_router(trio(), order=ORDER)
    r.breaker.record_failure("a", UnavailableError("x"))
    clock.advance(31)
    assert r.breaker.allow("a") is True
    assert r.breaker.allow("a") is False              # probe in flight


def test_cooldown_lengths_by_failure_class():
    r, clock = make_router(trio(), order=ORDER)
    r.breaker.record_failure("a", RateLimitError("q"))
    r.breaker.record_failure("b", UnavailableError("u"))
    assert round(r.breaker.retry_in("a")) == 300
    assert round(r.breaker.retry_in("b")) == 30
    r.breaker.record_failure("c", RateLimitError("q", retry_after=12))
    assert round(r.breaker.retry_in("c")) == 12


def test_all_circuits_open_reports_unavailable():
    ads = trio()
    r, _ = make_router(ads, order=ORDER)
    for n in ORDER:
        r.breaker.record_failure(n, UnavailableError("x"))
    with pytest.raises(UnavailableError, match="circuit open"):
        r.chat(make_req())
    assert not any(a.calls for a in ads)


# ------------------------------------------------------------------ budget
def test_budget_blocks_before_calling(tmp_path):
    ads = [FakeAdapter("a", price=(1000.0, 1000.0))]      # est >> cap
    clock = FakeClock()
    r = ProviderRouter(ads, ProviderConfig(order=["a"], daily_budget_usd=0.01),
                       clock=clock, wall_clock=clock, usage_log_path=None,
                       budget_path=tmp_path / "b.json")
    with pytest.raises(BudgetExceeded):
        r.chat(make_req(max_tokens=100))
    assert not ads[0].calls


def test_budget_accumulates_persists_and_resets_daily(tmp_path):
    path = tmp_path / "b.json"
    clock = FakeClock(1_700_000_000.0)

    def mk():
        ads = [FakeAdapter("a", price=(1_000_000.0, 0.0))]   # $1/token in, 10 in = $10
        return ProviderRouter(ads, ProviderConfig(order=["a"], daily_budget_usd=25.0),
                              clock=clock, wall_clock=clock, usage_log_path=None,
                              budget_path=path), ads

    r, _ = mk()
    r.chat(make_req("x" * 4, max_tokens=1))     # est in 1 tok = $1 ok; actual $10
    assert r.spent_today() == pytest.approx(10.0)
    r2, _ = mk()                                # new process: counter persisted
    assert r2.spent_today() == pytest.approx(10.0)
    r2.chat(make_req("x" * 4, max_tokens=1))
    with pytest.raises(BudgetExceeded):         # spent $20 + estimated $10 > $25 cap
        r2.chat(make_req("x" * 4 * 10, max_tokens=1))
    clock.advance(2 * 86400)
    assert r2.spent_today() == 0.0              # next day: reset
    r2.chat(make_req("x" * 4, max_tokens=1))


def test_budget_none_disables_and_zero_blocks():
    clock = FakeClock()
    ads = [FakeAdapter("a", price=(1e6, 1e6))]
    r = ProviderRouter(ads, ProviderConfig(order=["a"], daily_budget_usd=None),
                       clock=clock, wall_clock=clock, usage_log_path=None, budget_path=None)
    r.chat(make_req())
    r0 = ProviderRouter([FakeAdapter("a")], ProviderConfig(order=["a"], daily_budget_usd=0.0),
                        clock=clock, wall_clock=clock, usage_log_path=None, budget_path=None)
    with pytest.raises(BudgetExceeded):
        r0.chat(make_req())


def test_budget_blocked_probe_does_not_wedge_breaker(tmp_path):
    clock = FakeClock()
    ads = [FakeAdapter("a", price=(1e6, 1e6))]
    r = ProviderRouter(ads, ProviderConfig(order=["a"], daily_budget_usd=0.0),
                       clock=clock, wall_clock=clock, usage_log_path=None, budget_path=None)
    r.breaker.record_failure("a", UnavailableError("x"))
    clock.advance(31)
    with pytest.raises(BudgetExceeded):
        r.chat(make_req())
    assert r.breaker.peek_available("a")      # probe slot was released


# ------------------------------------------------------------ cross-verify
def reviewer_setup(first="42", second=AGREE, **kw):
    ads = [FakeAdapter("a", (first,)), FakeAdapter("b", (second,)), FakeAdapter("c", (AGREE,))]
    r, _ = make_router(ads, order=ORDER, **kw)
    return r, ads


def test_verify_agree_uses_a_different_provider_and_keeps_answer():
    r, ads = reviewer_setup()
    resp = r.chat(make_req("q"), verify=True)
    assert resp.text == "42" and resp.provider == "a"
    v = resp.verdict
    assert (v.status, v.agrees, v.issues, v.reviewer) == ("agree", True, [], "b")
    assert len(ads[0].calls) == 1               # reviewer was NOT the first provider
    # the reviewer saw the question and the answer
    body = ads[1].calls[0].messages[0].content
    assert "q" in body and "42" in body and ads[1].calls[0].json_mode


def test_verify_disagree_reports_issues_and_never_overwrites():
    r, _ = reviewer_setup(second=DISAGREE)
    resp = r.chat(make_req(), verify=True)
    assert resp.text == "42"
    assert (resp.verdict.status, resp.verdict.agrees) == ("disagree", False)
    assert resp.verdict.issues == ["wrong date"]


def test_verify_without_second_provider_is_unverified():
    r, _ = make_router([FakeAdapter("a", ("x",))], order=["a"])
    resp = r.chat(make_req(), verify=True)
    assert resp.text == "x"
    assert (resp.verdict.status, resp.verdict.agrees) == ("unverified", None)
    assert "no second provider" in resp.verdict.issues[0]


def test_verify_second_provider_failing_tries_next_then_unverified():
    ads = [FakeAdapter("a", ("x",)), FakeAdapter("b", (UnavailableError("down"),)),
           FakeAdapter("c", (AGREE,))]
    r, _ = make_router(ads, order=ORDER)
    resp = r.chat(make_req(), verify=True)
    assert (resp.verdict.status, resp.verdict.reviewer) == ("agree", "c")

    ads = [FakeAdapter("a", ("x",)), FakeAdapter("b", (UnavailableError("down"),))]
    r, _ = make_router(ads, order=["a", "b"])
    resp = r.chat(make_req(), verify=True)
    assert resp.text == "x" and resp.verdict.status == "unverified"
    assert "UnavailableError" in resp.verdict.issues[0]


def test_verify_garbage_reply_is_unverified_not_agree():
    ads = [FakeAdapter("a", ("x",)), FakeAdapter("b", ("sure, looks fine!",))]
    r, _ = make_router(ads, order=["a", "b"])
    assert r.chat(make_req(), verify=True).verdict.status == "unverified"


def test_verify_respects_budget():
    clock = FakeClock()
    ads = [FakeAdapter("a", ("x",), price=(0.0, 0.0)),
           FakeAdapter("b", (AGREE,), price=(1e6, 1e6))]
    r = ProviderRouter(ads, ProviderConfig(order=["a", "b"], daily_budget_usd=1.0),
                       clock=clock, wall_clock=clock, usage_log_path=None, budget_path=None)
    resp = r.chat(make_req(), verify=True)
    assert resp.text == "x" and resp.verdict.status == "unverified"
    assert "budget" in resp.verdict.issues[0]


@pytest.mark.parametrize("text,expected", [
    ('{"agrees": true, "issues": []}', (True, [])),
    ('```json\n{"agrees": false, "issues": ["a", "b"]}\n```', (False, ["a", "b"])),
    ('{"agrees": "yes"}', None),
    ("nothing", None),
    ('{"agrees": true, "issues": "one"}', (True, ["one"])),
])
def test_parse_verdict(text, expected):
    assert parse_verdict(text) == expected


# ------------------------------------------------------ usage log + secrets
def test_usage_log_has_no_prompts_or_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secretsecretsecret")
    log = tmp_path / "logs" / "usage.jsonl"
    clock = FakeClock(1_700_000_000.0)
    ads = [FakeAdapter("a", (UnavailableError("boom sk-secretsecretsecret"),)),
           FakeAdapter("b", ("the answer is PRIVATE-REPLY",))]
    r = ProviderRouter(ads, ProviderConfig(order=["a", "b"]), clock=clock,
                       wall_clock=clock, usage_log_path=log, budget_path=None)
    r.chat(make_req("PRIVATE-PROMPT"))
    raw = log.read_text()
    assert "PRIVATE" not in raw and "sk-secret" not in raw and "boom" not in raw
    rows = [json.loads(line) for line in raw.splitlines()]
    assert [(x["provider"], x["status"]) for x in rows] == [("a", "error"), ("b", "ok")]
    assert set(rows[1]) >= {"ts", "latency_ms", "input_tokens", "output_tokens", "cost_usd"}


def test_error_messages_are_redacted(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-gemini-key-123")
    e = UnavailableError("failed https://x/?key=super-secret-gemini-key-123&a=1")
    assert "super-secret" not in str(e)


# ------------------------------------------------- context across providers
def test_context_preserved_across_provider_switch(tmp_path):
    from core.providers.store import ConversationStore
    store = ConversationStore(tmp_path / "c.sqlite")
    ads = [FakeAdapter("a", ("A1", RateLimitError("429"))),
           FakeAdapter("b", ("B1",))]
    r, _ = make_router(ads, order=["a", "b"])
    assert r.chat_session(store, "s", "first question").provider == "a"
    resp = r.chat_session(store, "s", "second question")     # a rate-limited -> b
    assert resp.provider == "b"
    seen = [(m.role, m.content) for m in ads[1].calls[0].messages]
    assert seen == [("user", "first question"), ("assistant", "A1"),
                    ("user", "second question")]
    hist = [(m.role, m.content) for m in store.history("s")]
    assert hist[-2:] == [("user", "second question"), ("assistant", "B1")]


def test_failed_turn_is_not_persisted(tmp_path):
    from core.providers.store import ConversationStore
    store = ConversationStore(tmp_path / "c.sqlite")
    r, _ = make_router([FakeAdapter("a", (UnavailableError("x"),))], order=["a"])
    with pytest.raises(UnavailableError):
        r.chat_session(store, "s", "hello")
    assert store.count("s") == 0


def test_memory_context_injected_into_system_prompt(tmp_path):
    from core.providers.store import ConversationStore
    store = ConversationStore(tmp_path / "c.sqlite", context_provider=lambda: "User likes tea.")
    ad = FakeAdapter("a", ("ok",))
    r, _ = make_router([ad], order=["a"])
    r.chat_session(store, "s", "hi", system="Be brief.")
    assert ad.calls[0].system == "Be brief.\n\nUser likes tea."


def test_achat_runs():
    import asyncio
    r, _ = make_router(trio(), order=ORDER)
    resp = asyncio.run(r.achat(make_req()))
    assert resp.provider == "a"
