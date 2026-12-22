import pytest

from hoard_link.hub import open_uri, tools

from ._hub_fakes import FakeApp, serve, ui_url, wait_for
from .test_search_browser import _hub


def test_search_can_send_a_reference_and_open_its_receipt(tmp_path, monkeypatch):
    browser_api = pytest.importorskip("playwright.sync_api")
    atlas = FakeApp("atlas", handlers={"atlas_projects": lambda _args: {"projects": [
        {"id": "sample", "name": "Proyecto de prueba", "sphere": "work", "revision": 4},
    ]}})
    hub, memory, fakes = _hub(tmp_path, [atlas])
    mopple, receiver = fakes[:2]
    sent, opened = [], []

    def recall(args):
        response = memory.recall(args)
        for hit in response.get("hits", []):
            hit["source"] = {**hit.get("source", {}), "revision": "sample-r2"}
        return response

    def receive(args):
        sent.append(args)
        return {"status": "done", "request_id": args["request_id"],
                "result": {"uri": "hoard://kafka/document/received", "revision": "1"}}

    mopple.handlers["mopple_recall"] = recall
    receiver.handlers["receive_document"] = receive
    receiver.tools[-1]["inputSchema"]["properties"] = {"payload": {"type": "object", "properties": {
        "source": {"type": "object"}, "caption": {"type": "string", "title": "Nota"},
    }, "required": ["source", "caption"]}}
    hub.get("people").family["handoffs"][0]["search_payload"] = {"source": "$origin"}
    monkeypatch.setattr(open_uri, "open_window", lambda url, *_a, **_kw: opened.append(url) or {"ok": True})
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
                page.goto(ui_url(hub, "/#hub/search?q=gotera&view=passages"))
                hit = page.locator("#sr-results .sr-hit").first
                hit.locator(".sr-handoffs summary").click()
                hit.locator(".sr-handoff-go", has_text="Importar documento").click()
                project = hit.get_by_label("Proyecto compartido")
                project.locator("option", has_text="Proyecto de prueba").wait_for(state="attached")
                project.select_option("sample")
                assert project.evaluate("(item) => item.dispatchEvent(new KeyboardEvent("
                                        "'keydown', {key: 'ArrowDown', bubbles: true, cancelable: true}))")
                hit.get_by_label("Nota").fill("Revisar el gráfico")
                hit.get_by_role("button", name="Enviar", exact=True).click()
                hit.get_by_text("Enviado.").wait_for()
                hit.get_by_role("button", name="Abrir resultado").click()
                assert wait_for(lambda: opened)
                assert opened[-1].endswith("/documents/received")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert len(sent) == 1
                assert sent[0]["origin"] == {"uri": "hoard://kafka/document/roof",
                                               "locator": "page:1", "revision": "sample-r2"}
                assert sent[0]["project"] == {"uri": "hoard://atlas/project/sample", "revision": "4"}
                assert sent[0]["scope"] == {"project": "sample", "sphere": "work"}
                assert sent[0]["payload"] == {"source": sent[0]["origin"], "caption": "Revisar el gráfico"}
                recorded = tools.call(hub, "hub_flow_get", {"flow_id": sent[0]["flow_id"]})
                assert recorded["origin"]["view"] == "search" and "view=passages" in recorded["origin"]["hash"]
                assert recorded["title"].endswith("→ People's Hoard")
                assert recorded["steps"][0]["status"] == "done"

                hit.locator(".sr-preview").click()
                preview = page.locator(".hub-uri-preview")
                preview.get_by_role("button", name="Fijar pasaje").click()
                preview.get_by_text("Fijado en la Mesa").wait_for()
                page.keyboard.press("Escape")
                page.evaluate("location.hash = '#hub/search'")
                pin = page.locator('.ht-row[data-key^="pin:"]')
                pin.get_by_role("button", name="Enviar a…").click()
                dialog = page.get_by_role("dialog", name="Enviar a…")
                dialog.locator(".sr-handoff-go", has_text="Importar documento").click()
                dialog.get_by_label("Nota").fill("Comparar la segunda figura")
                dialog.get_by_role("button", name="Enviar", exact=True).click()
                dialog.get_by_text("Enviado.").wait_for()
                assert page.evaluate("location.hash").startswith("#hub/search")
                assert dialog.evaluate("box => box.getBoundingClientRect().right <= innerWidth")
                assert len(sent) == 2 and sent[1]["origin"] == sent[0]["origin"]
                receipt = dialog.get_by_role("link", name="Ver encargo")
                receipt.click()
                # The errand opens in its own tab, and from there the way back to where it was sent from.
                errand = page.locator("#tab-flows .hf-detail")
                errand.get_by_role("button", name="Abrir resultado").wait_for()
                errand.get_by_role("link", name="Volver al origen").click()
                pin.get_by_role("button", name="Enviar a…").wait_for()
                page.evaluate("location.hash = '#hub/flows'")
                panel = page.locator("#tab-flows .hf-panel")
                panel.locator(".hf-summary").nth(1).wait_for()
                assert panel.locator(".hf-summary").count() == 2
                if not panel.locator(".hf-detail").count():      # the errand read before may still be open
                    panel.locator(".hf-summary").first.click()
                panel.get_by_role("button", name="Quitar de la lista").click()
                assert wait_for(lambda: panel.locator(".hf-summary").count() == 1)
                assert len(tools.call(hub, "hub_flow_get", {})["flows"]) == 1
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        for fake in fakes:
            fake.stop()
