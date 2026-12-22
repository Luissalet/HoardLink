"""What a person reads and a screen reader says: no codes in the central memory page, a name for every button of the bar."""
import functools
import json

import pytest

from ._hub_fakes import make_hub, serve


def _fulfil(body, route, _request):
    route.fulfill(status=200, content_type="application/json", body=body)


@pytest.fixture
def pages(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    hub = make_hub(tmp_path, [])
    server = serve(hub)
    with playwright.sync_playwright() as client:
        browser = client.chromium.launch(headless=True, args=["--disable-gpu"])

        def open_(route, width, locale, answers=None):
            page = browser.new_context(viewport={"width": width, "height": 844}, locale=locale, service_workers="block").new_page()
            for path, reply in (answers or {}).items():
                page.route(path, functools.partial(_fulfil, json.dumps(reply)))
            page.goto(hub.config.url.rstrip("/") + route)
            return page
        yield open_, playwright.expect, hub
        browser.close()
    server.shutdown()
    server.server_close()
    hub.close()


@pytest.mark.parametrize("status, spanish, english", [("no_model", "sin modelo", "no model"),
                                                      ("embedding_unavailable", "el modelo no contesta", "the model does not answer")])
def test_the_vectors_without_a_model_are_told_in_words(pages, status, spanish, english):
    open_, expect, hub = pages
    report = {**hub.facet("knowledge_status").report(), "mopple": {
        "registered": True, "name": "Memory", "url": "", "running": True, "refresh": {"available": False, "sources": []},
        "vectors": {"available": True, "attention": [], "filler": {"status": status, "embedded": 0},
                    "spaces": [{"space": "items", "with_text": 195, "with_vector": 0, "percent": 0.0}]}}}
    for locale, text in (("es-ES", spanish), ("en-GB", english)):
        page = open_("/#hub/knowledge_status", 1280, locale, {"**/api/knowledge/status*": report})
        expect(page.locator("#tab-knowledge_status")).to_contain_text(text)
        expect(page.locator("#tab-knowledge_status")).not_to_contain_text(status)


def test_every_button_of_the_bar_has_a_name_on_a_phone(pages):
    open_, expect, _hub = pages
    page = open_("/#hub/home", 390, "es-ES")
    expect(page.get_by_role("button", name="Capturar")).to_be_visible()
    nameless = page.evaluate("""() => [...document.querySelectorAll('header button, header a')].filter(e => e.offsetParent
        && !(e.innerText.trim() || e.getAttribute('aria-label'))).map(e => e.outerHTML.slice(0, 160))""")
    assert nameless == []
