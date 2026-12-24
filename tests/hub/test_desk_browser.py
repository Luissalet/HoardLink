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


def test_several_go_to_a_matter_that_is_looked_at_alone_and_corrected(desk):
    visit, hub, _reader, _slides_app = desk
    page = visit()
    body = page.locator("#tab-desk")
    body.get_by_role("button", name="Elegir varias").click()
    for name in ("Café de montaña", "Té verde"):
        body.get_by_label(name, exact=True).check()
    body.get_by_role("button", name="Asunto").click()
    page.locator("dialog[open]").get_by_label("Asunto").select_option("+")
    box = page.locator("dialog[open]").last
    box.get_by_label("Nombre").fill("Infusiones")
    box.get_by_role("button", name="Crear").click()
    chip = body.get_by_role("button", name="Infusiones")
    chip.wait_for()
    matters = lambda: hub.facet("coming_back").matters()  # noqa: E731
    assert set(matters()["matters"][0]["uris"]) == {ONE, TWO}
    chip.click()
    assert chip.get_attribute("aria-pressed") == "true"
    body.get_by_role("button", name="Corregir").click()
    page.locator("dialog[open]").get_by_role("button", name="Cerrar el asunto").click()
    page.get_by_role("button", name="Deshacer").last.wait_for()
    chip.wait_for(state="detached")
    page.get_by_role("button", name="Deshacer").last.click()
    chip.wait_for()
    assert page.errors == []


def test_a_thing_becomes_another_and_is_made_again_when_its_origin_changes(desk):
    visit, hub, reader, slides = desk
    page = visit()
    body = page.locator("#tab-desk")
    body.locator("li", has_text="Té verde").get_by_role("button", name="Más", exact=True).click()
    box = page.locator("dialog[open]")
    box.get_by_text("Se tuesta para que no fermente.").wait_for()                  # how it looks
    box.get_by_text("Convertir en otra cosa").click()
    box.get_by_role("button", name="Convertir", exact=True).first.click()
    box.get_by_role("button", name="Hacerlo", exact=True).click()
    page.get_by_text("Hecho: ").first.wait_for()
    assert len(slides.things) == 1
    reader.put("article", "2", "Té verde", "# Té\n\nSe tuesta en cuanto llega del campo.", updated=datetime.now().isoformat())
    hub.facet("materials").refresh("reader")
    page.reload()
    late = body.get_by_text("cosa se ha quedado atrás")
    late.wait_for()
    late.click()
    body.get_by_role("button", name="Rehacer").click()
    assert wait_for(lambda: len(slides.things) == 2)
    assert page.errors == []


def test_what_is_left_for_tonight_is_seen_taken_out_and_put_back(desk):
    visit, hub, _reader, _slides_app = desk
    kept = {"skipped": False, "queue": [{"id": "m_" + "4" * 12, "title": "Té verde", "ask": "Resumirlo en cinco frases", "ref": {"uri": TWO}, "when": "tonight", "convert": None}]}

    def faustus(method, path, body=None, timeout=30.0):
        if path == "/queue" and method == "POST":
            kept["queue"].append({"id": "m_" + "5" * 12, "title": body["title"], "ask": body["instruction"], "ref": {"uri": body["uri"]}, "when": "tonight", "convert": None})
            return {"ok": True, "mark": kept["queue"][-1]}
        if path.endswith("/remove"):
            kept["queue"] = [m for m in kept["queue"] if m["id"] not in path]
        if path == "/tonight":
            kept["skipped"] = body["action"] == "skip"
        if path == "/plan":
            return {"ok": True, "next": {"skipped": kept["skipped"]}, "running": False, "queue": kept["queue"]}
        return {"ok": True, "enabled": True, "window": {"start": "02:00", "end": "06:00"}, "pieces": [], "questions": [], "not_delivered": [], "suggestion": None}
    hub.facet("night")._json = faustus
    page = visit(address="/#hub/pending_decisions")
    night = page.locator("section", has=page.get_by_role("heading", name="Esta noche"))
    night.get_by_text("Resumirlo en cinco frases").wait_for()
    night.get_by_role("button", name="Quitar").click()
    night.get_by_text("No le has dejado nada.").wait_for()
    page.get_by_role("button", name="Deshacer").last.click()
    night.get_by_text("Resumirlo en cinco frases").wait_for()
    night.get_by_role("button", name="Que descanse esta noche").click()
    night.get_by_text("Esta noche descansa").first.wait_for()
    assert kept["skipped"]
    assert page.errors == []


def test_what_can_be_done_is_looked_through_and_an_order_comes_with_its_thing(desk):
    visit, hub, _reader, slides = desk
    page = visit(address="/#hub/can")
    page.get_by_text("Todo lo que se puede hacer").click()
    rows = page.locator("#tab-can details").last.locator("li")
    rows.first.wait_for()
    rows.filter(has_text="Slides").first.get_by_role("button", name="Ver cómo").click()
    page.locator("#tab-can details .pg-card").first.wait_for()
    page.goto(hub.config.url + "/#orders/new?words=Una%20presentaci%C3%B3n&u=" + "hoard%3A%2F%2Freader%2Farticle%2F1")
    orders = page.locator("#tab-app_orders")
    orders.get_by_text("Café de montaña ×").wait_for()
    orders.get_by_role("button", name="Encargarlo").click()
    assert wait_for(lambda: len(slides.things) == 1, timeout=15)
    assert page.errors == []
