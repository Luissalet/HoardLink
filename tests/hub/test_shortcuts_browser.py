"""The Shortcuts page as a person uses it: a sentence, a real try, keeping it, running it, a rule edited in place, and the phone."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from ._hub_fakes import serve, ui_url
from .test_materials import READER, _slides, family  # noqa: F401


@pytest.fixture
def page_of(family):
    api = pytest.importorskip("playwright.sync_api")
    add, new_hub = family
    reader = add("reader", READER)
    _slides(add)
    for n, title in (("a1", "El cobre"), ("a2", "Receta de cocido")):
        reader.put("article", n, title, f"# {title}\n\nTexto de {title}.", updated=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 7200 * int(n[1]))))
    hub = new_hub()
    hub.rules.add({"id": "rule-x", "name": "Avisa", "when": {"type": "shop.back", "odd": 1}, "then": [{"kind": "hub", "tool": "hub_notify", "args": {"title": "Hay ${event.data.title}"}}], "cooldown_s": 7})
    hub.facet("materials").refresh_all()
    hub.facet("shortcuts").runner.start()
    server = serve(hub)
    with api.sync_playwright() as p:
        if not Path(p.chromium.executable_path).exists():
            pytest.skip("Headless Chromium is not installed")
        browser = p.chromium.launch(headless=True)
        opened = []

        def page(path, width=1440, height=900):
            tab = browser.new_page(viewport={"width": width, "height": height}, locale="es-ES")
            tab.set_default_timeout(20000)
            tab.add_init_script("localStorage.setItem('hub.lang','es')")
            wrong: list[str] = []
            tab.on("pageerror", lambda error: wrong.append(str(error)))
            opened.append(wrong)
            tab.goto(ui_url(hub, path))
            return tab
        yield hub, page
        browser.close()
        assert not any(opened), opened
    server.shutdown()


def test_a_sentence_is_built_tried_kept_and_run(page_of):
    hub, open_page = page_of
    sc = hub.facet("shortcuts")
    page = open_page("/#hub/shortcuts?new")
    page.locator(".at-frase input").fill("cuando entre un artículo que ponga receta, haz una presentación con el texto y avísame")
    page.keyboard.press("Enter")
    page.locator(".at-ed").wait_for()
    assert page.locator(".at-nombre").input_value().startswith("Cuando entre un artículo")
    assert page.locator(".at-cond .at-v").input_value() == "receta"
    page.locator("[data-ve=in] b", has_text="Receta de cocido").wait_for()                  # the last one it would have taken
    page.locator(".at-habria b", has_text="Habría corrido 1 vez").wait_for()
    page.locator("[data-ve=s1] button", has_text="Probar hasta aquí").click()
    page.locator("[data-ve=s1]", has_text="así salió").wait_for()
    page.get_by_role("button", name="Guardar y encender").click()
    page.locator(".at-on", has_text="Encendido").wait_for()
    kept = [d for d in sc.everything() if d["store"] == "shortcuts"]
    assert len(kept) == 1 and kept[0]["on"] and [s["do"] for s in kept[0]["steps"]] == ["make", "notify"]
    page.get_by_role("button", name="Ejecutar", exact=True).click()
    page.locator(".at-pop button", has_text="Receta de cocido").click()
    page.locator(".at-run.on", has_text="Hecho").wait_for()
    assert [r["state"] for r in sc.runs_of(kept[0]["id"]) if r["mode"] == "run"] == ["done"]


def test_a_rule_keeps_what_the_page_does_not_show_and_a_removal_is_undone(page_of):
    hub, open_page = page_of
    page = open_page("/#hub/shortcuts?id=rule-x")
    page.locator(".at-nombre").fill("Avísame")
    page.get_by_role("button", name="Guardar", exact=True).click()
    page.locator(".at-on").wait_for()
    page.wait_for_function("!document.querySelector('.at-barra-d .h-btn-1')")
    rule = hub.rules.get("rule-x")
    assert rule["name"] == "Avísame" and rule["when"]["odd"] == 1 and rule["cooldown_s"] == 7 and rule["then"][0]["args"]["title"] == "Hay ${event.data.title}"
    page.goto(hub.config.url + "/#hub/shortcuts")
    row = page.locator(".at-f", has_text="Avísame")
    row.locator("button").last.click()
    page.locator(".at-pop button", has_text="Eliminar").click()
    page.locator(".h-toast button", has_text="Deshacer").wait_for()
    assert hub.rules.get("rule-x") is None
    page.locator(".h-toast button", has_text="Deshacer").click()
    row.wait_for()
    assert hub.rules.get("rule-x")["when"]["odd"] == 1


def test_it_fits_the_phone_and_its_button_asks_for_a_thing(page_of):
    hub, open_page = page_of
    made = hub.facet("shortcuts").save({"name": "A diapositivas", "on": True, "when": {"on": "button"}, "with": {"from": "selected", "type": "page"}, "places": ["phone"],
                                        "steps": [{"do": "make", "to": "slides/deck", "chain": ["slides:deck_from_markdown"]}]})["shortcut"]
    for path in ("/#hub/shortcuts", "/#hub/shortcuts?new", "/#hub/shortcuts?id=" + made["id"]):
        page = open_page(path, 390, 844)
        page.locator(".at-lista .at-f, .at-paso").first.wait_for()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), path
        page.close()
    page = open_page(f"/s/{made['id']}", 390, 844)
    page.locator(".lista button", has_text="El cobre").click()
    page.locator("p", has_text="El cobre").wait_for()
    assert [r["state"] for r in hub.facet("shortcuts").runs_of(made["id"])] == ["done"]


def test_what_nothing_can_do_goes_to_faustus_and_a_month_has_its_day(page_of):
    hub, open_page = page_of
    page = open_page("/#hub/shortcuts?new")
    page.locator(".at-frase input").fill("cuando entre un artículo, riega las plantas y avísame")
    page.keyboard.press("Enter")
    page.locator(".h-aviso", has_text="riega las plantas").get_by_role("button", name="Dejárselo a Faustus").click()
    page.locator(".at-paso", has_text="Se lo encarga a Faustus").wait_for()
    assert page.locator(".h-aviso").count() == 0 and page.locator(".at-hace").first.locator(".at-t").inner_text().strip() == "Riega las plantas"
    page.get_by_role("button", name="Una hora", exact=True).click()
    page.locator(".at-cuando .at-h").first.click()
    page.locator(".at-pop button", has_text="Cada mes").click()
    page.get_by_label("Día del mes").fill("15")
    page.keyboard.press("Tab")
    page.get_by_role("button", name="Guardar", exact=True).click()
    page.locator(".at-on", has_text="Apagado").wait_for()
    kept = [d for d in hub.facet("shortcuts").everything() if d["store"] == "shortcuts"]
    assert kept[0]["when"] == {"on": "time", "at": "09:00", "month_day": 15} and [s["do"] for s in kept[0]["steps"]] == ["faustus", "notify"]
