"""Your pending decisions in a real browser: the changes the apps propose, kept or discarded one by one, and the count beside them."""

from __future__ import annotations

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


def test_a_proposed_change_is_kept_in_its_app_and_leaves_the_list(desk, page):  # noqa: F811
    hub = desk
    hub.said["night"] = NIGHT
    page.goto(ui_url(hub, "/#hub/pending_decisions"))
    page.get_by_role("heading", name="Cambios propuestos").first.wait_for()
    mine = page.locator("article[data-proposal]", has_text="Compra").first
    mine.get_by_role("button", name="Conservar", exact=True).first.click()
    mine.get_by_text("Conservado").first.or_(page.get_by_text("Decidido").first).wait_for()
    assert hub.docs["1"]["title"] == "Compra"
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not page.problems
