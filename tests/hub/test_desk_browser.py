"""The front page in a real browser: things on their shelves, projects by hand, a conversion that lands on its shelf, what is left
with every app stopped, an earlier day, and a phone."""

from __future__ import annotations

from datetime import datetime, timedelta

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


def cell(page, uri):
    return page.locator(f'.mz-cel[data-uri="{uri}"]')


def test_projects_by_hand_and_a_conversion_on_its_shelf(desk):
    visit, hub, reader, slides = desk
    page, headers = visit(), ui_headers(hub)
    cell(page, ONE).wait_for()
    assert cell(page, TWO).count() == 1 and page.locator(".mz-gh").count() == 2                          # today's and last week's
    http(hub.config.url + "/api/desk/project", {"title": "Bebidas"}, headers)
    project = page.locator(".col-izq button", has_text="Bebidas")
    project.wait_for()
    cell(page, ONE).drag_to(project)
    placed = lambda: http(hub.config.url + "/api/desk", None, headers)[1]["placements"].get(ONE)  # noqa: E731
    assert wait_for(placed)
    cell(page, ONE).locator(".ob").click()
    page.keyboard.press("Control+z")
    assert wait_for(lambda: not placed())
    cell(page, ONE).drag_to(project)
    assert wait_for(placed)

    cell(page, ONE).locator(".ob").click()
    page.locator(".col-der [data-to]", has_text="Presentación").first.click()
    page.locator(".col-der [data-a=go]").click()
    made = page.locator('.mz-cel[data-uri^="hoard://slides/deck/"]')
    made.wait_for()
    assert slides.calls[0][0] == "deck_from_markdown" and "altura" in slides.calls[0][1]["markdown"]
    uri = made.get_attribute("data-uri")
    assert wait_for(lambda: http(hub.config.url + "/api/desk", None, headers)[1]["placements"].get(uri) == placed())   # with what it came from
    made.locator(".ob").click()
    page.locator(".col-der", has_text="Café de montaña").wait_for()                                        # and it says so
    assert not page.errors


def test_it_opens_whole_with_every_app_stopped(desk):
    visit, hub, reader, slides = desk
    first = visit()
    cell(first, ONE).wait_for()
    first.wait_for_function("document.querySelectorAll('.mz-cel .ob.espera').length === 0")
    first.wait_for_timeout(900)                                                                             # what it keeps is written a moment later
    reader.down()
    slides.down()
    again = visit(context=first.context)
    cell(again, TWO).wait_for()
    again.wait_for_function("document.querySelectorAll('.mz-cel .ob.espera').length === 0")
    assert again.evaluate("document.querySelector('.mz-cel .p').shadowRoot?.childElementCount") > 0         # its picture, not an icon
    again.wait_for_timeout(600)
    assert again.evaluate("window.shifted") < 0.02                                                           # nothing comes in late to push the rest
    again.keyboard.press("Control+k")
    again.locator(".h-paleta input").wait_for()


def test_an_earlier_day_and_back(desk):
    visit, hub, reader, _slides_app = desk
    day = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d")
    page = visit(address="/#mesa?d=" + day)
    page.locator(".mz-antes:not([hidden])").wait_for()
    cell(page, TWO).wait_for()
    assert cell(page, ONE).count() == 0                                                                      # it is from today
    page.locator(".mz-antes").get_by_role("button", name="Volver a hoy").click()
    cell(page, ONE).wait_for()
    page.keyboard.press("/")
    page.keyboard.type("verde")
    page.wait_for_function("document.querySelectorAll('.mz-cel').length === 1")
    assert not page.errors


def test_on_a_phone(desk):
    visit, *_ = desk
    page = visit(390, 844)
    cell(page, ONE).wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    cell(page, ONE).locator(".ob").tap()
    sheet = page.locator(".col-der.sube")
    sheet.wait_for()
    assert "Café de montaña" in sheet.inner_text()
    small = page.evaluate("""() => [...document.querySelectorAll('#nav-m a, #nav-m button, .mz-herr button, .asa button')].filter(n => n.offsetParent)
      .map(n => [n.textContent.trim() || n.getAttribute('aria-label'), n.getBoundingClientRect()]).filter(([, r]) => r.height < 36).map(([t]) => t)""")
    assert not small and not page.errors
