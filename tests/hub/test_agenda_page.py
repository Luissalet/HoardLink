"""The agenda in a real browser: a sentence becomes an appointment once it is checked and saved, the three views hold it, and it
fits a phone."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from hoard_link.hub.server import make_server

from . import _agenda_year as year
from ._hub_fakes import ui_url


@pytest.fixture
def page(tmp_path):
    api = pytest.importorskip("playwright.sync_api")
    hub, apps = year.build(tmp_path)
    year.settle(hub, lambda: year.NOW.timestamp())
    server = make_server(hub)
    threading.Thread(target=lambda: server.serve_forever(poll_interval=0.05), daemon=True).start()
    try:
        with api.sync_playwright() as p:
            if not Path(p.chromium.executable_path).exists():
                pytest.skip("Headless Chromium is not installed")
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="es-ES")
            page.errors = []
            page.on("pageerror", lambda error: page.errors.append(str(error)))
            page.goto(ui_url(hub, "/#hub/today"))
            page.get_by_label("Qué y cuándo").wait_for()
            page.get_by_text("Dentista").first.wait_for()
            page.wait_for_timeout(500)
            yield page, hub, apps
            browser.close()
    finally:
        server.shutdown()
        hub.close()
        for app in apps.values():
            app.close()


def test_a_sentence_is_written_checked_and_kept(page):
    page, _hub, _apps = page
    page.get_by_label("Qué y cuándo").fill("Cena de prueba mañana a las 21:30")
    page.get_by_role("button", name="Apuntar", exact=True).click()
    box = page.locator("dialog[open]")
    assert box.get_by_label("Qué", exact=True).input_value() == "Cena de prueba"      # what was understood, before it is saved
    assert box.get_by_label("Empieza").input_value() == "21:30"
    box.get_by_role("button", name="Guardar", exact=True).click()
    page.get_by_text("Cena de prueba").first.wait_for()
    for view in ("Semana", "Mes", "Lista"):
        page.get_by_role("button", name=view, exact=True).click()
        page.get_by_text("Cena de prueba").first.wait_for()
    page.reload()
    page.get_by_text("Cena de prueba").first.wait_for()
    assert not page.errors


def test_every_view_fits_a_phone(page):
    page, _hub, _apps = page
    page.set_viewport_size({"width": 390, "height": 844})
    for view in ("Semana", "Mes", "Lista"):
        page.get_by_role("button", name=view, exact=True).click()
        page.wait_for_timeout(300)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), view
    assert not page.errors
