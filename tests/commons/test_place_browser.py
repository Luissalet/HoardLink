"""place.js in a page of an app: what it notes on leaving a thing and what it says on coming back."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from hoard_link import fam_gestures                                               # noqa: E402

PAGE = """<!doctype html><html lang="es"><head><title>Demo</title>%s</head><body><h1>El desván</h1><textarea id="t">Subió al desván. Hacía frío.</textarea>
<hoard-place uri="hoard://demo/chapter/9"></hoard-place><script type="module" src="/api/family/gestures.js"></script></body></html>"""
OWN = """<script type="module">
import { track } from '/api/family/place.js';
const t = document.getElementById('t');
window.stop = track('hoard://demo/chapter/9', { title: 'El desván', settle: 50, text: () => t.value, where: () => 'La escalera', view: () => ({ at: t.selectionStart }), restore: (v) => { window.went = v; } });
</script>"""
CARD = {"ok": True, "uri": "hoard://demo/chapter/9", "title": "El desván", "days": 12.2, "last": {"at": 5, "by": "me", "text": {"es": "Escribiste 412 palabras", "en": "You wrote 412 words"}, "quote": "Arriba no había nadie."},
        "left": [{"text": {"es": "2 cambios propuestos por decidir", "en": "2 proposed changes to decide"}, "kind": "proposal"}], "since": [], "place": {"view": {"at": 7}, "line": ""},
        "beside": [{"uri": "hoard://demo/person/1", "title": "Inés"}, {"uri": "hoard://demo/link/2", "title": "Faros"}], "chat": None}


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            chromium = p.chromium.launch()
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"no browser: {exc}")
        yield chromium
        chromium.close()


@pytest.fixture
def app():
    said: list[tuple[str, dict]] = []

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

        def do_GET(self):  # noqa: N802
            path = urlsplit(self.path).path
            if path == fam_gestures.INFO_PATH:
                return self._send(fam_gestures.describe({"id": "demo", "x-family": {"open": [{"uri": "hoard://demo/chapter/{id}", "path": "/c/{id}"}]}}, "demo", "Demo"))
            if packed := fam_gestures.serve_file(path):
                return self._send(packed[0], packed[1])
            if path.startswith(fam_gestures.HUB_PATH):
                assert fam_gestures.GET_ALLOWED.fullmatch(path.removeprefix(fam_gestures.HUB_PATH)), path
                return self._send(CARD if path.endswith("/api/places") else {"ok": True, "items": [], "apps": []})
            return self._send((PAGE % (OWN if path == "/own" else "")).encode(), "text/html; charset=utf-8")

        def do_POST(self):  # noqa: N802
            path = urlsplit(self.path).path.removeprefix(fam_gestures.HUB_PATH)
            assert fam_gestures.POST_ALLOWED.fullmatch(path), path
            said.append((path, json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")))
            self._send({"ok": True})

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", said
    server.shutdown()
    server.server_close()


def test_it_notes_what_was_written_and_goes_back_there(browser, app):
    url, said = app
    page = browser.new_page()
    page.goto(url + "/own")
    page.wait_for_function("window.went && window.went.at === 7")                          # nobody had touched it: back where it was
    page.wait_for_timeout(120)
    page.locator("#t").click()
    page.keyboard.press("Control+End")
    page.keyboard.type(" Contó los escalones: dieciséis.\n- [ ] Revisar la llave")
    page.evaluate("window.stop()")
    page.wait_for_function("true")
    page.wait_for_timeout(300)
    path, body = said[-1]
    assert path == "/api/places" and body["uri"] == "hoard://demo/chapter/9" and body["title"] == "El desván"
    assert body["did"]["words"] == 7 and "Revisar la llave" in body["did"]["quote"] and body["did"]["where"] == "La escalera"
    assert body["left"] == ["Revisar la llave"] and body["view"]["at"] > 7 and body["end"] >= body["start"]
    page.close()


def test_the_line_says_where_it_was_and_opens_what_was_beside(browser, app):
    url, said = app
    page = browser.new_page()
    page.goto(url + "/own")
    line = page.locator("hoard-place")
    line.get_by_text("Hace 12 días: escribiste 412 palabras.").wait_for()
    assert "Arriba no había nadie." in line.evaluate("n => n.shadowRoot.textContent") and "Te quedaba: 2 cambios propuestos por decidir." in line.evaluate("n => n.shadowRoot.textContent")
    page.evaluate("window.went = null")
    line.get_by_role("button", name="Volver ahí").click()
    page.wait_for_function("window.went && window.went.at === 7")
    line.get_by_role("button", name="Abrir lo de al lado").click()
    page.wait_for_timeout(200)
    assert said[-1] == ("/api/places/open", {"uri": "hoard://demo/chapter/9", "only": ["hoard://demo/person/1", "hoard://demo/link/2"], "mode": "window"})
    line.get_by_role("button", name="Cerrar").click()
    assert not line.is_visible()
    page.close()


def test_a_page_that_says_nothing_is_noted_by_its_address(browser, app):
    url, said = app
    page = browser.new_page()
    page.goto(url + "/c/77")
    page.wait_for_function("window.hoardPlace && window.hoardGestures.page")
    page.wait_for_timeout(300)
    for _ in range(3):                                                                       # some time on it, without waiting for it
        page.evaluate("Date.now = ((f) => () => f() + 20000 * (window.n = (window.n || 0) + 1))(Date.now)")
        page.mouse.click(5, 5)
    page.evaluate("window.dispatchEvent(new Event('pagehide'))")
    page.wait_for_timeout(300)
    body = [b for p, b in said if p == "/api/places"][-1]
    assert body["uri"] == "hoard://demo/chapter/77" and body["title"] == "El desván" and "did" not in body and body["spent_s"] >= 5
    page.close()


def test_what_changed_between_two_texts(browser, app):
    page = browser.new_page()
    page.goto(app[0] + "/own")
    got = page.evaluate("""async () => { const { changed, unfinished } = await import('/api/family/place.js');
      return [changed('Uno dos. Tres cuatro.', 'Uno dos. Tres nuevo cuatro.'), changed('Uno dos. Tres.', 'Uno dos.'), changed('a', 'a'), unfinished('# Uno\\ntexto\\n# Dos\\n\\n# Tres\\nTODO: la fecha\\n[completar: precio]')]; }""")
    assert got[0] == {"words": 1, "quote": "Tres nuevo cuatro."} and got[1]["words"] == -1 and got[2] is None
    assert got[3] == ["Sin escribir: Dos", "la fecha", "precio"]
    page.close()
