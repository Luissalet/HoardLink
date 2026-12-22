"""What can be done, in the palette of any app: from a sentence and from a thing, with a real browser."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright")
from .test_gestures_browser import world  # noqa: E402,F401 - the page, with a made-up Hub behind it


def plan(id_, does, **more):
    return {"id": "route:" + id_, "act": "convert", "does": {"es": does, "en": does}, "goal": "print", "with": {"uri": "hoard://writer/map/3", "title": "Costa de Valdehierro", "type": "image", "app": "writer"},
            "others": [], "into": None, "guessed": False, "apps": [{"id": "vulcan", "name": "Vulcan's Hoard"}], "gives": "mesh", "gives_label": {"es": "Pieza", "en": "Part"}, "time": "seconds",
            "asks": [], "steps": [{"es": does, "en": does}], "used": 0, "sure": True, **more}


def open_palette(page, text=""):
    page.keyboard.press("Control+k")
    page.wait_for_selector("hoard-gestures .h-paleta input")
    if text:
        page.keyboard.type(text)


def titles(page):
    return page.eval_on_selector_all("hoard-gestures .h-paleta .h-fila b", "b => b.map(x => x.textContent)")


def test_a_sentence_and_enter_start_it(world):  # noqa: F811
    page = world.page
    world.can = lambda path, body: {"ok": True, "plans": [plan("r7", "Recorta la imagen para imprimirla"), plan("r8", "Dudosa", sure=False)]}
    page.evaluate("document.body.focus()")
    open_palette(page, "imprimir el mapa de mi novela")
    page.wait_for_function("document.querySelector('hoard-gestures').shadowRoot.querySelector('.h-paleta .h-fila b')?.textContent.startsWith('Recorta')")
    row = page.locator("hoard-gestures .h-paleta .h-fila").first
    assert "Costa de Valdehierro, Vulcan" in row.inner_text() and "Dudosa" not in titles(page)
    page.keyboard.press("Enter")
    page.wait_for_timeout(200)
    assert ("/api/can", {"q": "imprimir el mapa de mi novela", "limit": 4}) in world.asked
    assert next(b for p, b in world.asked if p == "/api/materials/convert") | {"lang": ""} == {"uri": "hoard://writer/map/3", "to": "mesh", "route": "r7", "lang": ""}


def test_the_thing_that_is_named_goes_before_what_can_be_done_with_it(world):  # noqa: F811
    page = world.page
    world.can = lambda path, body: {"ok": True, "plans": [plan("r7", "Recorta la imagen para imprimirla")]}
    first = "(t) => document.querySelector('hoard-gestures').shadowRoot.querySelector('.h-paleta .h-fila b')?.textContent.startsWith(t)"
    open_palette(page, "capítulos")
    page.wait_for_function(first, arg="Capítulo 7")
    page.wait_for_function("document.querySelector('hoard-gestures').shadowRoot.querySelector('.h-paleta').textContent.includes('Recorta')")
    assert titles(page)[0] == "Capítulo 7"
    page.keyboard.press("Escape")
    open_palette(page, "imprimir el capítulo")
    page.wait_for_function(first, arg="Recorta")


def test_when_the_thing_was_not_said_it_asks_which(world):  # noqa: F811
    page = world.page
    others = [{"uri": "hoard://writer/map/4", "title": "Plano de la casa", "type": "image", "app": "writer"}]
    world.can = lambda path, body: {"ok": True, "plans": [plan("r7", "Recorta la imagen para imprimirla", guessed=True, others=others)]}
    open_palette(page, "imprimir un mapa")
    page.wait_for_function("document.querySelector('hoard-gestures').shadowRoot.querySelector('.h-paleta .h-fila b')?.textContent.startsWith('Recorta')")
    page.keyboard.press("Enter")
    page.wait_for_function("document.querySelector('hoard-gestures').shadowRoot.querySelector('.h-paleta input')?.placeholder.startsWith('Recorta')")
    assert titles(page) == ["Costa de Valdehierro", "Plano de la casa"]
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    page.wait_for_timeout(200)
    assert next(b for p, b in world.asked if p == "/api/materials/convert")["uri"] == "hoard://writer/map/4"


def test_with_a_thing_what_one_gets_and_not_which_app(world):  # noqa: F811
    page = world.page
    many = [plan(f"p{i}", f"Manera {i} de imprimirlo", used=3 if i == 2 else 0) for i in (2, 0, 1, 3, 4, 5)]
    groups = [{"id": "print", "name": {"es": "Imprimir", "en": "Print"}, "plans": many}, {"id": "listen", "name": {"es": "Escuchar", "en": "Listen"}, "plans": [plan("a1", "Lo lee en voz alta", gives="audio")]}]
    world.can = lambda path, body: {"ok": True, "groups": groups} if "uri" in body and "q" not in body else {"ok": True, "plans": []}
    page.focus("li >> nth=0")
    open_palette(page)
    page.wait_for_function("[...document.querySelector('hoard-gestures').shadowRoot.querySelectorAll('.h-paleta h4')].some(h => h.textContent === 'Escuchar')")
    assert titles(page)[:6] == ["Manera 2 de imprimirlo", "Manera 0 de imprimirlo", "Manera 1 de imprimirlo", "Manera 3 de imprimirlo", "2 más", "Lo lee en voz alta"]
    page.locator("hoard-gestures .h-paleta .h-fila", has_text="2 más").click()
    assert titles(page)[:7][-2:] == ["Manera 5 de imprimirlo", "Lo lee en voz alta"]
    page.locator("hoard-gestures .h-paleta .h-fila", has_text="Lo lee").click()
    page.wait_for_timeout(200)
    assert next(b for p, b in world.asked if p == "/api/materials/convert")["route"] == "a1"


def test_a_hub_that_does_not_know_keeps_the_destinations(world):  # noqa: F811
    page = world.page
    page.focus("li >> nth=0")
    open_palette(page)
    page.wait_for_function("[...document.querySelector('hoard-gestures').shadowRoot.querySelectorAll('.h-paleta .h-fila b')].some(b => b.textContent === 'Presentación')")
