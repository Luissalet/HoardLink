"""The page of what agents did and undoing it, in a real browser: a clash shown and settled, the undo and its redo, and a phone's
width, without console errors."""

from __future__ import annotations

import pytest

from ._hub_fakes import ui_url
from .test_changes import two  # noqa: F401


@pytest.fixture
def page(two):  # noqa: F811
    api = pytest.importorskip("playwright.sync_api")
    hub, demo, _otra = two
    demo.call("slide_update", slide_id="b", title="Uno", reason="Más corto")
    demo.call("slide_update", slide_id="c", title="Dos", reason="Más claro")
    demo.w.app.patch("c", title="Lo mío")                            # the person, later
    with api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception as error:
            pytest.skip(f"no browser: {error}")
        tab = browser.new_page(viewport={"width": 1280, "height": 800}, locale="es-ES")
        tab.errors = []
        tab.on("pageerror", lambda e: tab.errors.append(str(e)))
        tab.goto(ui_url(hub))
        yield tab, hub, demo
        assert not tab.errors
        browser.close()


def test_a_clash_is_shown_and_settled_and_the_undo_can_be_redone(page):
    tab, _hub, demo = page
    tab.evaluate("location.hash = '#hub/changes'")
    body = tab.locator("#tab-changes")
    body.locator(".pg-card").first.get_by_role("button", name="Deshacer").first.click()
    box = tab.locator("dialog[open]")
    box.get_by_text("Lo mío").first.wait_for()                         # what the person wrote later is shown, and stays unless asked
    assert box.get_by_role("button", name="Dejarlo como está").get_attribute("aria-pressed") == "true"
    box.locator(".pg-actions").get_by_role("button", name="Deshacer").click()
    redo = tab.get_by_role("button", name="Rehacer")
    redo.wait_for()
    assert demo.w.slide("b")["title"] != "Uno" and demo.w.slide("c")["title"] == "Lo mío"
    redo.click()
    tab.get_by_text("Rehecho").first.wait_for()
    assert demo.w.slide("b")["title"] == "Uno" and demo.w.slide("c")["title"] == "Lo mío"


def test_the_changes_fit_a_phone_and_are_found_by_a_word(page):
    tab, hub, _demo = page
    tab.set_viewport_size({"width": 390, "height": 844})
    tab.evaluate("location.hash = '#hub/changes'")
    body = tab.locator("#tab-changes")
    body.locator(".pg-card").first.wait_for()
    assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth")
    body.get_by_label("Buscar en los cambios").fill("palabra que no está")
    body.locator(".pg-card").first.wait_for(state="detached")
