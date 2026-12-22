"""The page of what agents did and undoing it, in a real browser: a clash shown and settled, the undo and its redo, putting a
thing back as it was at an hour, Ctrl Z on the desk, a phone's width and no console errors."""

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


def again(tab):
    return tab.locator("hoard-gestures .avisos").get_by_role("button", name="Rehacer")


def go(tab, address):
    tab.evaluate("h => { location.hash = h }", address)


def test_the_page_shows_the_clash_and_undoes_the_rest(page):
    tab, _hub, demo = page
    go(tab, "#hub/changes")
    tab.locator(".ca-ver [data-v=todo]").click()
    clash = tab.locator(".ca-choque")
    assert "Lo mío" in clash.inner_text() and clash.locator("[data-how=leave]").get_attribute("aria-pressed") == "true"
    tab.locator(".ca-ver [data-a=si]").click()
    again(tab).wait_for()
    assert [demo.w.slide(s)["title"] for s in "bc"] == ["Ventas", "Lo mío"]
    again(tab).click()
    tab.locator("hoard-gestures .avisos").get_by_text("Rehecho").wait_for()
    assert demo.w.slide("b")["title"] == "Uno"
    go(tab, f"#hub/changes?uri={demo.uri}&to=ayer")
    for how, then in (("force", "Deshacer 2 cambios"), ("leave", "Deshacer"), ("force", "Deshacer 2 cambios")):      # one can change one's mind
        tab.locator(f".ca-choque [data-how={how}]").click()
        tab.locator(".ca-ver [data-a=si]:not([disabled])", has_text=then).wait_for()
        assert tab.locator(f".ca-choque [data-how={how}]").get_attribute("aria-pressed") == "true"
    tab.locator(".ca-ver [data-a=si]").click()
    again(tab).wait_for()
    assert [demo.w.slide(s)["title"] for s in "bc"] == ["Ventas", "Margen"]


def test_ctrl_z_on_the_desk_shows_the_last_change_and_enter_undoes_it(page):
    tab, _hub, demo = page
    demo.call("slide_update", slide_id="a", title="Tres", reason="Otra portada")
    go(tab, "#mesa")
    today = tab.locator(".col-der .sec", has_text="Hoy, los agentes")
    today.wait_for()
    assert "Cursor" in today.inner_text() and today.locator("a").first.get_attribute("href").startswith("#hub/changes?since=hoy&uri=")
    tab.keyboard.press("Control+z")
    tab.locator(".ca-dlg [data-a=si]").wait_for()
    assert demo.w.slide("a")["title"] == "Tres" and "Otra portada" in tab.locator(".ca-dlg").inner_text()
    tab.keyboard.press("Enter")
    again(tab).wait_for()
    assert demo.w.slide("a")["title"] == "Portada"
    tab.keyboard.press("Control+Shift+z")
    tab.locator("hoard-gestures .avisos").get_by_text("Rehecho").wait_for()
    assert demo.w.slide("a")["title"] == "Tres"


def test_on_a_phone_the_list_and_the_detail_take_turns(page):
    tab, _hub, _demo = page
    tab.set_viewport_size({"width": 390, "height": 844})
    go(tab, "#hub/changes")
    tab.locator(".ca-lista [data-k]").first.click()
    tab.locator(".ca-ver [data-v=todo]").wait_for()
    assert tab.evaluate("document.documentElement.scrollWidth") == 390
    small = tab.evaluate("[...document.querySelectorAll('.ca-ver button')].filter(b => b.offsetWidth && b.offsetHeight < 40).map(b => b.textContent)")
    assert small == []
    tab.locator(".ca-ver [data-v=lista]").click()
    assert tab.locator(".ca-lista [data-k]").first.is_visible()


def test_a_thing_seen_before_the_changes_is_compared_with_now(page):
    tab, _hub, demo = page
    say = lambda title: {"ok": True, "uri": demo.uri, "type": "text", "title": "Informe", "blocks": [{"as": "text", "text": f"{title}. Lo demás sigue igual.", "format": "plain"}]}  # noqa: E731
    seen = {"ok": True, "uri": demo.uri, "versions": [{"revision": "r2", "since": "2100-01-01T10:00:00Z", "now": True}]}
    tab.route("**/api/things/versions*", lambda r: r.fulfill(json=seen))
    tab.route("**/api/things/preview*", lambda r: r.fulfill(json={**say("Ventas del año"), "revision": "r1", "asked": "r1"} if "revision=r1" in r.request.url else say("Uno")))
    go(tab, "#hub/changes?since=hoy")
    tab.locator(".ca-ver [data-v=todo]").wait_for()
    tab.wait_for_timeout(400)
    assert not tab.locator(".ca-ver [data-v=compara]").count()                    # nothing older was ever seen
    seen["versions"].append({"revision": "r1", "since": "2020-05-01T10:00:00Z", "until": "2100-01-01T10:00:00Z", "now": False})
    go(tab, "#hub/changes?since=7d")
    tab.locator(".ca-ver [data-v=compara]").click()
    tab.wait_for_function("document.querySelector('hoard-gestures')?.shadowRoot.querySelector('hoard-compare')?.result")
    found = tab.evaluate("(() => { const n = document.querySelector('hoard-gestures').shadowRoot.querySelector('hoard-compare'); return [n.result.changes.length, n.getAttribute('after-label'), n.result.changes[0].before]; })()")
    assert found == [1, "Ahora", "Ventas del año."]
