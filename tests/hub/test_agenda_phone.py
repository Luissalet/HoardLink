"""The calendar in one hand on a phone of 390 px, and what it still does when the connection goes."""

from __future__ import annotations

import os
import threading
from datetime import date, datetime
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
            page.locator(".cl-lf", has_text="Dentista").wait_for()
            yield page, hub, apps, line
            browser.close()
    finally:
        line.sock.close()
        server.shutdown()
        hub.close()
        for app in apps.values():
            app.close()


def _shot(page, name):
    if os.environ.get("AGENDA_SHOTS"):
        page.wait_for_timeout(450)
        page.screenshot(path=os.path.join(os.environ["AGENDA_SHOTS"], name + ".jpg"), type="jpeg", quality=62)


def _titles(page):
    return page.evaluate("[...document.querySelectorAll('.cl-lf b')].map(n => n.textContent)")


def test_one_hand_is_enough(phone):
    page, _hub, apps, _line = phone
    for view in ("list", "day", "week", "month"):
        page.evaluate("v => { location.hash = '#hub/today?d=2026-12-22&v=' + v; }", view)
        page.wait_for_timeout(500)
        _shot(page, {"list": "1-lista", "day": "2-dia", "week": "3-tres", "month": "4-mes"}[view])
        assert page.evaluate("document.documentElement.scrollWidth") == 390
        reach = page.evaluate("""[...document.querySelectorAll('#ag .mz-herr :is(button,select)')].filter(n => n.checkVisibility()).map(n => n.getBoundingClientRect()).map(r => [r.top, r.right, r.width, r.height])""")
        assert len(reach) >= 6 and all(top > 700 and right <= 390 and w >= 42 and h >= 44 for top, right, w, h in reach), reach
    cell = page.locator('[data-cell="2026-12-30"]').bounding_box()                 # any part of a day of the month opens it
    page.touchscreen.tap(cell["x"] + cell["width"] / 2, cell["y"] + 34)
    page.locator(".cl-lf", has_text="Presentar la justificación").wait_for()
    page.evaluate("location.hash = '#hub/today?d=2026-12-22&v=list'")
    page.locator(".cl-lf", has_text="Renovar el seguro").tap()
    page.wait_for_timeout(400)
    _shot(page, "5-plazo")
    page.get_by_role("button", name="Una semana más").tap()
    assert wait_for(lambda: apps["kafka"].row("kafka:deadline:2")["start"] == "2027-01-02")
    page.locator("hoard-gestures .avisos button", has_text="Deshacer").tap()
    assert wait_for(lambda: apps["kafka"].row("kafka:deadline:2")["start"] == "2026-12-26")
    page.locator('#ag [data-a="close"]').tap()
    page.locator('#ag [data-a="new"]').tap()
    page.keyboard.type("fisio mañana a las 9:30 una hora")
    page.locator(".cl-que", has_text="Fisio").wait_for()
    _shot(page, "6-nueva")
    page.get_by_role("button", name="Crear", exact=True).tap()
    page.locator(".cl-lf", has_text="Fisio").wait_for()
    assert page.errors == []


def test_the_weeks_are_kept_though_only_the_desk_was_opened(phone):
    page, hub, _apps, line = phone
    page.wait_for_function("navigator.serviceWorker.controller", timeout=60000)
    page.evaluate("indexedDB.databases && hoardOffline.last('agenda:ahead')")
    page.goto(ui_url(hub, "/#mesa"))
    page.reload()
    assert wait_for(lambda: page.evaluate("hoardOffline.last('agenda:ahead').then(d => !!d)"), timeout=30)
    line.up = False
    context = page.context
    page.close()
    again = context.new_page()                                                     # the phone opens it days later, with no signal
    again.clock.set_system_time(datetime.fromisoformat("2026-12-29T08:00:00+01:00"))
    again.goto(ui_url(hub, "/#hub/today"))
    again.locator(".cl-li h3.hoy", has_text="Hoy").wait_for()
    again.locator('section[data-cell="2026-12-29"] .cl-lf', has_text="devolver el proyector").wait_for()
    again.locator('section[data-cell="2026-12-30"] .cl-lf', has_text="Presentar la justificación").wait_for()


def test_without_a_connection_it_is_read_and_changed(phone):
    page, hub, apps, line = phone
    page.wait_for_function("navigator.serviceWorker.controller", timeout=60000)
    page.reload()                                                                  # from here on the worker sees what the page asks
    assert wait_for(lambda: page.evaluate("hoardOffline.last('agenda:ahead').then(d => !!d)"), timeout=30)
    line.up = False
    page.evaluate("location.hash = '#hub/today?d=2026-12-28&v=list'")              # days this phone never looked at
    page.reload()
    page.locator(".cl-lf", has_text="Presentar la justificación").wait_for()
    page.locator("#m-line", has_text="Sin conexión").wait_for()
    _shot(page, "7-sin-red")
    page.locator(".cl-lf", has_text="Presentar la justificación").tap()
    page.get_by_role("button", name="Una semana más").tap()
    moved = page.locator('section[data-cell="2027-01-06"] .cl-lf', has_text="Presentar la justificación")
    moved.filter(has_text="Sin enviar").wait_for()
    assert apps["kafka"].row("kafka:deadline:3")["start"] == "2026-12-30"
    page.locator('#ag [data-a="close"]').tap()
    for phrase, day in (("comprar adaptador de enchufe mañana a las 9:30", ""), ("Llamar al hotel", "2026-12-29")):
        page.locator('#ag [data-a="new"]').tap()
        page.keyboard.type(phrase)
        page.locator(".cl-sin").wait_for()
        if day:
            page.locator(".cl-sin [name=day]").fill(day)
            page.locator(".cl-sin [name=hour]").fill("18:00")
        _shot(page, "8-nueva-sin-red" if day else "9-nueva-frase")
        page.get_by_role("button", name="Crear", exact=True).tap()
        page.locator(".cl-nueva").wait_for(state="detached")
    page.locator('section[data-cell="2026-12-29"] .cl-lf', has_text="Llamar al hotel").wait_for()
    _shot(page, "10-por-enviar")
    page.reload()                                                                  # closed and opened again: still there
    page.locator('section[data-cell="2026-12-29"] .cl-lf', has_text="Llamar al hotel").wait_for()
    assert page.evaluate("hoardOffline.waiting().then(l => l.length)") == 3
    line.up = True
    assert wait_for(lambda: page.evaluate("hoardOffline.flush().then(r => r.ok)"), timeout=30, step=0.5)       # the page may be in the middle of a try that fails
    assert wait_for(lambda: apps["kafka"].row("kafka:deadline:3")["start"] == "2027-01-06")
    book = {e["title"]: e["start"][:16] for e in hub.facet("today").book.events_between(date(2026, 12, 22), date(2027, 1, 31))}
    assert book["Llamar al hotel"] == "2026-12-29T18:00" and book["Comprar adaptador de enchufe"] == "2026-12-23T09:30"
    page.wait_for_function("!document.querySelector('.cl-lf.espera')")
    assert _titles(page).count("Llamar al hotel") == 1
    assert page.evaluate("hoardOffline.waiting()") == [] and page.errors == []
