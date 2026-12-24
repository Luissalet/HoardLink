"""The Hub of a computer seen from somewhere else, whole: a real Hub and two apps behind the real door, and a browser that opens a
thing from the Hub, another from inside its app, an app, and comes back."""
from __future__ import annotations

import asyncio
import json
import threading
import urllib.error
import urllib.request
from urllib.parse import urlsplit

import pytest

from hoard_link import fam_gestures
from hoard_link.hub import core, open_uri
from hoard_link.hub.loopback_ports import free_loopback_ports
from hoard_link.hub.travel_front import Front

from ._hub_fakes import FakeApp, make_hub, serve

playwright = pytest.importorskip("playwright.sync_api")
OPEN = {"kafka": [{"uri": "hoard://kafka/document/{id}", "path": "/#/documents/{id}"}], "links": [{"uri": "hoard://links/link/{id}", "path": "/#/link/{id}"}]}


class App(FakeApp):
    """An app with a page of its own that has the family's gestures and asks the Hub through its server, as they all do."""

    def __init__(self, app_id: str, asked: list):
        super().__init__(app_id)
        token, handler, plain = self.token, self.server.RequestHandlerClass, self.server.RequestHandlerClass.do_GET
        self.hub = ""

        def send(h, body, kind="application/json", status=200):
            h.send_response(status)
            h.send_header("Content-Type", kind)
            h.send_header("Content-Length", str(len(body)))
            h.end_headers()
            h.wfile.write(body)

        def answer(h):
            path = urlsplit(h.path).path
            body = h.rfile.read(int(h.headers.get("Content-Length") or 0))
            if path == "/":
                return send(h, (f'<!doctype html><html lang="es"><head><meta name="viewport" content="width=device-width"><title>{app_id.title()}</title></head><body><h1>{app_id.title()}</h1>'
                                '<script type="module" src="/api/family/gestures.js"></script></body></html>').encode(), "text/html")
            if path == fam_gestures.INFO_PATH:
                return send(h, json.dumps(fam_gestures.describe({"x-family": {"open": OPEN[app_id]}}, app_id, app_id.title())).encode())
            if packed := fam_gestures.serve_file(path):
                return send(h, packed[0], packed[1])
            if not path.startswith(fam_gestures.HUB_PATH):
                return plain(h)
            if body:
                asked.append((app_id, path.removeprefix(fam_gestures.HUB_PATH), json.loads(body)))
            request = urllib.request.Request(self.hub + h.path.removeprefix(fam_gestures.HUB_PATH), data=body or None, method=h.command,
                                             headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
            try:
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=20) as r:
                    return send(h, r.read(), r.headers.get("Content-Type") or "application/json", r.status)
            except urllib.error.HTTPError as exc:
                return send(h, exc.read(), "application/json", exc.code)

        handler.do_GET = handler.do_POST = answer


@pytest.fixture
def door(tmp_path, monkeypatch):
    """The Hub, two apps and the door in front of them: ``{hub, asked, windows, url(app)}``."""
    asked, windows, data = [], [], tmp_path / "hubdata"
    apps = [App("kafka", asked), App("links", asked)]
    hub = make_hub(tmp_path, apps)
    for app in apps:
        app.hub = hub.config.url
        hub.get(app.app_id).family["open"] = OPEN[app.app_id]
    for module in (open_uri, core.desktop):
        monkeypatch.setattr(module, "open_window", lambda url, *a, **k: windows.append(url) or {"ok": True, "mode": "window"})
    server = serve(hub)
    listen = dict(zip(("hub", "kafka", "links"), free_loopback_ports(3)))
    ports = {"hub": hub.config.port, **{a.app_id: a.port for a in apps}}
    address = {name: f"http://pc.test:{port}" for name, port in listen.items()}
    front = Front({"home": True, "hub": {"port": hub.config.port, "token_file": str(data / "mcp-token"), "launch_file": str(data / "hub-ui-launch-token")},
                   "routes": [{"app": a, "name": a.title(), "port": ports[a], "listen": listen[a], "public": address[a]} for a in listen]}, state=lambda: {"phase": "active"})
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    asyncio.run_coroutine_threadsafe(front.open(), loop).result(10)
    yield {"hub": hub, "asked": asked, "windows": windows, "address": address}
    asyncio.run_coroutine_threadsafe(front.close(), loop).result(10)
    loop.call_soon_threadsafe(lambda: [task.cancel() for task in asyncio.all_tasks(loop)])
    loop.call_soon_threadsafe(loop.stop)
    server.shutdown()
    server.server_close()
    hub.close()
    for app in apps:
        app.stop()


READY = "window.hoardGestures?.openThing && document.querySelector('hoard-gestures')"
HUB = "window.hubOpenApplication && window.HubOpenUri"


@pytest.mark.parametrize("phone", [True, False])
def test_everything_opens_where_the_person_is(door, phone):
    with playwright.sync_playwright() as p:
        try:
            browser = p.chromium.launch(args=["--host-resolver-rules=MAP pc.test 127.0.0.1", "--no-proxy-server"])
        except playwright.Error as exc:
            pytest.skip(str(exc)[:80])
        context = browser.new_context(locale="es-ES", **({"viewport": {"width": 390, "height": 800}, "has_touch": True, "is_mobile": True} if phone else {"viewport": {"width": 1200, "height": 800}}))
        page, address = context.new_page(), door["address"]
        page.goto(address["hub"] + "/#hub/search")
        page.wait_for_function(HUB)

        def goes(where, app, run):
            """What ``run`` opens: this same page on a phone, a tab of its own on a computer."""
            if phone:
                where.evaluate(run)
                where.wait_for_url(address[app] + "/**")
                found = where
            else:
                with context.expect_page() as opened:
                    where.evaluate(run)
                found = opened.value
            found.wait_for_function(READY)                                                # the app's own page and its shared pieces
            return found

        document = goes(page, "kafka", "() => { HubOpenUri.open('hoard://kafka/document/7'); }")
        assert document.url == address["kafka"] + "/#/documents/7"
        link = goes(document, "links", "() => { hoardGestures.openThing({uri: 'hoard://links/link/3', title: 'Faros'}); }")      # asked by an app, through its own server
        assert link.url == address["links"] + "/#/link/3"
        app, path, body = next(a for a in door["asked"] if a[1] == "/api/open")
        assert (app, body["uri"], body["mode"]) == ("kafka", "hoard://links/link/3", "page")
        if phone:
            page.go_back()                                                                # the phone's own gesture undoes the way
            page.wait_for_url(address["kafka"] + "/#/documents/7")
            page.go_back()
            page.wait_for_url(address["hub"] + "/**")
            page.wait_for_function(HUB)
        assert goes(page, "links", "() => { hubOpenApplication('links'); }").url == address["links"] + "/"
        if phone:
            page.go_back()
            page.wait_for_function(HUB)
        assert goes(page, "links", "() => { HubOpenUri.open('hoard://links/link/3'); }").url == address["links"] + "/#/link/3"      # what the Hub's own pages list
        assert not door["windows"]                                                        # and nothing came up on the computer at home
        browser.close()
