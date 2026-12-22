"""The capture door in a browser: a phone that loses its connection, what other apps share with it, and the Hub's own page."""
from __future__ import annotations

import threading

import pytest

pytest.importorskip("playwright")
from hoard_link.hub.server import make_server                                    # noqa: E402

from ..commons.line import Line                                                  # noqa: E402
from ._hub_fakes import ui_url, wait_for                                         # noqa: E402
from .test_capture import _args, _photo, bank, house                             # noqa: E402,F401
from .test_materials import family                                               # noqa: E402,F401

URL = next(iter(bank.PAGES))


@pytest.fixture
def browser():
    from playwright.sync_api import Error, sync_playwright
    with sync_playwright() as pw:
        try:
            made = pw.chromium.launch()
        except Error as exc:
            pytest.skip(f"no browser: {str(exc)[:80]}")
        yield made
        made.close()


@pytest.fixture
def line(house):  # noqa: F811
    hub, facet = house
    server = make_server(hub, port=0)                                             # the Hub believes it is at the port of the line
    threading.Thread(target=lambda: server.serve_forever(poll_interval=0.05), daemon=True).start()
    out = Line(server.server_port, hub.config.port)
    out.hub, out.facet = hub, facet
    yield out
    out.sock.close()
    server.shutdown()


def test_what_a_phone_keeps_without_a_connection_goes_up_once(line, browser, tmp_path):
    hub, facet = line.hub, line.facet
    page = browser.new_page(viewport={"width": 390, "height": 844}, locale="es-ES", has_touch=True, is_mobile=True)
    page.add_init_script("localStorage.setItem('hub.offline', '1')")
    page.goto(ui_url(hub))
    page.wait_for_selector("[data-hub-capture]")
    page.goto(hub.config.url + "/capture")
    page.wait_for_function("navigator.serviceWorker.controller", timeout=60000)
    page.reload()
    page.wait_for_selector("text=Todo está en su sitio")
    line.up = False
    page.fill(".cap-escribe", "pedir cita al dentista el jueves")
    page.click(".cap-manda")
    page.wait_for_selector("[data-q] >> text=Sube al volver la conexión")
    page.set_input_files("[data-f=file]", _photo(tmp_path, facet, "IMG_77.jpg"))
    page.wait_for_selector("[data-q] >> text=IMG_77.jpg")
    # What the phone's Share does: it opens the page with a form.
    page.evaluate("""(url) => { const f = document.createElement('form'); f.method = 'post'; f.action = '/capture/share'; f.enctype = 'multipart/form-data';
        for (const [n, v] of [['title', 'Faros'], ['text', url]]) { const i = document.createElement('input'); i.name = n; i.value = v; f.append(i); }
        document.body.append(f); f.submit(); }""", URL)
    page.wait_for_url("**/capture?saved=1")
    page.wait_for_selector("[data-q] >> text=Faros")
    page.reload()
    page.wait_for_selector("[data-q] >> text=Faros")
    assert page.locator("[data-q]").count() == 3 and facet.list()["entries"] == []
    line.up = True
    page.evaluate("hoardOffline.flush()")
    page.wait_for_function("!document.querySelector('[data-q]') && document.querySelectorAll('.cap-f[data-id]').length === 3")
    page.reload()
    page.wait_for_function("window.hoardOffline")
    page.evaluate("hoardOffline.flush()")
    facet._wait([e["id"] for e in facet.list()["entries"]], ("reading",), 30)
    got = {e["title"]: e for e in facet.list()["entries"]}
    assert len(got) == 3 and {e["source"] for e in got.values()} >= {"share"} and got["Faros"]["places"][0]["to"] == "links/link"
    page.close()


def test_what_is_dropped_on_the_hub_says_where_it_goes_and_one_touch_takes_it(line, browser):
    hub, facet = line.hub, line.facet
    page = browser.new_page(viewport={"width": 1280, "height": 800}, locale="es-ES")
    broken = []
    page.on("pageerror", lambda e: broken.append(str(e)))
    page.goto(ui_url(hub))
    page.wait_for_selector("[data-hub-capture]")
    page.wait_for_function("window.HubCapture")
    page.evaluate("""(url) => { const d = new DataTransfer(); d.setData('text/uri-list', url); d.setData('text/plain', url);
        document.body.dispatchEvent(new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer: d})); }""", URL)
    page.click(".cap-f[aria-current] >> text=Guardar en Links")
    assert wait_for(lambda: _args(facet, "links", "save_link") == [{"url": URL}])
    page.wait_for_function("!document.querySelector('.cap-panel')")                               # it came for one thing: it goes when it is done
    page.click("[data-hub-capture]")
    page.wait_for_selector("text=Todo está en su sitio")
    page.fill(".cap-escribe", "azul petróleo")
    page.press(".cap-escribe", "Enter")
    page.wait_for_selector(".cap-f[aria-current] small >> text=azul petróleo")                      # it is not clear: it asks
    page.focus(".cap-f[aria-current]")
    page.keyboard.press("x")
    page.wait_for_selector("text=Descartado")
    page.click("[data-tab=placed]")
    page.click(".cap-f >> text=Deshacer")
    page.wait_for_selector("[data-tab=waiting][aria-selected=true]")
    assert [e["type"] for e in facet.list()["entries"]] == ["link/url"] and broken == []
    page.close()


def test_a_loose_piece_of_the_tray_shows_its_place_and_a_touch_takes_it(line, browser):
    hub, facet = line.hub, line.facet
    page = browser.new_page(viewport={"width": 1280, "height": 800}, locale="es-ES")
    page.goto(ui_url(hub))
    page.wait_for_function("window.hoardGestures")
    page.evaluate("(url) => hoardGestures.tray.add([{url, title: 'Faros', type: 'link/url'}])", URL)
    page.hover(".bandeja")                                                          # it stays open while the pointer is on it
    page.click(".bandeja .pz .va")
    assert wait_for(lambda: _args(facet, "links", "save_link") == [{"url": URL}])
    assert wait_for(lambda: hub.facet("tray").items()["items"][0].get("uri") == "hoard://links/link/1")      # it is the thing now
    page.wait_for_selector("text=Faros: Links")
    page.close()
