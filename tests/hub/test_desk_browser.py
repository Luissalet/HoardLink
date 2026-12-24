"""The front page in a real browser: things on their shelves, projects by hand, a conversion that lands on its shelf, what is left
with every app stopped, an earlier day, and a phone."""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from urllib.parse import unquote

import pytest

from ._hub_fakes import http, serve, ui_headers, ui_url, wait_for, watch_console
from .test_materials import READER, _slides, family  # noqa: F401 - the fixture

ONE, TWO = "hoard://reader/article/1", "hoard://reader/article/2"
SHIFTS = """() => { window.shifted = 0; new PerformanceObserver(l => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.shifted += e.value; })
  .observe({type: 'layout-shift', buffered: true}); }"""


@pytest.fixture
def desk(family):  # noqa: F811
    api = pytest.importorskip("playwright.sync_api")
    add, new_hub = family
    reader, slides = add("reader", READER), _slides(add)
    today = datetime.now()
    reader.put("article", "1", "Café de montaña", "# Café\n\nCrece mejor en altura.", updated=(today - timedelta(hours=1)).isoformat())
    reader.put("article", "2", "Té verde", "# Té\n\nSe tuesta para que no fermente.", updated=(today - timedelta(days=3)).isoformat())
    hub = new_hub()
    for app in ("reader", "slides"):
        hub.facet("materials").refresh(app)
    server = serve(hub)
    with api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception as error:
            pytest.skip(f"no browser: {error}")

        def visit(width=1280, height=800, context=None, address="/#mesa"):
            context = context or browser.new_context(viewport={"width": width, "height": height}, locale="es-ES", is_mobile=width < 500, has_touch=width < 500)
            page = context.new_page()
            page.add_init_script(f"({SHIFTS})()")
            page.errors = watch_console(page)
            page.goto(ui_url(hub, address))
            return page
        yield visit, hub, reader, slides
        browser.close()
    server.shutdown()
    server.server_close()


def test_a_project_is_made_a_thing_goes_in_and_it_is_still_there_on_a_reload(desk):
    visit, hub, _reader, _slides_app = desk
    page = visit()
    body = page.locator("#tab-desk")
    body.get_by_text("Café de montaña").first.wait_for()
    body.get_by_role("button", name="Nuevo proyecto").click()
    box = page.locator("dialog[open]")
    box.get_by_role("textbox").first.fill("Bebidas")
    box.get_by_role("button", name="Guardar").click()
    body.get_by_text("Bebidas").first.wait_for()
    project = next(p["id"] for p in http(hub.config.url + "/api/desk", headers=ui_headers(hub))[1]["projects"] if p["title"] == "Bebidas")
    assert http(hub.config.url + "/api/desk/place", {"uris": [ONE], "project": project}, ui_headers(hub))[0] == 200
    page.reload()
    page.locator("#tab-desk").get_by_text("Bebidas").first.wait_for()
    page.locator("#tab-desk").get_by_text("Café de montaña").first.wait_for()
    assert not page.errors


def test_the_things_are_filtered_and_seen_by_day_on_a_phone(desk):
    visit, _hub, _reader, _slides_app = desk
    page = visit(390, 844)
    body = page.locator("#tab-desk")
    body.get_by_text("Té verde").first.wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    body.get_by_placeholder("Filtrar").fill("café")
    body.get_by_text("Té verde").first.wait_for(state="detached")
    body.get_by_placeholder("Filtrar").fill("")
    body.get_by_role("button", name="Por día").click()
    body.get_by_text("Hoy", exact=True).first.wait_for()
    assert not page.errors
