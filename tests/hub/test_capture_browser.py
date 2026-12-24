"""The capture door in a browser: a sentence is caught, says where it would go and is thrown away, also on a phone."""
from __future__ import annotations

import threading

import pytest

pytest.importorskip("playwright")
from hoard_link.hub.server import make_server                                    # noqa: E402

from ..commons.line import Line                                                  # noqa: E402
from ._hub_fakes import ui_url                                         # noqa: E402
from .test_capture import house                             # noqa: E402,F401
from .test_materials import family                                               # noqa: E402,F401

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


@pytest.mark.parametrize("width", (1280, 390))
def test_what_is_caught_waits_and_can_be_discarded(line, browser, width):
    page = browser.new_page(viewport={"width": width, "height": 844}, locale="es-ES")
    wrong = []
    page.on("pageerror", lambda error: wrong.append(str(error)))
    page.goto(ui_url(line.hub, "/#hub/capture"))
    body = page.locator("#tab-capture")
    body.get_by_label("Un texto o un enlace").fill("Comprar tornillos inventados para la estantería")
    body.get_by_role("button", name="Capturar", exact=True).click()
    body.get_by_role("button", name="Descartar", exact=True).first.wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    body.get_by_role("button", name="Descartar", exact=True).first.click()
    body.get_by_role("button", name="Descartar", exact=True).first.wait_for(state="detached")
    assert not wrong
    page.close()
