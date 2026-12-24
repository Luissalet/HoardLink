"""The Shortcuts page as a person uses it: a sentence is written, looked at, kept, switched off and deleted, also on a phone."""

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


@pytest.mark.parametrize("width", (1440, 390))
def test_a_sentence_becomes_a_shortcut_that_is_switched_off_and_deleted(page_of, width):
    hub, open_page = page_of
    page = open_page("/#hub/shortcuts", width, 900)
    body = page.locator("#tab-shortcuts")
    body.get_by_role("textbox").first.fill("Cada día a las 9 avísame")
    body.get_by_role("button", name="Escribir el atajo").click()
    box = page.locator("dialog[open]")
    box.get_by_role("button", name="Guardar").first.click()
    card = body.locator(".pg-card", has_text="Cada día a las 9").first
    card.get_by_role("button", name="Apagar", exact=True).click()
    card.get_by_role("button", name="Encender", exact=True).wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.on("dialog", lambda asked: asked.accept())
    card.get_by_role("button", name="Borrar", exact=True).click()
    sure = page.locator("dialog[open]").get_by_role("button", name="Borrar", exact=True)
    if sure.count():
        sure.click()
    card.wait_for(state="detached")
