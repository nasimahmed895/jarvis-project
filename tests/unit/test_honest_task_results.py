"""A failed step must never be recorded as done (the 'PDF created' lie)."""
from core import tool_result as tr, approval


def test_looks_failed_catches_plain_error_sentences():
    for s in ["dst_path is required when content is inline.", "Source not found: /x.md",
              "Error: boom", "File not found: a.pdf", "research: no web results for 'x'.",
              "No content supplied."]:
        assert tr.looks_failed(s), s


def test_looks_failed_ignores_normal_and_long_output():
    assert not tr.looks_failed("Wrote /tmp/a.pdf (1234 bytes)")
    assert not tr.looks_failed("Task #1 done: all good")
    assert not tr.looks_failed("report body " + "x not found y " * 50)
    assert not tr.looks_failed(None)


def test_pdf_inline_without_dst_gets_default_and_is_created(tmp_path, monkeypatch):
    from actions import pdf_gen
    if not pdf_gen._HAS_REPORTLAB:
        return
    monkeypatch.setattr(pdf_gen.Path, "home", classmethod(lambda c: tmp_path))
    out = pdf_gen._tool_entry({"content": "# Hello\nworld", "title": "My Report"})
    assert not tr.is_failure(out), out
    assert list((tmp_path / "Documents" / "JARVIS Reports").glob("*.pdf"))


def test_pdf_empty_content_is_typed_failure():
    from actions import pdf_gen
    assert tr.is_failure(pdf_gen._tool_entry({"content": "  "}))


def test_research_empty_is_typed_failure(monkeypatch):
    from actions import research
    monkeypatch.setattr(research, "_plan_queries", lambda *a, **k: ["q"])
    monkeypatch.setattr(research, "_run_search", lambda q: [])
    out = research.research({"topic": "Hisab Easy"}) if hasattr(research, "research") else None
    if out is not None:
        assert tr.is_failure(out)


def test_read_verbs_are_lvl1_but_delete_stays_lvl3():
    assert approval.classify("file_controller", {"action": "read"}).level == 1
    assert approval.classify("agent", {"action": "result"}).level == 1
    assert approval.classify("file_controller", {"action": "delete"}).level == 3
    assert approval.classify("file_controller", {"action": "move_to_trash"}).level == 3
    assert approval.classify("file_controller", {"action": "write"}).level == 2
