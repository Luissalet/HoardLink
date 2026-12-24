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
    expect(page.locator("#btn-lang")).to_be_visible()
    nameless = page.evaluate("""() => [...document.querySelectorAll('header button, header a')].filter(e => e.offsetParent
        && !(e.innerText.trim() || e.getAttribute('aria-label'))).map(e => e.outerHTML.slice(0, 160))""")
    assert nameless == []


def test_the_last_day_counts_what_every_app_published(pages):
    open_, expect, hub = pages
    for kind, times in (("things.changed", 2), ("digest.item", 3), ("hub.app.started", 4), ("hub.disk.low", 1)):
        for _ in range(times):
            hub.events.emit(kind, source="hub", data={})
    for locale, counted in (("es-ES", "eventos"), ("en-GB", "events")):
        card = open_("/#hub/home", 1280, locale).locator(".ht-activity")
        expect(card).to_contain_text(counted)
        expect(card).to_contain_text("hub.app.started ×4")


def test_the_filters_of_events_and_repositories_are_in_the_persons_language(pages):
    open_, expect, _hub = pages
    for locale, kind, repo in (("es-ES", "Tipo (kafka.*, agent.call)", "Repositorio, rama, incidencia"), ("en-GB", "Kind (kafka.*, agent.call)", "Repository, branch, issue")):
        page = open_("/#hub/events", 1280, locale)
        expect(page.locator("#events-filter")).to_have_attribute("placeholder", kind)
        expect(page.locator("#events-filter")).to_have_attribute("aria-label", kind)
        expect(page.locator("#repos-filter")).to_have_attribute("placeholder", repo)


def test_what_runs_on_its_own_is_told_in_words(pages):
    """The rules and jobs the Hub brings: their name, what they do and their days, without codes and in one language."""
    open_, expect, hub = pages
    hub.rules.add({"id": "rule-backup-on-stop", "name": "Backup when an app stops", "when": {"type": "hub.app.stopped"}, "note": "A consistent copy.",
                   "then": [{"kind": "event", "type": "digest.item", "data": {}}]})
    hub.rules.add({"name": "La mía", "when": {"type": "hub.app.stopped"}, "note": "Escrita por mí", "then": [{"kind": "hub", "tool": "hub_notify", "args": {}}]})
    hub.jobs.add({"name": "Morning digest event", "at": "08:00", "days": ["weekdays"], "then": [{"kind": "event", "type": "digest.item", "data": {}}]})
    page = open_("/#hub/rules", 1280, "es-ES")
    rules = page.locator("#rules-list")
    for words in ("Copia de seguridad al cerrar una app", "Llevarlo al resumen", "La mía", "Escrita por mí", "Avisarme"):
        expect(rules).to_contain_text(words)
    expect(rules.locator(".hint")).to_have_count(1)
    page.goto(hub.config.url.rstrip("/") + "/#hub/jobs")
    expect(page.locator("#jobs-list")).to_contain_text("Aviso del resumen de la mañana")
    expect(page.locator("#jobs-list")).to_contain_text("a las 08:00 de lunes a viernes")
    page = open_("/#hub/jobs", 1280, "en-GB")
    expect(page.locator("#jobs-list")).to_contain_text("at 08:00 Monday to Friday")


def test_home_counts_the_apps_by_where_they_are(pages, monkeypatch):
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
    expect(page.locator(".ht-counts")).to_have_text("1 en marcha1 paradas1 en otra máquina")
