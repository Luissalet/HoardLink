"""The agenda on a phone of 390 px: it fits one hand's screen, and without a connection it opens with what was seen last and keeps
what is changed until the Hub answers again."""

from __future__ import annotations

import threading
from datetime import date
from pathlib import Path

import pytest

from hoard_link.hub.server import make_server

from ..commons.line import Line
from . import _agenda_year as year
from ._hub_fakes import ui_url, wait_for


@pytest.fixture
def phone(tmp_path):
    api = pytest.importorskip("playwright.sync_api")
    hub, apps = year.build(tmp_path)
    year.settle(hub, lambda: year.NOW.timestamp())
    server = make_server(hub, port=0)                                             # the Hub believes it is at the port of the line
    threading.Thread(target=lambda: server.serve_forever(poll_interval=0.05), daemon=True).start()
    line = Line(server.server_port, hub.config.port)
    try:
        with api.sync_playwright() as p:
            if not Path(p.chromium.executable_path).exists():
                pytest.skip("Headless Chromium is not installed")
            browser = p.chromium.launch()
            context = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-ES", timezone_id="Europe/Madrid")
            context.clock.install(time=year.NOW)
            page = context.new_page()
            page.errors = []
            page.on("pageerror", lambda error: page.errors.append(str(error)))
            page.add_init_script("localStorage.setItem('hub.offline', '1')")
            page.goto(ui_url(hub, "/#hub/today"))
            page.get_by_text("Dentista").first.wait_for()
            yield page, hub, apps, line
            browser.close()
    finally:
        line.sock.close()
        server.shutdown()
        hub.close()
        for app in apps.values():
            app.close()


def _row(page, title):
    return page.locator(".pg-lines li", has_text=title).first


def test_a_deadline_is_moved_and_put_back_with_a_finger(phone):
    page, _hub, apps, _line = phone
    _row(page, "Renovar el seguro").get_by_role("link").tap()
    box = page.locator("dialog[open]")
    box.get_by_label("Día", exact=True).fill("2027-01-02")
    box.get_by_role("button", name="Guardar", exact=True).tap()
    assert wait_for(lambda: apps["kafka"].row("kafka:deadline:2")["start"] == "2027-01-02")
    page.get_by_role("button", name="Deshacer").first.tap()
    assert wait_for(lambda: apps["kafka"].row("kafka:deadline:2")["start"] == "2026-12-26")
    assert page.evaluate("document.documentElement.scrollWidth") == 390 and page.errors == []


def test_without_a_connection_it_is_read_and_changed(phone):
    page, hub, apps, line = phone
    page.wait_for_function("navigator.serviceWorker.controller", timeout=60000)
    page.reload()                                                                  # from here on the worker sees what the page asks
    _row(page, "Hablar con Nora").wait_for()
    line.up = False
    page.reload()
    _row(page, "Hablar con Nora").wait_for()
    sign = page.locator(".pg-away")
    sign.filter(has_text="Sin conexión").wait_for()
    _row(page, "Hablar con Nora").get_by_role("button", name="Hecho", exact=True).tap()
    sign.filter(has_text="1 por enviar").wait_for()
    assert any(r["id"] == "people:followup:7:x" for r in apps["people"].rows)
    page.get_by_role("button", name="Apuntar el", exact=False).first.tap()
    box = page.locator("dialog[open]")
    box.get_by_label("Qué", exact=True).fill("Llamar al hotel")
    box.get_by_label("Día", exact=True).fill("2026-12-29")
    box.get_by_label("Empieza").fill("18:00")
    box.get_by_role("button", name="Guardar", exact=True).tap()
    sign.filter(has_text="2 por enviar").wait_for()
    page.get_by_label("Qué y cuándo").fill("Comprar un adaptador")                    # a sentence nobody can read now: its fields are filled in by hand
    page.get_by_role("button", name="Apuntar", exact=True).tap()
    assert box.get_by_label("Qué", exact=True).input_value() == "Comprar un adaptador"
    box.get_by_role("button", name="Guardar", exact=True).tap()
    sign.filter(has_text="3 por enviar").wait_for()
    page.reload()                                                                  # closed and opened again: still there
    sign.filter(has_text="3 por enviar").wait_for()
    line.up = True
    assert wait_for(lambda: page.evaluate("hoardOffline.flush().then(r => r.ok)"), timeout=30, step=0.5)
    assert wait_for(lambda: not any(r["id"] == "people:followup:7:x" for r in apps["people"].rows))
    book = {e["title"]: e["start"][:16] for e in hub.facet("today").book.events_between(date(2026, 12, 22), date(2027, 1, 31))}
    assert book["Llamar al hotel"] == "2026-12-29T18:00" and book["Comprar un adaptador"].startswith("2026-12-22")
    page.get_by_text("Llamar al hotel").first.wait_for()
    assert page.evaluate("hoardOffline.waiting()") == [] and page.errors == []


def test_weeks_never_seen_are_there_without_a_connection(phone):
    page, _hub, _apps, line = phone
    page.wait_for_function("navigator.serviceWorker.controller", timeout=60000)
    page.reload()                                                                  # with its worker, the page reads the coming weeks
    assert wait_for(lambda: page.evaluate("window.hoardOffline ? hoardOffline.last('agenda:ahead:personal').then(row => !!row) : false"), timeout=30, step=0.5)
    line.up = False
    page.goto(page.url.split("#")[0] + "#hub/today?v=hours&d=2027-01-12")
    page.locator(".pg-hours-item", has_text="Entrevista").first.wait_for()
    page.get_by_text("Guardado hasta el").first.wait_for()
    page.goto(page.url.split("#")[0] + "#hub/today?v=list&d=2026-12-26")
    row = _row(page, "Renovar el seguro")
    row.get_by_role("link").tap()
    page.locator("dialog[open]").get_by_role("button", name="Una semana más").tap()
    _row(page, "Renovar el seguro").get_by_text("sin enviar").wait_for()           # drawn where it goes, and said that it waits
    line.up = True
    assert wait_for(lambda: page.evaluate("hoardOffline.flush().then(r => r.ok)"), timeout=30, step=0.5)
    assert wait_for(lambda: _apps["kafka"].row("kafka:deadline:2")["start"] == "2027-01-02")
    assert page.errors == []
