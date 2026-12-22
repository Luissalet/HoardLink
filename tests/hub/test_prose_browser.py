"""The page of prose, in a real browser with a real Hub behind: marks that never touch the text, one kept and one left with the
keyboard, a voice worked out from pasted text, and the text written again by a model that is not there."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from hoard_link.errors import Unavailable
from hoard_link.hub.linkchat import LinkService
from hoard_link.types import ChatResult, Usage

from ._hub_fakes import make_hub, serve, ui_url, watch_console
from .test_prose import PAGE

MAIL = ("Espero que este correo te encuentre bien. Te mando la factura 114 de marzo.\n\nNo es solo un cambio de fechas, es una nueva forma de trabajar.\n\nEl jueves paso por el taller y recojo las dos cajas que quedaron en la entrada. "
        "Si te viene mal, dímelo antes del miércoles y mando a alguien a por ellas. Las llaves las tiene Marta, la del segundo.")


@pytest.fixture
def prose(tmp_path):
    api = pytest.importorskip("playwright.sync_api")
    hub = make_hub(tmp_path)
    hub.asked, hub.awake = [], True

    async def write(messages, **call):                               # the model itself: all the way to it is the Hub's
        if not hub.awake:
            raise Unavailable("llm", ["nobody serves it"])
        hub.asked.append({"messages": messages, **call})
        said = messages[-1]["content"].split("<<<\n")[1].split("\n>>>")[0]
        text = "<<<\n" + said.replace("Espero que este correo te encuentre bien. ", "").replace("No es solo un cambio de fechas, es una nueva forma de trabajar.", "Cambian las fechas.") + "\n>>>"
        return ChatResult(text=text, model="invented", provider="fake", usage=Usage(1, 2, 3), elapsed_ms=12.0, effort="low")
    hub.link.close()
    hub.link = LinkService(hub.config, emit=lambda t, d: None, link_factory=lambda app: SimpleNamespace(chat=write))
    server = serve(hub)
    with api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception as error:
            pytest.skip(f"no browser: {error}")
        tab = browser.new_page(viewport={"width": 1360, "height": 820}, locale="es-ES")
        tab.said = watch_console(tab)
        tab.goto(ui_url(hub))
        tab.evaluate("location.hash = '#hub/prose'")
        tab.locator(".pr-hoja textarea").wait_for()
        yield tab, hub
        assert not [line for line in tab.said if "503" not in line]
        browser.close()
        server.shutdown()


def shot(tab, name):
    if os.environ.get("PROSE_SHOTS"):
        tab.screenshot(path=os.path.join(os.environ["PROSE_SHOTS"], name + ".png"))


def write(tab, text):
    tab.locator(".pr-hoja textarea").fill(text)
    tab.locator(".pr-cuenta", has_text="marca").wait_for()


def text(tab):
    return tab.locator(".pr-hoja textarea").input_value()


def test_marks_are_kept_or_left_and_the_text_is_never_dressed(prose):
    tab, _hub = prose
    write(tab, MAIL)
    assert text(tab) == MAIL
    assert tab.evaluate("[...CSS.highlights.get('prosa-falta')].map(r => r.toString()).join()").startswith("Espero que este correo")
    shot(tab, "marcas")
    tab.locator("body").evaluate("() => document.activeElement.blur()")
    tab.keyboard.press("j")
    tab.locator(".pr-nota[data-esta]").wait_for()
    shot(tab, "nota")
    tab.keyboard.press("a")
    tab.wait_for_function("t => document.querySelector('.pr-hoja textarea').value.startsWith(t)", arg="Te mando la factura")
    tab.locator(".pr-hoja textarea").focus()
    tab.keyboard.press("Control+z")
    assert text(tab) == MAIL
    left = tab.locator(".pr-nota").count()
    tab.wait_for_function("n => document.querySelectorAll('.pr-nota').length === n", arg=left)
    tab.wait_for_timeout(700)
    tab.locator(".pr-nota").first.click()
    before = tab.locator(".pr-nota").count()
    tab.locator(".pr-nota[data-esta] [data-do=leave]").click()
    tab.wait_for_function("n => document.querySelectorAll('.pr-nota').length < n", arg=before)
    assert text(tab) == MAIL


def test_the_model_writes_it_again_and_each_change_is_chosen(prose):
    tab, hub = prose
    write(tab, MAIL)
    hub.awake = False
    tab.locator(".pr-otra").click()
    tab.locator(".pr-dice.mal", has_text="no contesta").wait_for()
    assert text(tab) == MAIL
    hub.awake = True
    tab.locator(".pr-otra").click()
    tab.locator(".pr-cambio").first.wait_for()
    shot(tab, "otra")
    assert "114" in hub.asked[0]["messages"][-1]["content"] and hub.asked[0]["effort"] == "low" and hub.asked[0]["max_tokens"] >= 400
    rows = tab.locator(".pr-cambio")
    assert rows.count() == 2
    tab.keyboard.press("j")
    tab.keyboard.press("x")
    assert rows.last.get_attribute("data-no") == "" and rows.first.get_attribute("data-no") is None
    tab.locator(".pr-si").click()
    tab.locator(".pr-hoja").wait_for()
    now = text(tab)
    assert now == MAIL.replace("Espero que este correo te encuentre bien. ", "")


def test_a_voice_is_worked_out_from_pasted_text_forgotten_and_brought_back(prose):
    tab, _hub = prose
    tab.locator(".pr-vista [data-v=voices]").click()
    form = tab.locator(".pr-form")
    form.locator("[name=name]").fill("Mi novela")
    form.locator("[name=genre]").select_option("novel")
    form.locator("[name=text]").fill(PAGE * 6)
    shot(tab, "voz-nueva")
    form.get_by_role("button", name="Calcular la voz").click()
    tab.locator(".pr-voz h2", has_text="Mi novela").wait_for()
    assert tab.locator(".pr-voz li").count() and tab.locator(".pr-voz blockquote").count()
    shot(tab, "voz")
    tab.locator("[data-fuera]").click()
    tab.locator(".pr-voz h2", has_text="Nueva voz").wait_for()
    tab.get_by_role("button", name="Deshacer").click()
    tab.locator(".pr-voz h2", has_text="Mi novela").wait_for()
    tab.locator("[data-usa]").click()
    assert tab.locator(".pr-cual").input_value() == "mi-novela" and tab.locator(".pr-clase").input_value() == "novel"
    tab.locator(".pr-hoja textarea").fill(PAGE)
    tab.locator(".pr-cuenta", has_text="esa voz").wait_for()
    tab.set_viewport_size({"width": 390, "height": 800})
    assert tab.evaluate("document.documentElement.scrollWidth") <= 390
    shot(tab, "movil")


def test_a_text_of_an_app_opens_from_its_address(prose):
    tab, hub = prose
    hub.facet("materials").take = lambda uri, wanted: {"ok": True, "type": "text", "text": MAIL} if uri == "hoard://writer/chapter/7" else {"ok": False, "status": 404, "error": "no such thing"}
    tab.evaluate("location.hash = '#hub/prose?genre=mail&uri=' + encodeURIComponent('hoard://writer/chapter/7')")
    tab.wait_for_function("t => document.querySelector('.pr-hoja textarea')?.value === t", arg=MAIL)
    tab.locator(".pr-cuenta", has_text="2 marcas").wait_for()
    tab.set_viewport_size({"width": 390, "height": 800})
    tab.locator(".pr-hoja textarea").click(position={"x": 40, "y": 12})
    tab.locator(".pr-pie [data-do=keep]").click()
    tab.wait_for_function("() => document.querySelector('.pr-hoja textarea').value.startsWith('Te mando')")
    shot(tab, "movil-nota")
    tab.locator(".pr-vista [data-v=voices]").click()
    tab.locator(".pr-form").wait_for()
    assert tab.evaluate("document.documentElement.scrollWidth") <= 390
    shot(tab, "movil-voces")
