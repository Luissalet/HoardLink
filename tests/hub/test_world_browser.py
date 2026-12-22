"""Choosing somebody of the world, and the notice of what has been left behind, in a real browser with a real Hub behind."""

from __future__ import annotations

import os
import urllib.error
import urllib.request

import pytest

pytest.importorskip("playwright")
from hoard_link import fam_gestures                                               # noqa: E402
from hoard_link.hub import tools                                                  # noqa: E402

from ._hub_fakes import serve, ui_headers                                         # noqa: E402
from .test_materials import family  # noqa: E402,F401
from .test_world import BOOK, SCAR, START, STUDIO, VOICES, Book, _maker           # noqa: E402

PAGE = """<!doctype html><html lang="es" data-hoard-app="studio"><head><meta name="viewport" content="width=device-width"><link rel="stylesheet" href="/api/family/theme.css"></head>
<body class="h"><div style="max-width:760px;margin:24px auto"><hoard-made-from uri="hoard://studio/portrait/1"></hoard-made-from><hr>
<hoard-made-from id="stranger" uri="hoard://studio/portrait/99"></hoard-made-from><hoard-world uri="hoard://book/character/1"></hoard-world></div>
<script type="module" src="/api/family/gestures.js"></script><script type="module" src="/api/family/world.js"></script></body></html>"""


@pytest.fixture
def page():
    from playwright.sync_api import Error, sync_playwright
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Error as exc:
            pytest.skip(f"no browser: {str(exc)[:80]}")
        shown = browser.new_page(viewport={"width": 1100, "height": 760}, locale="es-ES")
        shown.problems = []
        shown.on("pageerror", lambda e: shown.problems.append(str(e)))
        yield shown
        browser.close()


