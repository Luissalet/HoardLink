"""«What is already known» (hoard_link.fam_known, its Node twin and the <hoard-known> element), against a toy hub and a toy
app. All data is invented."""
from __future__ import annotations

import json
import subprocess
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from hoard_link import fam_known, fam_related, family
from hoard_link.known_element import KNOWN_JS
from hoard_link.related_element import RELATED_JS
from tests.commons.jsrun import JS_DIR, node
from tests.commons.test_related_browser import browser  # noqa: F401 (fixture)

TEXT = "Ada Rivas pide el folleto con un presupuesto de 3.200 euros."
ANSWER = {"ok": True, "title": "Propuesta", "took_ms": 3,
          "names": [{"name": "Ada Rivas", "uri": "hoard://mopple/entity/1", "kind": "person", "line": "Dirige el estudio.", "spans": [[0, 9]],
                     "facts": [{"label": "vive en", "value": "Gijón", "since": None, "was": []}], "uris": [{"uri": "hoard://people/person/5", "app": "people", "title": "Ada Rivas"}]}],
          "facts": [], "links": [], "mentions": [], "ahead": [], "notes": [],
          "differs": [{"label": "budget", "name": "Presupuesto", "unit": "€", "here": {"shown": "3.200 euros", "value": 3200.0, "quote": TEXT}, "agree": [],
                       "there": [{"uri": "hoard://hermes/thread/9", "title": "Presupuesto aprobado", "app": "hermes", "when": "2026-01-11", "shown": "2.950 euros",
                                  "value": 2950.0, "quote": "Aprobado con 2.950 euros."}]}]}


class Memory:
    """A hub whose memory answers ``mopple_known``, ``mopple_note`` and ``mopple_settle``, and the page of an app."""

    def __init__(self):
        self.calls, self.up, self.page = [], True, ""
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, body, kind="application/json"):
                data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802
                files = {"/": (outer.page, "text/html; charset=utf-8"), "/api/family/known.js": (KNOWN_JS, "application/javascript"),
                         "/api/family/related.js": (RELATED_JS, "application/javascript")}
                if self.path in files:
                    return self._send(200, *files[self.path])
                if self.path.startswith("/api/family/related?"):
                    return self._send(200, {"ok": True, "items": [], "apps": [], "terms": []})
                return self._send(404, {})

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                routes = {"/api/family/known": "mopple_known", "/api/family/known/note": "mopple_note", "/api/family/known/settle": "mopple_settle"}
                hub = self.path == "/api/apps/mopple/call"
                tool, args = (body.get("tool"), body.get("arguments")) if hub else (routes.get(self.path), body)
                outer.calls.append((tool, args))
                if not outer.up:
                    return self._send(502, {"ok": False, "error": "not reachable", "kind": "app_down"})
                result = {"mopple_known": ANSWER, "mopple_note": {"ok": True, "note": {"uri": "hoard://mopple/note/n", "title": "Nota"}},
                          "mopple_settle": {"ok": True}}.get(tool, {"ok": False})
                return self._send(200, {"ok": True, "result": result} if hub else result)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"


@pytest.fixture
def memory(monkeypatch):
    toy = Memory()
    monkeypatch.setattr(family, "_hub", lambda: toy.url)
    fam_known.forget()
    yield toy
    toy.server.shutdown()
    toy.server.server_close()


def test_the_answer_is_kept_until_something_is_added(memory):
    first = fam_known.known(uri="hoard://cicero/deck/1", title="Propuesta", text=TEXT)
    assert first["names"][0]["name"] == "Ada Rivas"
    assert fam_known.known(uri="hoard://cicero/deck/1", title="Propuesta", text=TEXT)["cached"]
    assert memory.calls == [("mopple_known", {"uri": "hoard://cicero/deck/1", "title": "Propuesta", "text": TEXT, "lang": "es", "limit": 6})]
    assert fam_known.note("hoard://cicero/deck/1", "Quitar la hoja 4")["note"]["title"] == "Nota"
    assert "cached" not in fam_known.known(uri="hoard://cicero/deck/1", title="Propuesta", text=TEXT)


def test_a_memory_that_is_down_and_a_question_with_nothing_to_ask(memory):
    memory.up = False
    assert fam_known.known(title="Propuesta") == {"ok": False, "reason": "memory_unavailable", "error": "not reachable"}
    assert fam_known.known() == {"ok": False, "reason": "no_query"}


def test_an_app_with_related_items_has_the_routes_with_its_own_rules(memory):
    pytest.importorskip("fastapi")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    fam_related.install_fastapi(app, scope=lambda request: fam_related.DECLINE if request.headers.get("x-private") else {"sphere": "work"})
    client = TestClient(app)
    assert client.post("/api/family/known", json={"title": "Propuesta"}).json()["ok"]
    assert memory.calls[-1][1]["scope"] == {"sphere": "work", "project": None, "world": None}
    assert client.post("/api/family/known", json={"title": "Otra"}, headers={"x-private": "1"}).json() == {"ok": False, "reason": "declined"}
    assert client.get("/api/family/known.js").text == KNOWN_JS


