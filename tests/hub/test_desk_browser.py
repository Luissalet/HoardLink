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


def test_a_thing_is_reached_and_moved_and_put_back_with_the_keyboard_alone(desk):
    visit, hub, *_ = desk
    hub.facet("desk").project({"title": "Bebidas"})
    page = visit()
    cell(page, ONE).wait_for()
    for _press in range(80):
        page.keyboard.press("Tab")
        if page.evaluate("document.activeElement.classList.contains('mz-grid')"):
            break
    page.locator(".hub-skip").focus()
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.classList.contains('mz-grid')")                              # and straight to them
    chosen = page.locator('.mz-cel[aria-selected="true"]')
    page.keyboard.press("ArrowDown")
    uri = chosen.get_attribute("data-uri")
    placed = lambda: hub.facet("desk").desk()["placements"].get(uri)
    page.keyboard.press("l")
    page.locator(".mz-menu input").wait_for()
    page.keyboard.type("beb")
    page.keyboard.press("Enter")
    assert wait_for(placed, 5) and page.locator(".mz-menu").count() == 0
    page.wait_for_function("document.activeElement.closest('.mz-grid')")                                     # still on the table
    page.keyboard.press("Control+z")
    assert wait_for(lambda: placed() is None, 5)
    page.keyboard.press("Escape")
    assert chosen.count() == 0 and not page.errors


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
    page.locator('.col-der [data-m="x"]').tap()
    page.locator('.mz-herr [data-t="filter"]').tap()                                                            # the time bar comes when it is asked for, and goes with the day
    page.locator(".mz-menu").get_by_role("menuitem", name="Ver otro día").tap()
    bar = page.locator(".mz-tiempo")
    bar.wait_for()
    bar.locator(".pista").tap(position={"x": 20, "y": 10})
    page.locator(".mz-antes:not([hidden])").wait_for()
    bar.get_by_role("button", name="Volver a hoy").tap()
    bar.wait_for(state="hidden")
    assert not page.errors


def test_what_opens_stays_in_the_window_and_a_mode_shows_what_it_says(desk):
    visit, hub, *_ = desk
    page = visit(1280, 720)
    cell(page, ONE).locator(".ob").click()
    page.keyboard.press("l")
    menu = page.locator(".mz-menu")
    menu.wait_for()
    assert page.evaluate("(r => r.top >= 0 && r.bottom <= innerHeight)(document.querySelector('.mz-menu').getBoundingClientRect())")
    page.keyboard.press("Escape")
    page.wait_for_function("!!window.customElements.get('hoard-place')")
    page.wait_for_timeout(400)
    assert page.evaluate("[...document.querySelectorAll('.insp .sec')].filter(n => n.offsetHeight && !n.innerText.trim()).length") == 0      # no section with nothing in it
    page.keyboard.press("Escape")
    page.locator('.mz-herr [data-t="modes"]').click()
    dialog = page.locator("dialog.md-dialog[open]")
    dialog.wait_for()
    assert page.title() == "Mesa · Hoard Hub"                                                                    # with the older screens loaded behind it
    assert dialog.locator("input[type=checkbox]:not(:checked)").count() == 0                                    # with no list everything is shown, and it says so
    save, close = dialog.get_by_role("button", name="Guardar"), dialog.get_by_role("button", name="Cerrar")
    colour = "n => getComputedStyle(n).backgroundColor"
    assert save.evaluate(colour) != close.evaluate(colour)
    dialog.get_by_label("Barra del tiempo").uncheck()
    save.click()
    page.locator(".mz-tiempo").wait_for(state="hidden")
    assert hub.facet("modes").mode("todo")["home"]["blocks"] and "time" not in hub.facet("modes").mode("todo")["home"]["blocks"]
    dialog.get_by_label("Barra del tiempo").check()
    save.click()
    page.locator(".mz-tiempo").wait_for()
    assert hub.facet("modes").mode("todo")["home"]["blocks"] == [] and not page.errors


