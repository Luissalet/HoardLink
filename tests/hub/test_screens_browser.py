"""«Pantallas» in a real browser over a simulated desk: put things on a monitor by dragging and by choosing, a mode with
its own scene, undo, the settings, the phone. Every action is checked against where the windows are."""

from __future__ import annotations

import os
import threading
import time

import pytest

from hoard_link.hub.screens import ScreensFacet
from hoard_link.hub.screens_layer import SimLayer
from hoard_link.hub.server import make_server

from ._hub_fakes import ui_url
from .test_screens import desk, hub  # noqa: F401

sync_api = pytest.importorskip("playwright.sync_api")
SHOTS = os.environ.get("HUB_SCREENS_SHOTS")


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except sync_api.Error:
            try:
                b = p.chromium.launch(channel="chrome", args=["--no-sandbox"])
            except sync_api.Error as exc:
                pytest.skip(f"no Chromium: {exc}")
        yield b
        b.close()


@pytest.fixture
def desk_page(hub, browser):  # noqa: F811
    layer = SimLayer(desk())
    f = ScreensFacet(hub, layer=layer)
    hub.facets = [f if x.id == "screens" else x for x in hub.facets]
    hub._facets_by_id["screens"] = f
    f._see()
    off = hub.events.subscribe(f._on_event)
    server = make_server(hub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    pages = []

    def open_(width=1440, height=900, lang="es"):
        page = browser.new_page(viewport={"width": width, "height": height})
        page.errors = []
        page.on("pageerror", lambda e: page.errors.append(str(e)))
        page.add_init_script(f"localStorage.setItem('hub.lang', '{lang}')")
        page.goto(ui_url(hub))
        page.evaluate("location.hash = 'hub/screens'")
        page.wait_for_selector(".pt-mon", timeout=20000)
        pages.append(page)
        return page

    yield open_, f, layer
    for page in pages:
        assert page.errors == []
        page.close()
    off()
    f.close()
    server.shutdown()
    server.server_close()


def until(check, seconds=8.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(.05)
    return bool(check())


def scene(f, mode="todo"):
    return {m: [(i["what"], i["as"], i["area"]) for i in items] for m, items in (f._state["scenes"].get(mode) or {}).items()}


def test_put_things_on_the_monitors_and_take_them_back(desk_page):
    open_, f, layer = desk_page
    page = open_()
    assert page.locator(".pt-mon").count() == 6 and page.locator(".pt-mon", has_text="principal").inner_text().startswith("Libre")
    # drag a view to the upright monitor, and an app to the right edge of another one
    page.drag_and_drop(".pt-cosa:has-text('El día')", "[data-pt='mon-m1']")
    assert until(lambda: scene(f) == {"m1": [("dia", "ambient", "full")]})
    target = page.locator("[data-pt='mon-m5']").bounding_box()
    page.drag_and_drop(".pt-cosa:has-text(\"Kafka's Hoard\")", "[data-pt='mon-m5']", target_position={"x": target["width"] - 8, "y": target["height"] / 2})
    assert until(lambda: any(w.rect == (2880, 0, 960, 1032) for w in layer.windows()))
    # the miniature is the view itself
    page.wait_for_function("document.querySelector('[data-pt=mon-m1] iframe')?.contentDocument?.documentElement.dataset.ready === '1'")
    # choose a monitor with the keys, a thing with the mouse
    page.locator("[data-pt='mon-m5']").focus()
    page.keyboard.press("ArrowUp")
    assert page.evaluate("document.activeElement.dataset.pt") == "mon-m4"
    page.click(".pt-cosa:has-text(\"Vulcan's Hoard\")")
    assert until(lambda: scene(f).get("m4") == [("app:vulcan", "window", "full")] and any(w.rect == (1920, -1080, 1920, 1032) for w in layer.windows()))
    page.click(".pt-partes button[aria-label='Mitad izquierda']")
    assert until(lambda: any(w.rect == (1920, -1080, 960, 1032) for w in layer.windows()))
    # one monitor on another: they swap, and a half turns with the shape
    page.drag_and_drop("[data-pt='mon-m1']", "[data-pt='mon-m4']")
    assert until(lambda: scene(f)["m1"] == [("app:vulcan", "window", "top")] and scene(f)["m4"] == [("dia", "ambient", "full")])
    page.click(".pt-herr >> text=Deshacer")
    assert until(lambda: scene(f)["m1"] == [("dia", "ambient", "full")] and scene(f)["m4"] == [("app:vulcan", "window", "left")])
    page.click("[data-pt='mon-m4']")
    page.click(".pt-ficha >> text=Quitar")
    assert until(lambda: "m4" not in scene(f))
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, "pantallas.png"))


def test_a_mode_has_its_own_and_can_go_back_to_the_usual(desk_page):
    open_, f, layer = desk_page
    f.save({"mode": "todo", "monitors": {"m1": ["dia"], "m2": ["mapa"]}, "wait": True})
    page = open_()
    page.click(".pt .hub-seg >> text=Escribir")
    page.click("[data-pt='mon-m2']")
    assert "Lo mismo que sin modo" in page.inner_text(".pt-ficha")
    page.click(".pt-cosa:has-text('Apagada')")
    assert until(lambda: scene(f, "escribir") == {"m2": [("negro", "ambient", "full")]}) and scene(f)["m2"] == [("mapa", "ambient", "full")]
    page.click(".pt-pie >> text=Como sin modo")
    assert until(lambda: scene(f, "escribir") == {})


def test_names_settings_and_a_monitor_that_is_not_there(desk_page):
    open_, f, layer = desk_page
    f.save({"mode": "todo", "monitors": {"m6": ["dia"]}, "wait": True})
    layer.unplug("D6")
    f.monitors_changed(layer.monitors())
    page = open_(lang="en")
    assert "Waiting for it: The day" in page.inner_text(".pt-fuera")
    page.click("[data-pt='mon-m2']")
    page.fill("[data-pt='name']", "Upstairs")
    page.keyboard.press("Tab")
    assert until(lambda: f._state["monitors"]["m2"]["name"] == "Upstairs")
    page.wait_for_selector("[data-pt='mon-m2'] >> text=Upstairs")
    page.select_option("[data-pt='far']", "100")
    assert until(lambda: f._state["monitors"]["m2"]["distance_cm"] == 100)
    page.click("[data-pt='more']")
    page.click(".pt-menu >> text=Settings")
    page.locator("[aria-label='Keys to turn the views off']").press("Control+Alt+Shift+B")
    assert until(lambda: f._state["settings"]["shortcuts"]["dark"] == "Ctrl+Alt+Shift+B")
    page.locator("[aria-label='From']").fill("21:15")
    page.locator("[aria-label='From']").dispatch_event("change")
    assert until(lambda: f._state["settings"]["night"]["start"] == "21:15")


def test_on_a_phone_and_from_the_bar_of_a_view(desk_page):
    open_, f, layer = desk_page
    page = open_(390, 844)
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    page.click("[data-pt='mon-m3']")
    page.click(".pt-cosa:has-text('Sparks')")
    assert until(lambda: scene(f) == {"m3": [("sparks", "ambient", "full")]})
    # «Cambiar» on the view leaves the monitor asked for, and the Hub's window goes to it when it is looked at
    f._edit = (time.monotonic(), "m5")
    page.evaluate("location.hash = 'hub/home'; window.dispatchEvent(new Event('focus'))")
    page.wait_for_selector("[data-pt='mon-m5'][aria-selected='true']")
