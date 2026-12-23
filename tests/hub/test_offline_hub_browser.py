"""The Hub on a phone that loses its connection: what was kept is shown, and what is decided leaves when it is back."""
from __future__ import annotations

import os
import threading
import time

import pytest

pytest.importorskip("playwright")
from hoard_link.hub import offline                                                 # noqa: E402
from hoard_link.hub.server import make_server                                    # noqa: E402

from ..commons.line import Line                                                  # noqa: E402
from ._hub_fakes import http, ui_headers, ui_url, wait_for                       # noqa: E402
from .test_desk import A, _desk                                                  # noqa: E402
from .test_materials import family  # noqa: E402,F401


@pytest.fixture
def page():
    from playwright.sync_api import Error, sync_playwright
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Error as exc:
            pytest.skip(f"no browser: {str(exc)[:80]}")
        shown = browser.new_page(viewport={"width": 390, "height": 844}, locale="es-ES")
        shown.add_init_script("localStorage.setItem('hub.offline', '1')")
        yield shown
        browser.close()


@pytest.fixture
def line(family):  # noqa: F811
    _reader, hub, desk = _desk(family)
    server = make_server(hub, port=0)                                             # the Hub believes it is at the port of the line
    threading.Thread(target=lambda: server.serve_forever(poll_interval=0.05), daemon=True).start()
    out = Line(server.server_port, hub.config.port)
    out.hub, out.desk, out.server = hub, desk, server
    yield out
    out.sock.close()
    server.shutdown()


def test_the_desk_opens_without_a_connection_and_decisions_leave_later(line, page):
    page.goto(ui_url(line.hub, "/#hub/desk"))
    page.wait_for_selector("text=Café")
    page.wait_for_function("navigator.serviceWorker.controller", timeout=60000)
    page.reload()                                                                  # from here on the worker sees what the page asks
    page.wait_for_selector("text=Café")
    page.wait_for_function("caches.match('/api/things?limit=20000').then(() => caches.keys()).then((k) => k.length >= 2)")
    line.up = False
    page.reload()
    page.wait_for_selector("text=Café")
    page.wait_for_selector(".pg-away >> text=Sin conexión")
    said = page.evaluate("""(uri) => fetch('/api/desk/place', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({uris: [uri], title: 'Cocina'})})
        .then(async (r) => [r.status, await r.json()])""", A)
    assert said[0] == 202 and said[1]["queued"] is True and not line.desk.desk()["projects"]
    page.wait_for_selector(".pg-away >> text=1 por enviar")
    line.up = True
    page.evaluate("hoardOffline.flush()")
    assert [p["title"] for p in line.desk.desk()["projects"]] == ["Cocina"]
    page.wait_for_function("!document.querySelector('.pg-away')")
    assert page.evaluate("hoardOffline.waiting()") == []


def test_a_decision_that_arrives_twice_is_done_once(line):
    url, headers = line.hub.config.url, {**ui_headers(line.hub), "X-Hoard-Once": "b1f0c2d4-0000-4000-8000-0123456789ab"}
    first, again = (http(url + "/api/desk/project", {"title": "Reforma"}, headers) for _ in range(2))
    assert first[0] == again[0] == 200 and first[1]["project"] == again[1]["project"]
    assert len(line.desk.desk()["projects"]) == 1
    assert http(url + "/api/desk/project", {"title": "Reforma"}, {**headers, "Origin": "http://otro.sitio", "Sec-Fetch-Site": "cross-site"})[0] == 403


def test_the_phone_can_install_it(line):
    status, manifest = http(line.hub.config.url + "/manifest.webmanifest")
    assert status == 200 and manifest["start_url"] == "/" and {i["sizes"] for i in manifest["icons"]} >= {"128x128", "512x512"}
    assert wait_for(lambda: ("share_target" in manifest) == (line.hub.facet("capture") is not None))


def test_a_page_of_the_build_that_is_kept_does_not_ask_for_its_files_again(line, page, monkeypatch):
    from playwright.sync_api import Request
    if not hasattr(Request, "service_worker"):
        pytest.skip("this Playwright does not tell which requests are the worker's")
    page.goto(ui_url(line.hub, "/#hub/desk"))
    page.wait_for_function("navigator.serviceWorker.controller", timeout=60000)
    page.reload()
    page.wait_for_selector("text=Café")
    asked = []
    page.context.on("request", lambda r: asked.append(r.url) if r.service_worker and "/ui/" in r.url and r.url.endswith(".js") else None)
    page.reload()
    page.wait_for_selector("text=Café")
    assert not [u for u in asked if u.endswith(("/app.js", "/navigation.js", "/desk_page.js"))]
    monkeypatch.setattr(offline, "build", lambda: "another")                       # the Hub was updated: nothing of the old one is mixed in
    page.reload()
    page.wait_for_selector("text=Café")
    assert [u for u in asked if u.endswith("/navigation.js")]


def test_a_page_newer_than_the_kept_files_waits_for_its_own(line, page, monkeypatch, tmp_path):
    page.goto(ui_url(line.hub, "/#hub/desk"))
    page.wait_for_function("navigator.serviceWorker.controller", timeout=60000)
    page.reload()
    page.wait_for_selector("text=Café")
    handler, worker, serve = line.server.RequestHandlerClass, offline.serve("/sw.js"), offline.serve
    file, newer = handler._file, tmp_path / "navigation.js"

    def slow(self, path, cache=False):                                             # longer than what a kept answer is worth waiting for
        if os.path.basename(path) == "navigation.js":
            newer.write_text(open(path, encoding="utf-8").read() + "\nwindow.newer = 1;\n", encoding="utf-8")
            time.sleep(4.5)
            path = str(newer)
        return file(self, path, cache)

    monkeypatch.setattr(handler, "_file", slow)
    monkeypatch.setattr(offline, "serve", lambda path, **k: worker if path == "/sw.js" else serve(path, **k))      # the next worker has not come yet
    monkeypatch.setattr(offline, "build", lambda: "another")
    page.reload()
    page.wait_for_selector("text=Café")
    assert page.evaluate("window.newer") == 1
    line.up = False                                                                # and without a network, the old page with the old files
    page.reload()
    page.wait_for_selector("text=Café")
    assert page.evaluate("window.newer") is None
