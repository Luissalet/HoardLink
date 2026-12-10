import pytest

from hoard_link.hub import open_uri, tools
from hoard_link.hub.flows import FlowsFacet

from ._hub_fakes import FakeApp, http, make_hub, serve, ui_url, wait_for


def test_flow_recovers_a_lost_receipt_and_resumes_from_the_browser(tmp_path, monkeypatch):
    browser_api = pytest.importorskip("playwright.sync_api")
    receipts, writes, opened = {}, [], []

    def receive(args):
        key = args["request_id"]
        writes.append(args)
        number = args["payload"]["number"]
        receipts[key] = {"request_id": key, "status": "done",
                         "result": {"uri": f"hoard://receiver/record/{number}", "revision": "1"}}
        return (503, {}) if number == 3 else receipts[key]

    def receipt(args):
        key = args["request_id"]
        return receipts.get(key, {"request_id": key, "status": "missing"})

    owner = FakeApp("receiver", handlers={"receive": receive, "family_delivery_get": receipt})
    hub = make_hub(tmp_path, [owner], extra_apps=["module"])
    hub.get("receiver").family["open"] = [{"uri": "hoard://receiver/record/{id}", "path": "/records/{id}"}]
    hub.get("module").family["absorbed_by"] = {"id": "receiver", "module": "module"}
    monkeypatch.setattr(open_uri, "open_window", lambda url, *_a, **_kw: opened.append(url) or {"ok": True})
    server = serve(hub)
    auth = {"Authorization": f"Bearer {hub.token}"}
    project = {"uri": "hoard://sample/project/demo", "revision": "1"}
    steps = [{"id": f"step-{n}", "app": "module" if n == 3 else "receiver", "tool": "receive", "arguments": {
        "origin": project if n == 1 else {"$result": f"step-{n-1}"}, "payload": {"number": n},
    }} for n in range(1, 5)]
    args = {"flow_id": "sample-delivery", "scope": {"sphere": "personal"}, "project": project,
            "context": {"query": "sample idea", "filters": {"match": "all"}, "selected": project}, "steps": steps}
    try:
        started = tools.call(hub, "hub_flow_begin", args)
        assert [step["status"] for step in started["steps"]] == ["done", "done", "uncertain", "waiting"]
        assert tools.call(hub, "hub_flow_begin", args) == started
        assert [w["payload"]["number"] for w in writes] == [1, 2, 3]
        old = hub.facet("flows")
        old.close()
        hub.get("module").family["absorbed_by"] = {"id": "next-host", "module": "module"}
        restored = FlowsFacet(hub)
        hub.facets[hub.facets.index(old)] = restored
        hub._facets_by_id["flows"] = restored
        assert http(hub.config.url + "/api/family/flows?flow_id=sample-delivery", headers=auth) == (200, started)
        hub.facet("today_home").set_settings({"history": False})
        resume = tools.call(hub, "hub_today_home", {"block": "resume"})["blocks"]["resume"]
        assert resume["state"] == "off" and resume["deliveries"][0]["id"] == "sample-delivery"

        with browser_api.sync_playwright() as p:
            try:
                browser = p.chromium.launch(channel="chrome", headless=True)
            except browser_api.Error as exc:
                if "distribution" in str(exc) and "not found" in str(exc):
                    pytest.skip("Chrome is not installed")
                raise
            with browser:
                page = browser.new_page(viewport={"width": 390, "height": 900}, locale="es-ES")
                page.goto(ui_url(hub, "/#hub/home"))
                shortcut = page.locator(".ht-delivery").get_by_role("link", name="sample-delivery")
                shortcut.wait_for()
                assert shortcut.get_attribute("href") == "#hub/flows?flow_id=sample-delivery"
                shortcut.click()
                card = page.locator(".hub-flow")
                card.get_by_text("2 de 4 pasos terminados").wait_for()
                card.get_by_role("button", name="Continuar").click()
                card.get_by_text("4 de 4 pasos terminados").wait_for()
                card.get_by_role("button", name="Abrir resultado").last.click()
                assert wait_for(lambda: opened)
                assert opened[-1].endswith("/records/4")
                back = card.get_by_role("link", name="Volver a la búsqueda")
                assert "q=sample+idea&match=all&selected=" in back.get_attribute("href")
                back.click()
                page.wait_for_function("() => document.querySelector('.sr-q')?.value === 'sample idea'")
                page.evaluate("location.hash = '#hub/home'")
                page.locator(".ht-delivery", has_text="4 de 4 pasos").wait_for()

        state = tools.call(hub, "hub_flow_get", {"flow_id": args["flow_id"]})
        assert state["steps"][-1]["result"]["uri"] == "hoard://receiver/record/4"
        resume = tools.call(hub, "hub_today_home", {"block": "resume"})["blocks"]["resume"]
        assert resume["deliveries"][0]["status"] == "done" and resume["deliveries"][0]["completed"] == 4
        assert [w["payload"]["number"] for w in writes] == [1, 2, 3, 4]
        recovery = [c["arguments"] for c in owner.calls if c["name"] == "family_delivery_get"]
        assert recovery == [{"request_id": started["steps"][2]["request_id"]}]
        assert writes[-1]["origin"] == receipts[started["steps"][2]["request_id"]]["result"]
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        owner.stop()
