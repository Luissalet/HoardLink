import pytest

from ._hub_fakes import make_hub, serve, ui_url


def test_secondary_tabs_load_only_on_visit_and_retry_a_failed_download(tmp_path):
    browser_api = pytest.importorskip("playwright.sync_api")
    hub = make_hub(tmp_path)
    server = serve(hub)
    try:
        with browser_api.sync_playwright() as runtime:
            try:
                browser = runtime.chromium.launch(channel="chrome", headless=True)
            except browser_api.Error as exc:
                if "distribution" in str(exc) and "not found" in str(exc):
                    pytest.skip("Chrome is not installed")
                raise
            with browser:
                page = browser.new_page(viewport={"width": 390, "height": 900}, locale="es-ES")
                deferred = {"mail.js", "chats.js", "work.js", "purchases.js", "web.js", "knowledge_status.js"}
                requests = []

                def record(request):
                    path = request.url.rsplit("/", 1)[-1]
                    if path in deferred:
                        requests.append(path)

                def fail_first_download(route):
                    if requests.count("web.js") == 1:
                        route.abort()
                    else:
                        route.continue_()

                page.on("request", record)
                page.route("**/ui/web.js", fail_first_download)
                page.goto(ui_url(hub, "/#hub/home"))
                page.locator('.ht-card[data-block="resume"]').wait_for()
                assert requests == []
                page.keyboard.press("Control+k")
                page.locator(".h-paleta input").fill("Web")
                page.locator(".h-paleta [role=option]", has=page.locator("b", has_text="Web")).first.click()
                tab = page.locator("#tab-web")
                tab.get_by_role("status").get_by_text("No se pudo cargar la pestaña.").wait_for()
                tab.get_by_role("button", name="Reintentar").click()
                tab.get_by_role("textbox").first.wait_for()
                assert requests == ["web.js", "web.js"]
                page.evaluate("location.hash = '#hub/home'")
                page.evaluate("location.hash = '#hub/web'")
                tab.get_by_role("textbox").first.wait_for()
                assert requests == ["web.js", "web.js"]

                direct = browser.new_page(locale="es-ES")
                direct.on("request", record)
                direct.goto(ui_url(hub, "/#hub/knowledge_status"))
                direct.locator("#tab-knowledge_status").get_by_role("button", name="Actualizar", exact=True).wait_for()
                assert requests == ["web.js", "web.js", "knowledge_status.js"]
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
