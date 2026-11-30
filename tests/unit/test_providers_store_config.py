"""ConversationStore, config loading, redaction and the bench script."""
from __future__ import annotations

import json

import pytest

from core.providers import ConversationStore, Message, load_config, redact
from core.providers.config import DEFAULT_CONFIG_PATH, ProviderConfig, parse_config

pytestmark = pytest.mark.unit


# -------------------------------------------------------------------- store
@pytest.fixture
def store(tmp_path):
    return ConversationStore(tmp_path / "sub" / "c.sqlite")


def test_append_and_history_roundtrip(store):
    store.append("s1", "user", "hello")
    store.append("s1", "assistant", "hi", provider="a", model="m")
    store.append("s2", "user", "other")
    assert store.history("s1") == [Message("user", "hello"), Message("assistant", "hi")]
    assert store.history("nope") == []
    assert store.sessions() == ["s2", "s1"] and store.count() == 3


def test_history_max_chars_keeps_newest_and_starts_with_user(store):
    for i, role in enumerate(["user", "assistant", "user", "assistant", "user"]):
        store.append("s", role, f"{i}" * 10)
    h = store.history("s", max_chars=35)         # fits the last three (30 chars)
    assert [m.content[0] for m in h] == ["2", "3", "4"] and h[0].role == "user"
    h = store.history("s", max_chars=25)         # last two -> leading assistant dropped
    assert [m.content[0] for m in h] == ["4"]
    long = store.history("s", max_chars=4)       # newest alone too long -> truncated
    assert long == [Message("user", "4444")]


def test_delete_session_and_clear_all(store):
    store.append("a", "user", "1")
    store.append("a", "assistant", "2")
    store.append("b", "user", "3")
    assert store.delete_session("a") == 2
    assert store.history("a") == [] and store.count() == 1
    assert store.delete_session("a") == 0
    assert store.clear_all() == 1 and store.count() == 0


def test_store_validates_input(store):
    with pytest.raises(ValueError):
        store.append("s", "system", "x")
    with pytest.raises(ValueError):
        store.append("", "user", "x")


def test_store_persists_across_instances(tmp_path):
    ConversationStore(tmp_path / "c.sqlite").append("s", "user", "kept")
    assert ConversationStore(tmp_path / "c.sqlite").history("s")[0].content == "kept"


def test_context_provider_and_failure_tolerance(tmp_path):
    ok = ConversationStore(tmp_path / "a.sqlite", context_provider=lambda: "  fact  ")
    req = ok.build_request("s", "q", system="sys")
    assert req.system == "sys\n\nfact" and req.messages[-1] == Message("user", "q")
    assert ok.count("s") == 1                      # recorded by default

    def boom():
        raise RuntimeError("memory down")
    bad = ConversationStore(tmp_path / "b.sqlite", context_provider=boom)
    assert bad.build_request("s", "q", system="sys").system == "sys"


def test_build_request_forwards_request_kwargs(store):
    r = store.build_request("s", "q", max_tokens=77, task_type="code", record=False)
    assert (r.max_tokens, r.task_type) == (77, "code") and store.count() == 0


def test_default_store_path_is_gitignored_location():
    from core.providers.store import DEFAULT_PATH
    assert DEFAULT_PATH.name == "conversations.sqlite" and DEFAULT_PATH.parent.name == "memory"


# ------------------------------------------------------------------- config
def test_defaults_when_file_missing(tmp_path):
    cfg = load_config(tmp_path / "missing.json")
    assert cfg.mode == "fallback" and cfg.max_attempts == 3
    assert cfg.order == ["gemini", "anthropic", "openai"] and cfg.warnings == []
    assert cfg.daily_budget_usd == 2.0 and cfg.timeout_for("openai") == 30.0
    assert cfg.cooldowns["quota"] == 300 and cfg.cooldowns["unavailable"] == 30


def test_repo_default_path_not_required():
    # Nothing in the layer needs config/providers.json to exist.
    assert isinstance(load_config(), ProviderConfig)


def test_example_config_parses_cleanly():
    example = DEFAULT_CONFIG_PATH.with_name("providers.example.json")
    cfg = load_config(example)
    assert cfg.warnings == [] and cfg.models["anthropic"] == "claude-sonnet-5-5"
    assert cfg.timeout_for("anthropic") == 60.0 and cfg.timeout_for("gemini") == 30.0
    assert "api_key" not in example.read_text().lower()