def test_a_shelf_is_filled_before_anything_is_piled_and_what_a_robot_gathers_goes_last(desk):
    visit, hub, reader, _slides_app = desk
    now = datetime.now()
    for i in range(30):
        reader.put("article", f"a{i}", f"Ficha {i}", f"# Ficha {i}\n\nTexto.", updated=(now - timedelta(minutes=5 + i)).isoformat())
    for i in range(4):
        reader.put("article", f"r{i}", f"https://site.example/post/{i}", "Leído.", updated=(now - timedelta(minutes=1 + i)).isoformat())
    hub.facet("materials").refresh("reader")
    page = visit(1440, 900)
    cell(page, ONE.replace("/1", "/a0")).wait_for()
    first = page.evaluate("""() => { const heads = [...document.querySelectorAll('.mz-gh')].map(n => [n.innerText, n.getBoundingClientRect().top]).sort((a, b) => a[1] - b[1]);
      const end = heads[1] ? heads[1][1] : 1e9; return [heads.map(h => h[0].split('\\n')[0].trim()), [...document.querySelectorAll('.mz-cel')].filter(n => n.getBoundingClientRect().top < end).map(n => n.dataset.uri || 'pile: ' + n.innerText)]; }""")
    loose, piles = [u for u in first[1] if u.startswith("hoard:")], [u for u in first[1] if u.startswith("pile:")]
    assert first[0][0] == "Hoy" and first[0][-1] == "Recogido por los agentes" and len(loose) >= 3 and not any("/r" in u.rsplit("/", 1)[1] for u in loose)
    assert len(piles) == 1 and "más de" in piles[0] and not page.errors
    page.locator(".mz-cel[data-pile]").first.click()                                                      # a pile opens into its things
    page.wait_for_function("document.querySelectorAll('.mz-cel[data-uri]').length > 6 && !document.querySelector('.mz-cel[data-pile]')")
    assert not page.errors


def test_a_view_with_nothing_goes_with_the_records_a_wide_table_shows_whole_columns_and_six_projects_stand(desk):
    visit, hub, reader, _slides_app = desk
    http(hub.config.url + "/api/desk/project", {"title": "QA de antes"}, ui_headers(hub))
    for n in range(8):
        http(hub.config.url + "/api/desk/project", {"title": f"Cuaderno {n}"}, ui_headers(hub))

    def answer(route):
        body = {"ok": True, "title": "Precios", "type": "table"}
        body["blocks"] = [{"as": "table", "columns": [f"Columna larga {i}" for i in range(9)], "rows": [[f"un texto que ocupa {i}" for i in range(9)] for _ in range(6)], "total": 6}]
        route.fulfill(json=body)
    for n, title in enumerate(("Orden 4 - Una torre", "zz-prueba de color", "Cuaderno de mar")):
        reader.put("article", f"p{n}", f"Hoja {n}", "x", updated=(datetime.now() - timedelta(days=9)).isoformat(), project={"title": title})
    hub.facet("materials").refresh("reader", full=True)
    fresh = visit(address="/").context.browser.new_context(viewport={"width": 1440, "height": 900}, locale="es-ES", service_workers="block")   # it keeps no view of before
    fresh.route("**/api/things/preview?*", answer)
    page = visit(context=fresh)
    table = cell(page, ONE).locator("table")
    table.wait_for()
    page.wait_for_timeout(500)
    ends = table.evaluate("t => { const box = t.closest('.pq').getBoundingClientRect().right; return [...t.rows[0].cells].filter(c => c.offsetWidth).map(c => c.getBoundingClientRect().right - box); }")
    assert 1 <= len(ends) < 9 and max(ends) <= 1.5                                       # fewer, and none cut by the edge
    names = lambda: page.locator(".col-izq button", has_text="Cuaderno").count()  # noqa: E731
    order, apart = page.locator(".col-izq button", has_text="Orden 4"), page.locator('.col-izq [data-s="errands"]')
    assert names() == 6 and page.locator(".col-izq button", has_text="QA de antes").count() == order.count() == 0 and "2" in apart.inner_text()
    apart.click()
    order.wait_for()
    page.locator('.col-izq [data-s="projects"]').click()
    assert names() == 9 and page.locator(".col-izq button", has_text="QA de antes").count() == 1 and not page.errors


