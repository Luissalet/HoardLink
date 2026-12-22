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


def test_the_last_day_is_told_without_event_names(pages):
    open_, expect, hub = pages
    for kind, times in (("things.changed", 2), ("digest.item", 3), ("hub.app.started", 4), ("hub.disk.low", 1)):
        for _ in range(times):
            hub.events.emit(kind, source="hub", data={})
    for locale, started, rest in (("es-ES", "4 aplicaciones arrancadas", "y 1 clase más"), ("en-GB", "4 applications started", "and 1 more kind")):
        card = open_("/#hub/home", 1280, locale).locator(".ht-activity")
        expect(card).to_contain_text(started)
        expect(card).to_contain_text(rest)
        assert "." not in card.locator(".ht-types").inner_text()
        assert card.get_by_text(rest).get_attribute("title") == "hub.disk.low ×1"


def test_the_filters_of_events_and_repositories_are_in_the_persons_language(pages):
    open_, expect, _hub = pages
    for locale, kind, repo in (("es-ES", "Tipo (kafka.*, agent.call)", "Repositorio, rama, incidencia"), ("en-GB", "Kind (kafka.*, agent.call)", "Repository, branch, issue")):
        page = open_("/#hub/events", 1280, locale)
        expect(page.locator("#events-filter")).to_have_attribute("placeholder", kind)
        expect(page.locator("#events-filter")).to_have_attribute("aria-label", kind)
        expect(page.locator("#repos-filter")).to_have_attribute("placeholder", repo)


def test_the_bar_home_and_applications_count_the_same_apps(pages, monkeypatch):
    """One here, one at rest in the app host, one stopped, one on another machine, and one that lives inside another (not one more)."""
    open_, expect, hub = pages
    real = hub.snapshot()
    look = {"health": {"state": "healthy"}, "process": None, "windows": [], "stoppable": False, "launchable": True, "url": "http://127.0.0.1:9",
            "kind": "app", "description": "", "tools": 0, "family": {}}
    rows = [{**look, "id": "here", "name": "Here", "state": "running"}, {**look, "id": "rest", "name": "Rest", "state": "running", "asleep": True},
            {**look, "id": "off", "name": "Off", "state": "down"},
            {**look, "id": "far", "name": "Far", "state": "running", "where": "Spark", "launchable": False},
            {**look, "id": "inside", "name": "Inside", "state": "running", "family": {"absorbed_by": {"id": "here", "module": "inside"}}}]
    monkeypatch.setattr(hub, "snapshot", lambda *a, **k: {**real, "apps": rows})
    monkeypatch.setattr(type(hub), "snapshot", lambda self, *a, **k: {**real, "apps": rows})
    page = open_("/#hub/home", 1280, "es-ES", {"**/api/apps": {**real, "ok": True, "apps": rows}, "**/api/apps?brief=1": {
        "ok": True, "status_stale": False, "faustus": {}, "placement": {}, "apps": [{k: r[k] for k in ("id", "state", "asleep") if k in r} for r in rows[:4]]}})
    expect(page.locator(".ht-counts")).to_have_text("1 en marcha1 en reposo1 parada1 en otra máquina")
    expect(page.locator("#est-hub")).to_contain_text("2 de 4 apps en marcha")
    page.goto(hub.config.url.rstrip("/") + "/#hub/apps")
    expect(page.locator(".hub-seg button").filter(has_text="Todos")).to_have_text("Todos 4")
    expect(page.locator(".hub-seg button").filter(has_text="En marcha")).to_have_text("En marcha 2")
    expect(page.locator(".hub-seg button").filter(has_text="En reposo")).to_have_text("En reposo 1")
