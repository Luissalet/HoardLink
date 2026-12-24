"""The page of texts and voices, in a real browser with a real Hub behind: marks that never touch the text, the text written again
and kept only when the person says so, and a model that is not there."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoard_link.errors import Unavailable
from hoard_link.hub.linkchat import LinkService
from hoard_link.types import ChatResult, Usage

from ._hub_fakes import make_hub, serve, ui_url, watch_console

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
        tab.locator("#tab-prose textarea").first.wait_for()
        yield tab, hub
        assert not [line for line in tab.said if "503" not in line]
        browser.close()
        server.shutdown()


def test_a_text_is_checked_and_written_again_and_only_kept_when_the_person_says_so(prose):
    tab, hub = prose
    page = tab.locator("#tab-prose")
    area = page.locator("textarea").first
    area.fill(MAIL)
    page.get_by_role("button", name="Revisar").click()
    page.locator("mark").first.wait_for()
    assert area.input_value() == MAIL                                  # the marks are beside the text, never in it
    page.get_by_role("button", name="Escribirlo otra vez").click()
    page.get_by_role("button", name="Dejarlo como estaba").wait_for()
    assert area.input_value() == MAIL and hub.asked
    page.get_by_role("button", name="Quedarme con este").click()
    tab.wait_for_function("() => !document.querySelector('#tab-prose textarea').value.includes('te encuentre bien')")
    assert "factura 114" in area.input_value()


def test_a_model_that_is_not_there_is_said_and_the_text_stays(prose):
    tab, hub = prose
    hub.awake = False
    page = tab.locator("#tab-prose")
    area = page.locator("textarea").first
    area.fill(MAIL)
    page.get_by_role("button", name="Escribirlo otra vez").click()
    page.locator(".err").wait_for()
    assert area.input_value() == MAIL