def _through(page, hub):
    """The page's app: its files, and its way to the Hub."""
    headers = ui_headers(hub)

    def answer(route):
        path = route.request.url.split("demo.test", 1)[1]
        if path == "/":
            return route.fulfill(content_type="text/html", body=PAGE)
        if path == fam_gestures.INFO_PATH:
            return route.fulfill(json=fam_gestures.describe({}, "studio", "Studio's Hoard"))
        if packed := fam_gestures.serve_file(path.split("?")[0]):
            return route.fulfill(content_type=packed[1], body=packed[0])
        target = path.removeprefix(fam_gestures.HUB_PATH)
        allowed = fam_gestures.POST_ALLOWED if route.request.method == "POST" else fam_gestures.GET_ALLOWED
        if not allowed.fullmatch(target.split("?")[0]):
            return route.fulfill(status=404, json={"ok": False})
        request = urllib.request.Request(hub.config.url + target, data=route.request.post_data_buffer, method=route.request.method, headers={**headers, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=8) as got:
                return route.fulfill(status=got.status, content_type=got.headers["Content-Type"], body=got.read())
        except urllib.error.HTTPError as exc:
            return route.fulfill(status=exc.code, content_type="application/json", body=exc.read())
        except OSError:                                                   # the Hub closed at the end of the test
            return route.abort()
    page.route("http://demo.test/**", answer)
    page.goto("http://demo.test/")
    page.wait_for_function("window.hoardWorld")


def _shot(page, name):
    if os.environ.get("WORLD_SHOTS"):
        page.screenshot(path=os.path.join(os.environ["WORLD_SHOTS"], name + ".jpg"), type="jpeg", quality=70)


def test_choose_somebody_and_make_again_what_was_left_behind(family, tmp_path, page):  # noqa: F811
    from playwright.sync_api import expect
    add, new_hub = family
    book = Book("book", tmp_path / "apps" / "book", BOOK)
    studio = _maker(add, "studio", STUDIO, "draw", "portrait")
    _maker(add, "voices", VOICES, "cast", "voice")
    book.say("1", "Nerea Vidal", [START])
    book.say("2", "Teo Ansúrez", [{**START, "set": {"look": {"Barba": "de una semana"}, "voice": {"Voz": "ronca"}}}, SCAR])
    book.say("9", "Brújula", [{**START, "set": {"look": {"Material": "latón"}}}, {**SCAR, "set": {"look": {"Estado": "partida en dos"}}}], kind="card")
    hub = new_hub()
    hub.facet("materials").refresh_all()
    tools.call(hub, "hub_convert", {"uri": "hoard://book/character/1", "to": "image"})
    book.say("1", "Nerea Vidal", [START, SCAR])
    hub.facet("materials").refresh_all()
    server = serve(hub)
    try:
        _through(page, hub)
        notice = page.locator("hoard-made-from").first
        notice.get_by_text("La cicatriz es posterior (capítulo 3)").wait_for()
        assert page.locator("#stranger").get_attribute("data-empty") is not None and page.locator("#stranger").bounding_box()["height"] < 2
        whole = page.locator("hoard-world")
        whole.get_by_role("button", name="Voices: voz").wait_for()
        _shot(page, "aviso")
        # In a side panel the buttons go under the text, however wide the window is
        below = """() => { const host = document.querySelector('hoard-world'); const row = [...host.shadowRoot.querySelectorAll('.obra')].find((r) => r.querySelector('.actos button'));
            const ask = () => row.querySelector('.actos').getBoundingClientRect().top >= row.children[1].getBoundingClientRect().bottom;
            host.style.cssText = 'display:block;width:700px'; const wide = ask(); host.style.width = '320px'; const narrow = ask(); host.style.cssText = ''; return [wide, narrow]; }"""
        assert page.evaluate(below) == [False, True]
        notice.get_by_role("button", name="Rehacer").click()
        notice.get_by_text("Hay una versión nueva").wait_for()
        page.wait_for_function("document.querySelector('hoard-made-from').shadowRoot.querySelector('hoard-compare')?.result")
        assert notice.locator("hoard-compare").bounding_box()["height"] > 60
        _shot(page, "oferta")
        notice.get_by_role("button", name="Conservar la nueva").click()
        notice.get_by_text("Se conservó otra más nueva").wait_for()
        assert tools.call(hub, "hub_world", {"made": "hoard://studio/portrait/2"})["state"] == "ok"
        assert "Cicatriz" in studio.things[("portrait", "2")]["body"]

        # choosing: words, a moment, and the card as it is then
        page.evaluate("() => { window.found = null; hoardWorld.pick({ reads: ['look'] }).then((v) => { window.found = v; }); }")
        window = page.get_by_role("dialog")
        window.get_by_role("searchbox").fill("teo")
        window.get_by_text("en la ceja izquierda").wait_for()
        expect(window.locator("[role=option]")).to_have_count(1)
        _shot(page, "elegir")
        window.get_by_role("combobox").select_option("start")
        window.get_by_text("en la ceja izquierda").wait_for(state="detached")
        window.get_by_role("button", name="Elegir").click()
        page.wait_for_function("window.found")
        found = page.evaluate("window.found")
        assert found["uri"] == "hoard://book/character/2#at:start" and found["prompt"] == "Barba: de una semana" and found["at"]["id"] == "start"
        # an object, from the same window: its own list and its own traits
        page.evaluate("() => { window.found = null; hoardWorld.pick({ type: 'character,place,item', reads: { character: ['look'], item: ['look'] } }).then((v) => { window.found = v; }); }")
        expect(window.locator("[role=option]")).to_have_count(2)
        window.get_by_role("button", name="Lugares").click()
        window.get_by_text("Aún no hay lugares").wait_for()
        assert window.get_by_role("button", name="Elegir").is_disabled()
        window.get_by_role("button", name="Objetos").click()
        window.get_by_text("partida en dos").wait_for()
        _shot(page, "elegir-objeto")
        window.get_by_role("button", name="Elegir").click()
        page.wait_for_function("window.found")
        found = page.evaluate("window.found")
        assert (found["kind"], found["uri"], found["prompt"], found["card"]["name"]) == ("item", "hoard://book/card/9", "Material: latón. Estado: partida en dos", "Brújula")
        # their app is closed by now: what is known of them is enough
        book.down()
        page.evaluate("() => { window.found = null; hoardWorld.pick({ reads: ['look'] }).then((v) => { window.found = v; }); }")
        window.get_by_role("searchbox").fill("teo")
        window.get_by_text("de una semana").wait_for()
        expect(window.locator("[role=option]")).to_have_count(1)
        window.get_by_role("combobox").select_option("start")
        window.get_by_text("en la ceja izquierda").wait_for(state="detached")
        window.get_by_role("button", name="Elegir").click()
        page.wait_for_function("window.found")
        found = page.evaluate("window.found")
        assert found["card"]["name"] == "Teo Ansúrez" and found["card"]["traits"]["look"]["values"] == {"Barba": "de una semana"} and found["prompt"] == "Barba: de una semana"
        page.set_viewport_size({"width": 390, "height": 844})
        page.evaluate("() => { hoardWorld.pick(); }")
        window.get_by_text("negro, largo").wait_for()
        assert page.evaluate("document.documentElement.scrollWidth") <= 390
        _shot(page, "elegir-movil")
        assert page.problems == []
    finally:
        server.shutdown()
        book.down()