def test_full_config_is_applied(tmp_path):
    p = tmp_path / "p.json"
    p.write_text(json.dumps({
        "mode": "ROTATION", "order": ["Openai", "gemini"], "rotation": ["gemini"],
        "enabled": {"openai": False}, "models": {"openai": "gpt-x"},
        "daily_budget_usd": None, "max_attempts": 2, "timeouts": {"default": 5, "gemini": 9},
        "prices": {"openai": {"gpt-x": [1, 2]}}}))
    cfg = load_config(p)
    assert cfg.warnings == [] and cfg.mode == "rotation"
    assert cfg.order == ["openai", "gemini"] and cfg.rotation_list() == ["gemini"]
    assert not cfg.is_enabled("openai") and cfg.is_enabled("gemini")
    assert cfg.daily_budget_usd is None and cfg.max_attempts == 2
    assert cfg.timeout_for("gemini") == 9 and cfg.timeout_for("anthropic") == 5
    assert cfg.prices["openai"]["gpt-x"] == (1.0, 2.0)


@pytest.mark.parametrize("content", ["{not json", "[]", "", "null", '"str"'])
def test_malformed_files_fall_back_to_defaults(tmp_path, content):
    p = tmp_path / "bad.json"
    p.write_text(content)
    cfg = load_config(p)
    assert cfg.mode == "fallback" and cfg.max_attempts == 3 and cfg.warnings


def test_bad_fields_are_ignored_individually():
    cfg = parse_config({"mode": "chaos", "max_attempts": 0, "order": "gemini",
                        "daily_budget_usd": -1, "timeouts": {"default": "fast", "x": 4},
                        "enabled": {"a": "yes"}, "models": {"a": ""},
                        "cooldowns": {"quota": 60}, "prices": {"a": "x"}})
    assert cfg.mode == "fallback" and cfg.max_attempts == 3
    assert cfg.order == ["gemini", "anthropic", "openai"] and cfg.daily_budget_usd == 2.0
    assert cfg.timeouts["default"] == 30.0 and cfg.timeouts["x"] == 4.0
    assert cfg.enabled == {} and cfg.models == {} and cfg.prices == {}
    assert cfg.cooldowns["quota"] == 60 and cfg.cooldowns["unavailable"] == 30
    assert len(cfg.warnings) >= 7


def test_unreadable_config_path_is_not_fatal(tmp_path):
    cfg = load_config(tmp_path)          # a directory, not a file
    assert cfg.warnings and cfg.mode == "fallback"


# ---------------------------------------------------------------- redaction
@pytest.mark.parametrize("raw", [
    "bad key sk-ant-api03-ABCDEFGHIJKLMNOP",
    "https://x/v1?key=AIzaSyA1234567890abcdefghij&alt=json",
    "Authorization: Bearer abcdef123456.tok",
    '{"api_key": "plainsecretvalue"}',
])
def test_redact_shapes(raw):
    out = redact(raw)
    for leak in ("ABCDEFGHIJKLMNOP", "AIzaSyA1234567890", "abcdef123456", "plainsecretvalue"):
        assert leak not in out
    assert "REDACTED" in out


def test_redact_env_values_and_passthrough(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "opaque-key-without-known-shape")
    assert "opaque" not in redact("oops opaque-key-without-known-shape here")
    assert redact("nothing secret here") == "nothing secret here"


# ------------------------------------------------------------- bench script
def _clear_keys(monkeypatch):
    for v in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(v, raising=False)


def test_bench_exits_cleanly_without_keys(monkeypatch, tmp_path):
    from scripts import bench_providers
    _clear_keys(monkeypatch)
    lines: list[str] = []
    rc = bench_providers.main(["--out-dir", str(tmp_path)], out=lines.append)
    assert rc == 0 and "No provider has an API key" in lines[0]
    assert list(tmp_path.iterdir()) == []


def test_bench_dry_run_makes_no_calls(monkeypatch, tmp_path):
    from scripts import bench_providers
    _clear_keys(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-dryrun-0123456789")
    lines: list[str] = []
    assert bench_providers.main(["--dry-run", "--out-dir", str(tmp_path)], out=lines.append) == 0
    assert "Dry run" in lines[0] and "openai" in lines[0]
    assert "sk-dryrun" not in lines[0]


def test_bench_caps_and_report(tmp_path):
    from scripts import bench_providers
    from tests.unit._providers_fakes import FakeAdapter
    ads = [FakeAdapter("a", price=(1.0, 1.0)), FakeAdapter("b", price=(1.0, 1.0))]
    rows = bench_providers.run_bench(ads, max_calls=3, budget_usd=100.0)
    assert sum(len(a.calls) for a in ads) == 3
    assert sum(r["status"] == "ok" for r in rows) == 3
    assert any("call cap" in r["status"] for r in rows)
    # budget cap: every estimate exceeds it, so nothing is called
    ads2 = [FakeAdapter("a", price=(1e6, 1e6))]
    rows2 = bench_providers.run_bench(ads2, max_calls=10, budget_usd=0.001)
    assert not ads2[0].calls and all("budget" in r["status"] for r in rows2)
    md = bench_providers.render_markdown(rows, {"when": "t", "calls": 3, "max_calls": 3,
                                                "budget_usd": 100, "spent": 0.0})
    assert "| a | m |" in md and md.startswith("# Provider benchmark")