@pytest.mark.skipif(not node(), reason="node is not installed")
def test_the_node_twin_asks_the_same(memory, tmp_path):
    script = textwrap.dedent(f"""
        import {{ configure }} from {json.dumps((JS_DIR.parent / "hoard-link.js").as_uri())};
        import {{ known, note }} from {json.dumps((JS_DIR / "fam-known.js").as_uri())};
        configure({{ app: "links", hub: {json.dumps(memory.url)}, dataDir: {json.dumps(str(tmp_path))}, tokenFile: {json.dumps(str(tmp_path / "mcp-token"))} }});
        const a = await known({{ uri: "hoard://links/link/1", title: " Una  página ", text: "Ada Rivas" }});
        const b = await known({{ uri: "hoard://links/link/1", title: "Una página", text: "Ada Rivas" }});
        const c = await note("hoard://links/link/1", "Leer");
        process.stdout.write(JSON.stringify([a.ok, b.cached, c.note.title]));
    """)
    file = tmp_path / "twin.mjs"
    file.write_text(script, encoding="utf-8")
    done = subprocess.run([node(), str(file)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    got = json.loads(done.stdout)
    assert got == [True, True, "Nota"]
    assert memory.calls[0] == ("mopple_known", {"uri": "hoard://links/link/1", "title": "Una página", "text": "Ada Rivas", "lang": "es", "limit": 6})


def test_the_node_copy_of_the_element_is_the_same():
    assert (JS_DIR / "known.js").read_text(encoding="utf-8") == KNOWN_JS


def _page(browser, memory, element):  # noqa: F811
    memory.page = f"""<!doctype html><html lang="es"><meta charset="utf-8"><body style="background:#212120;color:#eee"><p id="body">Ada <b>Rivas</b> pide el folleto con
        un presupuesto de 3.200 euros.</p>{element}<script type="module" src="/api/family/related.js"></script>
        <script type="module" src="/api/family/known.js"></script></body></html>"""
    page = browser.new_page(viewport={"width": 420, "height": 800})
    page.goto(memory.url)
    return page


def test_the_related_panel_shows_what_is_known_and_marks_names_without_touching_the_text(browser, memory):  # noqa: F811
    page = _page(browser, memory, '<hoard-related uri="hoard://cicero/deck/1" item-title="Propuesta" text-from="#body"></hoard-related>')
    known = page.locator("hoard-related hoard-known")
    known.locator("section.differs").wait_for()
    assert page.evaluate("CSS.highlights.get('hoard-known').size") == 1
    assert page.evaluate("[...CSS.highlights.get('hoard-known')][0].toString()") == "Ada Rivas"
    assert page.locator("#body").inner_html().startswith("Ada <b>Rivas</b> pide")
    page.locator("#body b").hover()
    card = known.locator(".card")
    card.wait_for()
    assert "Dirige el estudio." in card.inner_text() and "Gijón" in card.inner_text()
    page.close()


def test_a_note_and_a_settled_figure_are_sent_and_shown(browser, memory):  # noqa: F811
    page = _page(browser, memory, '<hoard-known uri="hoard://cicero/deck/1" item-title="Propuesta" text-from="#body"></hoard-known>')
    known = page.locator("hoard-known")
    known.get_by_role("button", name="Vale este 2.950 euros").click()
    known.locator(".old", has_text="3.200 euros").wait_for()
    tool, sent = memory.calls[-1]
    assert (tool, sent["value"], sent["uris"]) == ("mopple_settle", "2.950 euros", ["hoard://cicero/deck/1", "hoard://hermes/thread/9"])
    known.get_by_role("button", name="Apuntar algo").click()
    known.locator("textarea").fill("Pedir el plano")
    known.locator("textarea").press("Control+Enter")
    known.get_by_role("button", name="Pedir el plano").wait_for()
    assert memory.calls[-1] == ("mopple_note", {"uri": "hoard://cicero/deck/1", "text": "Pedir el plano", "about": "Propuesta"})
    page.close()


def test_an_empty_answer_takes_no_room(browser, memory, monkeypatch):  # noqa: F811
    monkeypatch.setitem(globals(), "ANSWER", {"ok": True, "names": [], "facts": [], "differs": [], "links": [], "mentions": [], "ahead": [], "notes": []})
    page = _page(browser, memory, '<hoard-known item-title="Nada" text-from="#body"></hoard-known>')
    page.wait_for_function("document.querySelector('hoard-known').state === 'empty'")
    assert page.locator("hoard-known").bounding_box() is None
    page.close()
