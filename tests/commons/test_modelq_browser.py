"""modelq.js in a page of an app: which requests go with the person's turn, and what the page says while one waits."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from hoard_link import fam_gestures, modelq                                       # noqa: E402

PAGE = """<!doctype html><html lang="%s"><head><title>Demo</title></head><body><button id="b">Resumir</button><button id="x">Resumir</button><button id="j">Indexar</button>%s
<script>
 b.onclick = () => fetch('/api/summary', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).then((r) => r.json()).then((d) => { window.done = d; }, () => {});
 x.onclick = () => { const r = new XMLHttpRequest(); r.open('POST', '/api/summary'); r.onload = () => { window.done = 1; }; r.send('{}'); };
 j.onclick = () => fetch(new Request('/api/index', { method: 'POST', headers: { 'X-Mine': '1' }, body: '{}' }));
 fetch('/api/list');
</script><script type="module" src="/api/family/gestures.js"></script></body></html>"""


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            chrome = p.chromium.launch(channel="chrome")
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"no browser: {exc}")
        yield chrome
        chrome.close()


@pytest.fixture
def app():
    s = {"asked": [], "looks": 0, "calls": {}, "stopped": [], "hold": 2.5, "spot": "", "lang": "es"}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # noqa: D102
            pass

        def _send(self, body, kind="application/json"):
            body = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _note(self, path):
            s["asked"].append((path, self.headers.get("X-Hoard-Turn") or "", self.headers.get("X-Mine")))

        def _hold(self, ticket, task, seconds):
            turn = self.headers.get("X-Hoard-Turn") or ""
            s["calls"][ticket] = {"ticket": ticket, "task": task, "title": "", "class": "person", "turn": turn, "state": "waiting", "place": 3, "eta_s": 40, "es": "Tercero, 40 s", "en": "Third, 40 s"}
            end = time.time() + seconds
            while time.time() < end and ticket in s["calls"]:
                time.sleep(0.05)
            s["calls"].pop(ticket, None)

        def do_GET(self):  # noqa: N802
            path = urlsplit(self.path).path
            if path == fam_gestures.INFO_PATH:
                return self._send(fam_gestures.describe({"id": "demo"}, "demo", "Demo"))
            if path == modelq.WAITS_PATH:
                s["looks"] += 1
                return self._send({"ok": True, "waits": list(s["calls"].values())})
            if packed := fam_gestures.serve_file(path):
                return self._send(packed[0], packed[1])
            if path.startswith("/api/family/"):
                return self._send({"ok": True, "items": [], "apps": []})
            if path.startswith("/api/"):
                self._note(path)
                return self._send({"ok": True})
            return self._send((PAGE % (s["lang"], s["spot"])).encode(), "text/html; charset=utf-8")

        def do_POST(self):  # noqa: N802
            path = urlsplit(self.path).path
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
            if path == modelq.CANCEL_PATH:
                s["stopped"].append(body["ticket"])
                s["calls"].pop(body["ticket"], None)
                return self._send({"ok": True})
            if path.startswith("/api/family/"):
                return self._send({"ok": True})
            self._note(path)
            if path == "/api/index":                                              # it answers at once and goes on by itself
                threading.Thread(target=self._hold, args=("q_job", "index", 3.0), daemon=True).start()
                time.sleep(0.1)
                return self._send({"ok": True})
            self._hold("q_1", "summary", s["hold"])
            return self._send({"ok": True})

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    s["url"] = f"http://127.0.0.1:{server.server_port}"
    yield s
    server.shutdown()
    server.server_close()


def opened(browser, app, **more):
    page = browser.new_page(**more)
    page.goto(app["url"] + "/")
    page.wait_for_function("window.hoardModel && window.hoardGestures?.toast")
    page.wait_for_timeout(200)
    return page


def test_what_is_asked_after_a_click_goes_with_a_turn_and_the_page_says_the_place(browser, app):
    page = opened(browser, app)
    assert app["asked"] == [("/api/list", "", None)] and page.evaluate("window.hoardModel.turn()") == "", "what the page asks by itself is not asked by anybody"
    page.locator("#b").click()
    page.get_by_text("Tercero, 40 s").wait_for(timeout=4000)
    path, turn, _ = app["asked"][-1]
    assert path == "/api/summary" and turn.startswith("page.demo.") and modelq.turn_age(turn) < 30
    page.wait_for_function("window.done")
    page.get_by_text("Tercero, 40 s").wait_for(state="detached", timeout=4000)
    looks = app["looks"]
    page.wait_for_timeout(8500)
    quiet = app["looks"]
    page.wait_for_timeout(2500)
    assert app["looks"] == quiet >= looks, "with nothing in the line nobody looks at it"
    page.evaluate("fetch('/api/list')")
    page.wait_for_timeout(200)
    assert app["asked"][-1] == ("/api/list", "", None), "and later on it is the page again"
    page.evaluate("dispatchEvent(new Event('hoard-heard')); fetch('/api/list')")
    page.wait_for_timeout(200)
    assert app["asked"][-1][1].startswith("page.demo."), "somebody has said it out loud: with the hands free there is no click"
    page.close()


def test_stopping_it_stops_it_in_the_server(browser, app):
    app["hold"] = 30
    page = opened(browser, app)
    page.locator("#x").click()
    page.get_by_text("Tercero, 40 s").wait_for(timeout=4000)
    page.get_by_role("button", name="Cancelar").click()
    page.wait_for_function("window.done", timeout=3000)
    assert app["stopped"] == ["q_1"] and app["asked"][-1][1].startswith("page.demo.")
    page.close()


def test_a_job_that_was_left_running_is_said_where_the_app_wants_it(browser, app):
    app.update(spot='<p><hoard-wait task="index"></hoard-wait></p>', lang="en")
    page = opened(browser, app, viewport={"width": 390, "height": 700})
    spot = page.locator("hoard-wait")
    assert not spot.is_visible() and spot.bounding_box() is None, "empty, it takes no room"
    page.locator("#j").click()
    page.wait_for_function("document.querySelector('hoard-wait').shadowRoot.textContent.includes('Third, 40 s')", timeout=6000)
    assert app["asked"][-1][2] == "1" and app["asked"][-1][1], "the headers the app had are still there"
    said = page.evaluate("[...document.querySelector('hoard-gestures').shadowRoot.querySelectorAll('.h-toast')].map((n) => n.textContent)")
    assert not any('Third' in text for text in said), said
    spot.get_by_role("button", name="Cancel").click()
    page.wait_for_function("document.querySelector('hoard-wait').hidden", timeout=4000)
    assert app["stopped"] == ["q_job"]
    page.close()
