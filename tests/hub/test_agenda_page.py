"""The agenda in a real browser: a sentence becomes an appointment once it is checked and saved, the three views hold it, and it
fits a phone."""

from __future__ import annotations

import threading
from datetime import date
from pathlib import Path

import pytest

from hoard_link.hub.server import make_server

from . import _agenda_year as year
from ._hub_fakes import ui_url, wait_for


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


def _take(page, box, to_x, to_y):
    page.mouse.move(box["x"] + 14, box["y"] + 6)
    page.mouse.down()
    page.mouse.move(box["x"] + 30, box["y"] + 14, steps=3)
    page.mouse.move(to_x, to_y, steps=6)
    page.mouse.up()


def test_a_thing_is_written_moved_and_made_longer_over_the_hours(page):
    page, hub, _apps = page
    page.goto(hub.config.url + "/#hub/today?v=hours&d=2027-01-12")
    days = page.locator(".pg-hours-day")
    days.nth(6).wait_for(state="attached")
    page.wait_for_timeout(400)
    page.locator(".pg-hours-roll").evaluate("node => { node.scrollTop = 9 * 44; }")
    page.wait_for_timeout(200)
    at = lambda day, hour: (lambda box: (box["x"] + 30, box["y"] + hour * 44))(days.nth(day).bounding_box())  # noqa: E731
    page.mouse.move(*at(3, 11.02))
    page.mouse.down()
    page.mouse.move(*at(3, 11.7), steps=3)
    page.mouse.move(*at(3, 12), steps=3)
    page.mouse.up()
    box = page.locator("dialog[open]")
    assert (box.get_by_label("Día", exact=True).input_value(), box.get_by_label("Empieza").input_value(), box.get_by_label("Acaba").input_value()) == ("2027-01-14", "11:00", "12:00")
    box.get_by_label("Qué", exact=True).fill("Visita de prueba")
    box.get_by_role("button", name="Guardar", exact=True).click()
    item = page.locator(".pg-hours-item", has_text="Visita de prueba")
    item.wait_for()
    start = lambda: next(e for e in hub.facet("today").book.events_between(date(2027, 1, 11), date(2027, 1, 17)) if e["title"] == "Visita de prueba")  # noqa: E731
    _take(page, item.bounding_box(), at(4, 0)[0], at(4, 13)[1] + 6)
    assert wait_for(lambda: start()["start"][:16] == "2027-01-15T13:00") and start()["end"][:16] == "2027-01-15T14:00"
    page.wait_for_timeout(500)
    low = item.bounding_box()
    page.mouse.move(low["x"] + 14, low["y"] + low["height"] - 3)
    page.mouse.down()
    page.mouse.move(low["x"] + 14, low["y"] + low["height"] + 20, steps=3)
    page.mouse.move(*at(4, 15), steps=3)
    page.mouse.up()
    assert wait_for(lambda: start()["end"][:16] == "2027-01-15T15:00")
    page.wait_for_timeout(700)                                                     # its own notice, not the one of the move
    page.get_by_role("button", name="Deshacer").last.click()
    assert wait_for(lambda: start()["end"][:16] == "2027-01-15T14:00")
    assert not page.errors


def test_in_the_month_a_deadline_is_taken_to_another_day(page):
    page, hub, apps = page
    page.goto(hub.config.url + "/#hub/today?v=month&d=2026-12-22")
    held = page.locator(".pg-day button[data-id]", has_text="Debo a Marcos")
    held.wait_for()
    target = page.locator('[data-cell="2026-12-31"]')
    target.scroll_into_view_if_needed()
    page.wait_for_timeout(300)
    cell = target.bounding_box()
    _take(page, held.bounding_box(), cell["x"] + 60, cell["y"] + 60)
    assert wait_for(lambda: apps["people"].row("people:commitment:3")["start"] == "2026-12-31")
    assert not page.errors


def test_what_is_left_to_do_finds_its_time_and_remembers_what_it_takes(page):
    page, hub, _apps = page
    page.get_by_role("button", name="Por hacer", exact=True).click()
    row = page.locator(".pg-lines li", has_text="justificación de la beca")
    row.get_by_role("button", name="¿Cuándo?").click()
    box = page.locator("dialog[open]")
    box.get_by_role("button", name="2 h", exact=True).click()
    box.get_by_role("button", name="Reservar", exact=True).first.click()
    page.get_by_text("Reservado").first.wait_for()
    row.get_by_text("2 h").wait_for()
    assert any(e["kind"] == "block" and "beca" in e["title"] for e in hub.facet("today").book.events_between(date(2026, 12, 22), date(2026, 12, 31)))
    assert not page.errors


def test_a_subscription_says_what_it_carries_and_is_downloaded(page):
    page, hub, _apps = page
    page.get_by_role("button", name="Calendarios y horario").click()
    box = page.locator("dialog[open]")
    box.get_by_label("Nombre de la suscripción").fill("Mi móvil")
    box.get_by_role("button", name="Crear suscripción").click()
    box.get_by_label("Kafka", exact=True).uncheck()
    assert wait_for(lambda: hub.facet("agenda").book.feeds()[0]["what"].get("not_apps") == ["kafka"])
    with page.expect_download() as got:
        box.get_by_role("link", name="Descargar .ics").first.click()
    text = Path(got.value.path()).read_text(encoding="utf-8")
    assert "Debo a Marcos" in text and "Renovar el seguro" not in text
    assert not page.errors
