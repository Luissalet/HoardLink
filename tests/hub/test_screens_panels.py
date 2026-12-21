"""The process that draws the ambient views (``shell/panels.cjs``) with the real Electron, over a real Hub: one window for
each panel, in its place, without focus or GPU; it follows the Hub and ends with it."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import urllib.request
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import pytest

from hoard_link.hub import desktop
from hoard_link.hub.screens import PANELS_ID, ScreensFacet
from hoard_link.hub.screens_layer import SimLayer
from hoard_link.hub.server import make_server

from .conftest import free_port
from .test_screens import hub, mon  # noqa: F401
from .test_screens_browser import until

sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def drawn(hub):  # noqa: F811
    """A Hub with two monitors, and the panels' process looked at through its debugging port."""
    exe = os.environ.get("HOARD_WINDOW_TEST_ELECTRON") or (desktop.find_shell() or ("",))[0]
    if not exe:
        pytest.skip("Install the window shell or set HOARD_WINDOW_TEST_ELECTRON to run the native test")
    layer = SimLayer([mon("D1", "AAA-0001-1", "p1", (0, 0, 1280, 768), primary=True), mon("D2", "AAA-0001-2", "p2", (1280, 0, 720, 1280))])
    f = ScreensFacet(hub, layer=layer)
    hub.facets = [f if x.id == "screens" else x for x in hub.facets]
    hub._facets_by_id["screens"] = f
    f._see()
    f._keep_shell = lambda: None                 # here it is the test that starts it
    server = make_server(hub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    f.save({"mode": "todo", "monitors": {"m1": ["dia"], "m2": [{"what": "sparks", "area": "top"}, {"what": "faustus", "area": "bottom"}]}, "wait": True})
    port, profile = free_port(), desktop.profile_dir(hub.config.profiles_dir, PANELS_ID)
    env = {k: v for k, v in os.environ.items() if k != "ELECTRON_RUN_AS_NODE" and not k.startswith("MALLOC_")}
    flags = [] if os.name == "nt" else ["--no-sandbox", *([] if os.environ.get("DISPLAY") else ["--ozone-platform=headless"])]
    process = subprocess.Popen([exe, *flags, f"--remote-debugging-port={port}", desktop.SHELL_DIR, f"--hoard-panels={hub.config.url}", f"--user-data-dir={profile}"],
                               env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with sync_api.sync_playwright() as p:
        browser = None
        deadline = time.monotonic() + 25
        while browser is None:
            try:
                browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            except sync_api.Error:
                if time.monotonic() > deadline or process.poll() is not None:
                    process.kill()
                    pytest.skip("this Electron does not start here")
                time.sleep(.3)

        def keys():
            """The panels there are, asked to the process itself."""
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as answer:
                    return {parse_qs(urlsplit(t["url"]).query)["key"][0] for t in json.load(answer) if "/ambient/" in t["url"]}
            except OSError:
                return None

        def page(key):
            return next(pg for c in browser.contexts for pg in c.pages if f"key={key}" in pg.url)

        yield f, layer, process, keys, page
    if process.poll() is None:
        process.kill()
    process.wait(10)
    server.shutdown()
    server.server_close()


def test_the_panels_follow_the_hub(drawn):
    f, layer, process, keys, page_of = drawn
    assert until(lambda: keys() == {"m1.0", "m2.0", "m2.1"}, 20)
    for key in sorted(keys()):
        page = page_of(key)
        page.wait_for_function("document.documentElement.dataset.ready === '1'", timeout=15000)
        panel = next(p for p in f.panels() if p["key"] == key)
        assert page.evaluate("[innerWidth, innerHeight]") == panel["rect"][2:]
        assert page.evaluate("document.documentElement.lang") == "es"
        assert page.evaluate("!document.createElement('canvas').getContext('webgl')")          # nothing here can wake the GPU
    first = page_of("m1.0")
    assert "Nada vence" in first.inner_text("#view")
    # the light of every page goes out at once, and comes back
    f.dark(True)
    first.wait_for_function("document.documentElement.hasAttribute('data-off')", timeout=5000)
    f.dark(False)
    first.wait_for_function("!document.documentElement.hasAttribute('data-off')", timeout=5000)
    # a write from a view has a session of the Hub: «Quitar» on the bar takes it away and its window closes
    first.mouse.move(300, 300)
    first.mouse.move(340, 320)
    first.click("#bar >> text=Quitar")
    assert until(lambda: keys() == {"m2.0", "m2.1"}, 10)
    # its monitor goes and comes back
    gone = layer.unplug("D2")
    f.monitors_changed(layer.monitors())
    assert until(lambda: keys() == set(), 10) and process.poll() is None
    layer.plug(replace(gone, handle="D7"))
    f.monitors_changed(layer.monitors())
    assert until(lambda: keys() == {"m2.0", "m2.1"}, 10)
    # the Hub says goodbye
    f.hub.lifecycle = type("Life", (), {"action": "stop"})()
    f.close()
    assert until(lambda: process.poll() is not None, 10)
