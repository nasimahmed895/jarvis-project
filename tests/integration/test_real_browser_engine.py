"""Runs the EXACT JavaScript JARVIS sends to the user's Chrome against a
Facebook-like page in headless Chromium: click by description, type into a
contenteditable composer inside a position:fixed dialog, post, verify."""
from pathlib import Path

import pytest

pw = pytest.importorskip("playwright.sync_api")
from actions import _mac_chrome as mc            # noqa: E402
from core import tool_result as tr               # noqa: E402

FIX = Path(__file__).resolve().parent.parent / "fixtures" / "fb_like.html"


@pytest.fixture()
def page(monkeypatch):
    try:
        p = pw.sync_playwright().start()
        b = p.chromium.launch()
    except Exception as e:
        pytest.skip(f"no chromium: {e}")
    pg = b.new_page()
    pg.goto(FIX.as_uri())
    monkeypatch.setattr(mc, "execute_js", lambda browser, js: str(pg.evaluate(js)))
    yield pg
    b.close()
    p.stop()


def test_full_post_flow_by_description(page):
    out = mc.click_text("chrome", "The 'What's on your mind' box in the feed area")
    assert not tr.is_failure(out), out
    assert page.evaluate("window.opened") == 1
    out = mc.type_text("chrome", None, "Hisab Easy makes bookkeeping simple.")
    assert not tr.is_failure(out), out
    assert "bookkeeping" in page.evaluate("document.getElementById('editor').innerText")
    out = mc.click_text("chrome", "Post button")
    assert not tr.is_failure(out), out
    assert "bookkeeping" in page.evaluate("window.posted")


def test_model_style_description_with_location_clause(page):
    out = mc.click_text("chrome", "The 'Create post' button in the professional dashboard area")
    assert not tr.is_failure(out), out
    assert page.evaluate("window.created") == 1


def test_curly_apostrophe_and_trailing_name(page):
    out = mc.click_text("chrome", "What's on your mind, Hisab Easy?")
    assert not tr.is_failure(out), out


def test_selector_click_stays_in_page(page):
    out = mc.click_text("chrome", "", selector="#createPost")
    assert not tr.is_failure(out), out


def test_miss_is_typed_failure_listing_real_labels(page):
    out = mc.click_text("chrome", "Publish to Instagram")
    assert tr.is_failure(out)
    assert "Create post" in out and "Nothing was clicked" in out


def test_hidden_post_button_is_not_clicked_before_dialog_opens(page):
    # The only "Post" before opening is display:none; must not "succeed".
    out = mc.click_text("chrome", "Post")
    assert page.evaluate("window.posted") is None


def test_type_without_open_editor_fails_honestly(page):
    out = mc.type_text("chrome", None, "hello")
    assert tr.is_failure(out)


def test_named_missing_field_does_not_type_elsewhere(page):
    """Review M8: a hint that matches nothing must not fall back to another editor."""
    mc.click_text("chrome", "What's on your mind")
    out = mc.type_text("chrome", "#no-such-field", "secret")
    assert tr.is_failure(out)
    assert "secret" not in page.evaluate("document.getElementById('editor').innerText")


def test_destructive_short_label_needs_real_match(page):
    """Review L9: 'Delete' must not be clicked for 'Delete draft'."""
    page.evaluate("""() => { const b=document.createElement('button'); b.textContent='Delete';
        b.onclick=()=>window.deleted=1; document.body.appendChild(b); }""")
    mc.click_text("chrome", "Delete draft")
    assert page.evaluate("window.deleted") is None
