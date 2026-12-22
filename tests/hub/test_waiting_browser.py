"""«Por decidir» in a real browser: the one list of what waits, with its answers, the way back and the keyboard."""

from __future__ import annotations

import os
import time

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


def test_a_notice_has_one_button_that_stands_out_and_its_delay_in_sight(desk, page, monkeypatch):  # noqa: F811
    hub, now, done = desk, time.time(), []
    due = {"id": 7, "ids": [5, 7], "app": "phileas", "app_name": "Phileas", "title": "Listo para recoger", "detail": "En la oficina de siempre", "ts": now - 900, "expires": now + 90000,
           "url": "hoard://phileas/parcel/1", "kind_name": {"es": "Envíos", "en": "Parcels"}}
    news = [{"id": 9, "ids": [9], "app": "writer", "app_name": "Writer", "title": "Capítulo revisado", "ts": now - 60, "kind_name": {"es": "Revisiones", "en": "Reviews"}},
            {"id": 10, "ids": [10], "app": "kafka", "app_name": "Kafka", "title": "Falta una firma", "ts": now - 90, "url": "hoard://kafka/document/1", "action": {"es": "Firmar", "en": "Sign"},
             "kind_name": {"es": "Firmas", "en": "Signatures"}}]
    said = [{"id": "due", "name": {"es": "Caduca", "en": "Expires"}, "lines": [due]}]
    monkeypatch.setattr(hub.facet("summaries"), "compose", lambda *a, **k: {"ok": True, "sections": [*said], "counts": {"lines": 1}, "hours": []})
    monkeypatch.setattr(hub.facet("summaries"), "act", lambda ids, action, until=None: done.append((ids, action, until)) or {"ok": True})
    page.goto(ui_url(hub, "/#hub/pending_decisions"))
    row = page.locator('.wt-fila[data-id="notice:7"]')
    row.wait_for()
    raised = row.locator(".h-btn:not(.h-btn-0)")
    assert raised.count() == 1 and raised.inner_text() == "Hecho" and row.get_by_role("button", name="Posponer a mañana").count() == 1
    assert page.locator(".wt-news").is_hidden()                                          # what waits is said once: nothing else is no empty section
    said.append({"id": "news", "name": {"es": "Novedades", "en": "News"}, "lines": news})
    page.evaluate("HubSummaries.refresh()")
    lines = page.locator(".wt-news .sm-line")
    lines.nth(1).wait_for()
    assert page.locator(".wt-news select").count() == 0
    assert [lines.nth(i).locator(".h-btn:not(.h-btn-0)").all_inner_texts() for i in (0, 1)] == [["Hecho"], ["Firmar"]]
    _shot(page, "avisos")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    assert all(b["height"] >= 40 for b in (n.bounding_box() for n in lines.nth(1).locator(".h-btn").all()))
    _shot(page, "avisos-movil")
    lines.nth(0).get_by_role("button", name="Más para «Capítulo revisado»").click()
    page.get_by_role("menuitem", name="Silenciar este tipo").wait_for()
    _shot(page, "avisos-movil-menu")
    page.get_by_role("menuitem", name="Posponer a la semana que viene").click()
    lines.nth(0).get_by_text("Pospuesto a la semana que viene").wait_for()
    lines.nth(1).get_by_role("button", name="Posponer a mañana").click()
    lines.nth(1).get_by_text("Pospuesto a mañana").wait_for()
    assert done == [([9], "snooze", "week"), ([10], "snooze", "tomorrow")] and page.problems == []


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