def test_one_suggestion_at_a_time(desk):
    visit, *_ = desk
    page = visit(1440, 900)
    cell(page, ONE).wait_for()
    page.evaluate("""() => { const put = (at, h) => { document.querySelector(at).innerHTML = h; }, line = c => `<div class="mz-idea ${c}"><p>x</p></div>`;
      if (!document.querySelector('.mz-junta')) document.querySelector('.mz-noche').insertAdjacentHTML('afterend', '<div class="mz-junta"></div>');
      put('.mz-vuelta', line('')); put('.mz-noche', line('') + line('sug')); put('.mz-junta', line('')); put('.mz-nuevo', line('')); }""")
    seen = lambda: page.evaluate("[...document.querySelectorAll('.mz-lz .mz-idea')].filter(n => n.offsetHeight).map(n => n.parentNode.className + (n.classList.contains('sug') ? ' idea' : ''))")  # noqa: E731
    asks = "mz-noche"                                                                                            # a question or what could not be delivered is no suggestion: it stays
    for left in ("mz-vuelta", "mz-noche idea", "mz-junta", "mz-nuevo"):
        assert sorted(seen()) == sorted([left, asks])
        page.evaluate("s => document.querySelector(s).remove()", ".mz-noche .sug" if left.endswith("idea") else f".{left} .mz-idea")


def test_the_bar_of_a_phone_is_the_same_on_every_page(desk):
    visit, *_ = desk
    page = visit(390, 844)
    page.locator("#sphere-slot button").first.click()                                   # before what draws it for good is there
    page.locator('.sphere-menu [data-sphere="personal"]').click()
    look = """() => { const seen = n => n && n.getBoundingClientRect().width > 0 && getComputedStyle(n).visibility !== 'hidden', box = s => { const n = [...document.querySelectorAll('#bar ' + s)].find(seen); return n ? [Math.round(n.getBoundingClientRect().left), Math.round(n.getBoundingClientRect().right)] : null; };
      return {name: box('h1'), sphere: box('.sphere-chip'), mode: box('.md-current'), search: box('#m-search'), wide: document.documentElement.scrollWidth}; }"""
    first = page.evaluate(look)
    assert first["name"] and first["sphere"] and not first["mode"] and first["name"][1] <= first["sphere"][0] and first["wide"] <= 390
    for route in ("#map", "#hub/today", "#hub/pending_decisions", "#hub/changes", "#hub/apps", "#hub/shortcuts", "#hub/home"):
        page.goto(page.url.split("#")[0] + route)
        page.wait_for_timeout(700)
        now = page.evaluate(look)
        assert (now["sphere"], now["search"], now["mode"]) == (first["sphere"], first["search"], None) and now["name"] and now["name"][1] <= now["sphere"][0], (route, now)
    page.locator("#m-more").click()
    page.get_by_role("menuitem", name="Modo").click()
    page.get_by_role("menuitem", name="Escribir").wait_for()


def test_an_app_that_hangs_does_not_stop_the_desk_and_enter_waits_for_the_answer(desk):
    visit, hub, reader, _ = desk
    for n in range(3, 15):
        reader.put("article", str(n), f"Artículo {n}", "x", updated=datetime.now().isoformat())
    hub.facet("materials").refresh("reader")
    page = visit(address="/")
    page.context.route("**/api/things/preview?*", lambda route: None)                       # nobody ever answers
    page.goto(ui_url(hub, "/#mesa"))
    page.wait_for_selector(".mz-cel")
    page.wait_for_timeout(600)
    sent = []
    page.on("request", lambda q: sent.append(f"{q.url} {q.post_data or ''}") if "/preview?" not in q.url else None)
    found = {"ok": True, "q": "café de montaña", "meaning": "off", "named": True, "things": [{"uri": ONE, "app": "reader", "kind": "article", "type": "text", "title": "Café de montaña", "score": 1}]}
    page.context.route("**/api/find", lambda route: (time.sleep(0.25), route.fulfill(json=found)) if route.request.method == "POST" else route.continue_())
    page.keyboard.press("Control+k")
    page.keyboard.type("café de montaña")
    page.keyboard.press("Enter")                                                            # before there is any answer
    wait_for(lambda: page.wait_for_timeout(50) or any("article/1" in unquote(q) for q in sent if "/api/find" not in q), timeout=6)
    assert not any("/api/capture/add" in q for q in sent)
