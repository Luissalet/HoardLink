"""«Related across the family»: the ``item-title`` attribute (``title`` kept as its older spelling), results without a
date, and the hit-level ``valid_from`` / ``recorded_from`` the memory returns (Python = Node)."""
from __future__ import annotations

from hoard_link import fam_related as rel
from tests.commons.jsrun import run_js
from tests.commons.test_related_browser import READY, App, app, browser, page_html, wait_state  # noqa: F401 (fixtures)

SCOPE = {"sphere": "personal"}


def _open(browser, app, html):  # noqa: F811
    app.page = html
    page = browser.new_page(viewport={"width": 900, "height": 800}, reduced_motion="reduce")
    page.goto(app.url)
    return page


def test_item_title_is_what_the_element_sends(browser, app):  # noqa: F811
    page = _open(browser, app, page_html().replace(' title="Lease renewal 2026"', ' item-title="Lease renewal 2026"'))
    wait_state(page, "ready")
    [query] = app.related_calls()
    assert query["title"] == ["Lease renewal 2026"]
    assert page.evaluate("document.querySelector('hoard-related').hasAttribute('title')") is False   # no tooltip
    page.close()


def test_item_title_wins_over_the_older_title_and_a_change_asks_again(browser, app):  # noqa: F811
    html = page_html().replace(' title="Lease renewal 2026"', ' item-title="Insurance policy" title="Old tooltip"')
    page = _open(browser, app, html)
    wait_state(page, "ready")
    assert [q["title"][0] for q in app.related_calls()] == ["Insurance policy"]
    page.evaluate("document.querySelector('hoard-related').setAttribute('item-title', 'Water bill')")
    page.wait_for_function("() => document.querySelector('hoard-related').state === 'ready'")
    page.wait_for_timeout(300)
    assert [q["title"][0] for q in app.related_calls()] == ["Insurance policy", "Water bill"]
    page.evaluate("document.querySelector('hoard-related').removeAttribute('item-title')")
    page.wait_for_timeout(400)
    assert app.related_calls()[-1]["title"] == ["Old tooltip"]                  # back to the older spelling
    page.close()


def test_the_older_title_alone_still_works(browser, app):  # noqa: F811
    page = _open(browser, app, page_html())
    wait_state(page, "ready")
    assert app.related_calls()[0]["title"] == ["Lease renewal 2026"]
    page.close()


def test_an_item_without_a_date_draws_no_date_slot(browser, app):  # noqa: F811
    page = _open(browser, app, page_html())
    wait_state(page, "ready")
    host = page.locator("hoard-related")
    assert READY["items"][1]["when"] is None
    assert host.locator("time").count() == 2                                     # only the two dated items
    undated = host.locator("li").nth(1).locator("a")
    assert undated.locator("time").count() == 0
    assert undated.evaluate("(a) => [...a.children].map((n) => n.className)") == ["name", "snip"]
    assert "undefined" not in undated.inner_text() and "null" not in undated.inner_text()
    page.close()


HITS = [{**hit, "scope": SCOPE} for hit in (
    {"uri": "hoard://links/link/1", "title": "Valid", "valid_from": "2026-03-01T00:00:00Z", "recorded_from": "2026-04-01"},
    {"uri": "hoard://links/link/2", "title": "Recorded", "recorded_from": "2026-05-02T08:00:00Z"},
    {"uri": "hoard://talos/minutes/3", "title": "Epoch", "recorded_from": 1767225600},
    {"uri": "hoard://talos/minutes/4", "title": "Source", "valid_from": None, "source": {"saved_at": "2026-06-03"}},
    {"uri": "hoard://people/person/5", "title": "Undated", "valid_from": "", "recorded_from": "not a date"},
)]


def test_hit_level_dates_fill_when_in_python_and_node():
    expected = ["2026-03-01T00:00:00Z", "2026-05-02T08:00:00Z", "2026-01-01T00:00:00Z", "2026-06-03", None]
    by_uri = {item["uri"]: item["when"] for item in rel.select(HITS, limit=10)}      # the default scope: personal
    assert by_uri == {hit["uri"]: when for hit, when in zip(HITS, expected)}
    [node] = run_js("fam-related.js", [{"fn": "select", "args": [HITS], "opts": {"limit": 10}}])
    assert {item["uri"]: item["when"] for item in node} == by_uri
