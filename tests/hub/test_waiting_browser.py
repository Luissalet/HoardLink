"""«Por decidir» in a real browser: the one list of what waits, with its answers, the way back and the keyboard."""

from __future__ import annotations

import os

import pytest

pytest.importorskip("playwright")

from ._hub_fakes import ui_url                                                     # noqa: E402
from .test_proposals import family  # noqa: E402,F401
from .test_waiting import NIGHT, desk  # noqa: E402,F401


@pytest.fixture
def page():
    from playwright.sync_api import Error, sync_playwright
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Error as exc:
            pytest.skip(f"no browser: {str(exc)[:80]}")
        shown = browser.new_page(viewport={"width": 1280, "height": 860}, locale="es-ES")
        shown.problems = []
        shown.on("pageerror", lambda e: shown.problems.append(str(e)))
        yield shown
        browser.close()


def _shot(page, name):
    if os.environ.get("MARGIN_SHOTS"):
        page.screenshot(path=os.path.join(os.environ["MARGIN_SHOTS"], name + ".png"))


def test_answer_from_the_list_and_take_it_back(desk, page):  # noqa: F811
    hub = desk
    hub.said["night"] = NIGHT
    page.goto(ui_url(hub, "/#hub/pending_decisions"))
    rows = page.locator(".wt-fila")
    rows.first.wait_for()
    assert rows.count() == 5 and page.locator("#hub-page-title").inner_text() == "Por decidir"
    page.locator('#bar [data-cuenta="communication"]', has_text="5").wait_for()          # the number of the section is the list's
    _shot(page, "por-decidir")
    mine = page.locator('.wt-fila[data-id^="proposal:notes/"]')
    mine.get_by_role("button", name="Conservar").click()
    mine.wait_for(state="detached")
    assert hub.docs["1"]["title"] == "Compra"
    page.get_by_role("button", name="Deshacer").click()
    mine.wait_for()
    assert hub.docs["1"]["title"] == "Lista"
    # a question asks for its answer in its place
    asked = page.locator('.wt-fila[data-id^="question:"]')
    asked.get_by_role("button", name="Contestar").click()
    page.get_by_label("¿A quién va dirigida?").wait_for()
    asked.get_by_role("button", name="Cancelar").click()
    # the keyboard: down, X discards, Z brings it back
    mine.focus()
    page.keyboard.press("x")
    mine.wait_for(state="detached")
    page.locator(".wt-fila").first.focus()
    page.keyboard.press("z")
    mine.wait_for()
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    _shot(page, "por-decidir-movil")
    assert page.problems == []
