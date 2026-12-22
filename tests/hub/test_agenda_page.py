"""The calendar page in a real browser: write a phrase, move a deadline in its app, undo it, and carry the calendar to a phone."""

from __future__ import annotations

import threading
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
            page.locator(".cl-ev", has_text="Dentista").wait_for()
            page.wait_for_timeout(500)
            yield page, hub, apps
            browser.close()
    finally:
        server.shutdown()
        hub.close()
        for app in apps.values():
            app.close()


def _drag(page, box, to):
    x, y = box["x"] + box["width"] / 2, box["y"] + 8
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 8, y + 8)
    page.mouse.move(*to, steps=6)
    page.mouse.up()


def test_the_week_is_written_and_moved(page):
    page, _hub, apps = page
    page.keyboard.press("n")
    page.keyboard.type("fisio el miércoles a las 9:30 una hora")
    page.keyboard.press("Enter")
    page.locator('.cl-ev[title^="Fisio, mié 23 dic, 9:30–10:30"]').wait_for()
    deadline = page.locator(".cl-ba", has_text="Renovar el seguro")
    lane = page.locator('[data-lane="2026-12-25"]').bounding_box()
    box = deadline.bounding_box()
    _drag(page, box, (lane["x"] + 60, box["y"] + 8))
    page.locator('.cl-ba[title*="Vie 25 dic"]', has_text="Renovar el seguro").wait_for()
    # the page shows it at once; its app has it a moment later
    moved = lambda: next(r for r in apps["kafka"].rows if r["title"].startswith("Renovar el seguro"))["start"][:10]  # noqa: E731
    assert wait_for(lambda: moved() == "2026-12-25")
    page.locator("hoard-gestures .avisos button", has_text="Deshacer").click()
    page.locator('.cl-ba[title*="Sáb 26 dic"]', has_text="Renovar el seguro").wait_for()
    assert wait_for(lambda: moved() == "2026-12-26")
    flight = page.locator(".cl-ev", has_text="Vuelo IB3166")
    box = flight.bounding_box()
    _drag(page, box, (box["x"] + 60, box["y"] + 96))
    page.locator("hoard-gestures .avisos", has_text="La hora la pone la aerolínea").wait_for()
    assert page.errors == []


def test_a_subscription_is_made_and_read(page):
    page, hub, _apps = page
    page.locator('#ag [data-share="feeds"]').click()
    page.get_by_role("button", name="Crear suscripción").click()
    page.locator('[data-app="vulcan"]').uncheck()
    page.wait_for_function("async () => { const r = await (await fetch('/api/agenda/feeds')).json(); return r.feeds[0]?.what?.not_apps?.includes('vulcan'); }")
    feed = hub.facet("agenda").feeds(look=False)["feeds"][0]
    text = page.request.get(feed["urls"]["here"]).text()
    assert "BEGIN:VTIMEZONE" in text and "SUMMARY:Dentista" in text and "maqueta" not in text
    assert page.errors == []
