"""The pages of the Hub for the proposals, the agenda, the changes and the rest open, once, and none goes over the side of a phone."""
import pytest

from ._hub_fakes import make_hub, serve, ui_url

TABS = "app_orders summaries desk capture changes search shortcuts can modes taste prose map faults model app_host yesterday screens".split()


def test_every_page_opens_and_fits_a_phone(tmp_path):
    api = pytest.importorskip("playwright.sync_api")
    hub = make_hub(tmp_path)
    server = serve(hub)
    try:
        with api.sync_playwright() as p:
            try:
                browser = p.chromium.launch(headless=True)
            except api.Error as error:
                pytest.skip(f"no browser: {error}")
            page = browser.new_page(viewport={"width": 390, "height": 844}, locale="es-ES")
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(ui_url(hub, "/#hub/home"))
            page.get_by_role("heading", name="Inicio", exact=True).wait_for()
            fits = "document.documentElement.scrollWidth <= innerWidth"
            for route in TABS:
                page.evaluate("route => { location.hash = '#hub/' + route; }", route)
                tab = page.locator(f"#tab-{route}")
                page.wait_for_function("id => document.getElementById(id)?.innerText.trim().length > 20", arg=f"tab-{route}")
                assert "No se pudo cargar" not in tab.inner_text() and page.evaluate(fits), route
            page.evaluate("location.hash = '#hub/pending_decisions'")
            page.get_by_role("heading", name="Cambios propuestos").first.wait_for()
            page.wait_for_timeout(500)
            assert page.get_by_role("heading", name="Cambios propuestos").count() == 1
            assert page.evaluate(fits)
            page.evaluate("location.hash = '#hub/today'")
            page.get_by_label("Qué y cuándo").wait_for()
            page.wait_for_timeout(500)
            assert page.get_by_label("Qué y cuándo").count() == 1 and page.evaluate(fits)
            for old, new in (("#map", "#hub/map"), ("#mesa", "#hub/desk"), ("#agenda", "#hub/today")):
                page.evaluate("old => { location.hash = old; }", old)
                page.wait_for_function("new_ => location.hash === new_", arg=new)
            page.evaluate("location.hash = '#hub/home'")
            page.keyboard.press("Control+Alt+g")
            page.locator("dialog[open]").get_by_label("Un texto o un enlace").fill("Comprar tornillos inventados")
            page.locator("dialog[open]").get_by_role("button", name="Capturar").click()
            page.locator(".toast", has_text="Capturado").wait_for()
            page.keyboard.press("Control+k")
            page.locator(".hub-palette-input").fill("modo escribir")
            page.locator(".hub-palette-list [role=option]", has_text="Poner el modo Escribir").wait_for()
            assert errors == []
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        hub.close()


def test_a_page_opened_by_its_address_reads_its_data_at_once(tmp_path):
    api = pytest.importorskip("playwright.sync_api")
    hub = make_hub(tmp_path)
    server = serve(hub)
    try:
        with api.sync_playwright() as p:
            try:
                browser = p.chromium.launch(headless=True)
            except api.Error as error:
                pytest.skip(f"no browser: {error}")
            for route in ("changes", "capture", "shortcuts"):
                page = browser.new_page(locale="es-ES")
                page.goto(ui_url(hub, f"/#hub/{route}"))
                page.wait_for_function("id => { const at = document.getElementById(id); return at && at.innerText.trim().length > 20 && !at.innerText.includes('Cargando'); }",
                                       arg=f"tab-{route}", timeout=4500)
                page.close()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
