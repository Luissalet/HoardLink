"""«Family links» (``hoardLinks.enhance`` / ``<hoard-links>``) in a headless browser against a toy app server.

The toy server plays an app: it serves a page, the script (``URI_LINKS_JS``) and the three routes the script calls
(``GET /api/family/open``, ``POST /api/family/open`` and ``GET /api/family/open/describe``), answering what each test
sets. Invented data only."""
from __future__ import annotations

import html
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from hoard_link.uri_links_element import URI_LINKS_JS

THEME = Path(__file__).resolve().parents[2] / "hoard_link" / "ui" / "hoard-theme.css"
TITLES = {"hoard://kafka/document/41": ("Kafka's Hoard", "Lease renewal 2026"),
          "hoard://links/link/7": ("Links's Hoard", "Lease guide"),
          "hoard://talos/digest/meeting-3": ("Talos's Hoard", "Flat meeting")}


def resolved(q, **over):
    uri = q.get("uri", [""])[0]
    app = uri.split("/")[2]
    body = {"ok": True, "uri": uri, "locator": q.get("locator", [None])[0], "app": app,
            "app_name": TITLES.get(uri, (app.capitalize() + "'s Hoard",))[0], "state": "running", "action": "open",
            "url": f"http://127.0.0.1:5200/#/{app}/{uri.rsplit('/', 1)[-1]}", "exact": True, "via": "hub",
            "note": None, "reason": "pattern"}
    body.update(over)
    return body


class App:
    def __init__(self):
        self.page = ""
        self.resolve = lambda q: (200, resolved(q))
        self.open = lambda body: (200, {"ok": True, "opened": True, "mode": "window", "status": 200})
        self.describe_delay = 0.0
        self.requests: list[tuple[str, str, object]] = []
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
                try:
                    self.wfile.write(data)
                except OSError:
                    pass

            def do_GET(self):  # noqa: N802
                url = urlsplit(self.path)
                q = parse_qs(url.query)
                if url.path == "/":
                    return self._send(200, outer.page, "text/html; charset=utf-8")
                if url.path == "/uri-links.js":
                    return self._send(200, URI_LINKS_JS, "application/javascript; charset=utf-8")
                if url.path == "/theme.css":
                    return self._send(200, THEME.read_text(encoding="utf-8"), "text/css; charset=utf-8")
                if url.path == "/api/family/open":
                    outer.requests.append(("GET", url.path, q))
                    return self._send(*outer.resolve(q))
                if url.path == "/api/family/open/describe":
                    outer.requests.append(("GET", url.path, q))
                    time.sleep(outer.describe_delay)
                    uri = q.get("uri", [""])[0]
                    app = uri.split("/")[2]
                    name, title = TITLES.get(uri, (None, None))
                    return self._send(200, {"ok": True, "uri": uri, "app": app, "kind": uri.split("/")[3],
                                            "id": uri.split("/", 4)[-1], "locator": None, "title": title,
                                            "app_name": name, "known": bool(title),
                                            "reason": None if title else "not_found"})
                return self._send(404, {"error": "not found"})

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                outer.requests.append(("POST", self.path, body))
                return self._send(*outer.open(body))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/"

    def calls(self, method, path):
        return [r[2] for r in self.requests if r[0] == method and r[1] == path]

    def posts(self):
        return self.calls("POST", "/api/family/open")

    def described(self):
        return [q["uri"][0] for q in self.calls("GET", "/api/family/open/describe")]


def page_html(body, *, theme=False, lang="es", script="", root=True):
    head = '<link rel="stylesheet" href="/theme.css">' if theme else (
        "<style>body{margin:0;padding:24px;font:16px/1.6 system-ui,sans-serif;background:#fbfbf8;color:#1d2327}</style>")
    wrap = f"<hoard-links id=root>{body}</hoard-links>" if root else body
    return f"""<!doctype html><html lang="{lang}" data-hoard-app="kafka"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Fixture</title>{head}
<style>main{{max-width:760px;margin:0 auto;padding:16px}}</style></head>
<body><main>{wrap}</main>
<script>window.opened=[];window.copies=[];window.events=[];window.tabs=[];
window.open=(u,t,f)=>{{window.tabs.push(u);return null}};
addEventListener('hoard-link-open',e=>{{window.opened.push(e.detail);if(window.cancelOpen)e.preventDefault()}});
addEventListener('hoard-link-copy',e=>window.events.push(e.detail));
addEventListener('copy',e=>window.copies.push(e.clipboardData.getData('text/plain')));</script>
<script type="module">import {{ enhance }} from '/uri-links.js'; window.enhance = enhance; {script} window.ready = true;</script>
</body></html>"""


@pytest.fixture(scope="module")
def browser():
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as pw:
        try:
            chrome = pw.chromium.launch(headless=True)
        except Exception:  # noqa: BLE001 - the bundled browser is missing: use the installed Chrome
            chrome = pw.chromium.launch(channel="chrome", headless=True)
        yield chrome
        chrome.close()


@pytest.fixture
def app():
    toy = App()
    yield toy
    toy.server.shutdown()
    toy.server.server_close()


def open_page(browser, app, body, *, width=900, height=800, scheme="light", **options):
    app.page = page_html(body, **options)
    context = browser.new_context(viewport={"width": width, "height": height}, reduced_motion="reduce",
                                  color_scheme=scheme, permissions=["clipboard-read", "clipboard-write"])
    page = context.new_page()
    page.goto(app.url)
    page.wait_for_function("window.ready === true")
    return page


def links(page):
    return page.eval_on_selector_all(".hoard-uri", "els => els.map(a => [a.dataset.hoardUri, a.dataset.hoardLocator || null,"
                                                   " a.textContent, a.dataset.state])")


def wait_known(page, count):
    page.wait_for_function(f"document.querySelectorAll('.hoard-uri[data-state=known]').length >= {count}")


MIXED = """<p id=p1>Lee hoard://kafka/document/41#page:3, y también hoard://links/link/7.</p>
<pre id=pre>hoard://kafka/document/41</pre><p>En <code>hoard://links/link/7</code> no.</p>
<textarea id=ta>hoard://kafka/document/41</textarea><div contenteditable id=ce>hoard://links/link/7</div>
<a id=web href="https://example.invalid/">hoard://kafka/document/41</a>
<div data-hoard-links="off">hoard://links/link/7</div>
<p>Ya enlazado: <a id=own href="hoard://talos/digest/meeting-3">hoard://talos/digest/meeting-3</a></p>"""


# ---------------------------------------------------------------------------------------------------------------------
# detection
# ---------------------------------------------------------------------------------------------------------------------

def test_plain_text_becomes_links_and_code_and_editables_are_left_alone(browser, app):
    page = open_page(browser, app, MIXED)
    wait_known(page, 3)
    assert links(page) == [
        ["hoard://kafka/document/41", "page:3", "Kafka · Lease renewal 2026 · page:3", "known"],
        ["hoard://links/link/7", None, "Links · Lease guide", "known"],
        ["hoard://talos/digest/meeting-3", None, "Talos · Flat meeting", "known"]]
    assert page.inner_text("#p1") == "Lee Kafka · Lease renewal 2026 · page:3, y también Links · Lease guide."
    for sel in ("#pre", "code", "#ce", "#web", "[data-hoard-links=off]"):
        assert page.inner_text(sel).startswith("hoard://"), sel
    assert page.input_value("#ta") == "hoard://kafka/document/41"
    assert page.get_attribute("#web", "href") == "https://example.invalid/"
    assert sorted(app.described()) == sorted(TITLES)                # one question per URI
    page.context.close()


def test_label_shows_app_and_type_until_the_title_arrives(browser, app):
    app.describe_delay = 0.8
    page = open_page(browser, app, "<p>Ver hoard://kafka/document/41 y hoard://hypatia/question/q-9</p>")
    assert [l[2] for l in links(page)] == ["kafka · document 41", "hypatia · question q-9"]
    assert {l[3] for l in links(page)} == {"pending"}
    page.wait_for_function("document.querySelectorAll('.hoard-uri[data-state=pending]').length === 0")
    assert links(page) == [["hoard://kafka/document/41", None, "Kafka · Lease renewal 2026", "known"],
                           ["hoard://hypatia/question/q-9", None, "hypatia · question q-9", "unknown"]]
    page.context.close()


def test_titles_are_asked_only_when_the_link_comes_on_screen(browser, app):
    filler = "<p>" + "Texto de relleno sin enlaces. " * 40 + "</p>"
    body = ("<p>Arriba hoard://kafka/document/41 hoard://kafka/document/41 hoard://kafka/document/41</p>"
            + filler * 30 + "<p id=bottom>Abajo hoard://talos/digest/meeting-3</p>")
    page = open_page(browser, app, body)
    wait_known(page, 3)
    time.sleep(0.3)
    assert app.described() == ["hoard://kafka/document/41"]
    assert page.get_attribute("#bottom .hoard-uri", "data-state") == "pending"
    page.locator("#bottom").scroll_into_view_if_needed()
    page.wait_for_function("document.querySelector('#bottom .hoard-uri').dataset.state === 'known'")
    assert app.described() == ["hoard://kafka/document/41", "hoard://talos/digest/meeting-3"]
    page.context.close()


STREAM = ["Mira hoard://kafka/docu", "ment/41#pa", "ge:3 y luego hoard://li", "nks/li", "nk/7", ". Fin."]


@pytest.mark.parametrize("mode", ["append", "rerender"])
def test_text_that_arrives_in_pieces_is_linked_once_whole(browser, app, mode):
    script = """
      const chat = document.getElementById('chat'); window.made = new Set();
      new MutationObserver(() => document.querySelectorAll('.hoard-uri').forEach(a =>
        made.add(a.dataset.hoardUri + '#' + (a.dataset.hoardLocator || '')))).observe(chat, {childList: true, subtree: true});
      window.h = enhance(chat, {settleMs: 150});
      window.stream = async (pieces, mode) => {
        let text = '', node = null;
        for (const piece of pieces) {
          text += piece;
          if (mode === 'append') { if (!node) { node = document.createTextNode(''); chat.firstChild.appendChild(node); } node.appendData(piece); }
          else { chat.firstChild.replaceChildren(document.createTextNode(text)); }
          await new Promise(r => setTimeout(r, 40));
        }
      };"""
    page = open_page(browser, app, "<div id=chat><p></p></div>", script=script, root=False)
    page.evaluate(f"stream({json.dumps(STREAM)}, {json.dumps(mode)})")
    page.wait_for_function("document.querySelectorAll('#chat .hoard-uri').length === 2")
    time.sleep(0.4)
    assert page.evaluate("[...made].sort()") == ["hoard://kafka/document/41#page:3", "hoard://links/link/7#"]
    assert page.evaluate("document.querySelectorAll('#chat .hoard-uri').length") == 2
    assert page.inner_text("#chat").endswith(". Fin.")
    page.context.close()


def test_a_pre_opted_in_is_linked_but_its_code_is_not(browser, app):
    page = open_page(browser, app, '<pre id=on data-hoard-links="on">Mensaje: hoard://kafka/document/41\n'
                                   '<code>hoard://links/link/7</code></pre><pre id=off>hoard://links/link/7</pre>')
    wait_known(page, 1)
    assert [l[0] for l in links(page)] == ["hoard://kafka/document/41"]
    assert page.inner_text("#on code") == "hoard://links/link/7" and page.inner_text("#off") == "hoard://links/link/7"
    page.context.close()


def test_a_widget_shadow_root_that_rerenders_its_answer(browser, app):
    script = """
      class Widget extends HTMLElement {
        constructor() { super(); this.attachShadow({mode: 'open'}).innerHTML = '<div class=fc-transcript></div>'; }
        say(text) { const b = document.createElement('div'); b.className = 'fc-msg';
          this.shadowRoot.firstChild.appendChild(b); return b; }
      }
      customElements.define('toy-chat', Widget);
      const w = document.createElement('toy-chat'); document.getElementById('host').appendChild(w);
      window.h = enhance(w.shadowRoot, {settleMs: 120});
      window.play = async (pieces) => { const b = w.say(); let raw = '';
        for (const p of pieces) { raw += p; const md = document.createElement('p'); md.textContent = raw;
          b.replaceChildren(md); await new Promise(r => setTimeout(r, 30)); } };
      window.shadowLinks = () => [...w.shadowRoot.querySelectorAll('.hoard-uri')].map(a => [a.dataset.hoardUri, a.dataset.state]);
      window.shadowLink = (i) => w.shadowRoot.querySelectorAll('.hoard-uri')[i];
    """
    page = open_page(browser, app, "<div id=host></div>", script=script, root=False)
    page.evaluate(f"play({json.dumps(STREAM)})")
    page.wait_for_function("shadowLinks().length === 2 && shadowLinks().every(l => l[1] === 'known')")
    assert page.evaluate("shadowLinks()") == [["hoard://kafka/document/41", "known"], ["hoard://links/link/7", "known"]]
    assert page.evaluate("!!document.querySelector('toy-chat').shadowRoot.getElementById('hoard-uri-links-style')")
    page.evaluate("shadowLink(1).click()")
    page.wait_for_function("window.opened.length === 1")
    deadline = time.time() + 3
    while not app.posts() and time.time() < deadline:
        time.sleep(0.05)
    assert app.posts() == [{"uri": "hoard://links/link/7", "start": False}]
    page.context.close()


def test_enhance_is_idempotent(browser, app):
    page = open_page(browser, app, "<div id=box><p>Uno hoard://kafka/document/41 dos hoard://links/link/7</p></div>",
                     root=False, script="window.h1 = enhance(document.getElementById('box'));")
    wait_known(page, 2)
    before = page.inner_html("#box")
    same = page.evaluate("const h2 = enhance(document.getElementById('box')); h2.refresh(); h2 === h1")
    page.evaluate("window.hoardLinks.enhance(document.getElementById('box')).refresh()")
    assert same is True and page.inner_html("#box") == before
    assert page.evaluate("document.querySelectorAll('#box .hoard-uri .hoard-uri').length") == 0
    page.context.close()


# ---------------------------------------------------------------------------------------------------------------------
# opening
# ---------------------------------------------------------------------------------------------------------------------

def test_click_opens_the_exact_place_in_the_apps_window(browser, app):
    page = open_page(browser, app, MIXED)
    wait_known(page, 3)
    page.click(".hoard-uri >> nth=0")
    page.wait_for_function("window.opened.length === 1")
    page.wait_for_timeout(200)
    [resolve] = app.calls("GET", "/api/family/open")
    assert resolve == {"uri": ["hoard://kafka/document/41"], "locator": ["page:3"]}
    assert app.posts() == [{"uri": "hoard://kafka/document/41", "start": False, "locator": "page:3"}]
    detail = page.evaluate("window.opened[0]")
    assert detail == {"uri": "hoard://kafka/document/41", "locator": "page:3", "url": "http://127.0.0.1:5200/#/kafka/41",
                      "exact": True, "app": "kafka", "appName": "Kafka's Hoard", "action": "open", "note": None}
    assert page.evaluate("document.querySelector('.hoard-uri-toast').textContent") == ""
    assert page.evaluate("window.tabs") == [] and page.url == app.url
    page.context.close()


def test_without_a_pattern_the_home_page_opens_and_a_notice_says_so(browser, app):
    app.resolve = lambda q: (200, resolved(q, exact=False, url="http://127.0.0.1:5200", reason="no_pattern"))
    page = open_page(browser, app, MIXED)
    page.click(".hoard-uri >> nth=1")
    page.wait_for_function("document.querySelector('.hoard-uri-toast') && !document.querySelector('.hoard-uri-toast').hidden"
                           " && document.querySelector('.hoard-uri-toast').textContent.includes('portada')")
    assert page.inner_text(".hoard-uri-toast") == "Sin enlace exacto: se abrió la portada de Links."
    assert page.get_attribute(".hoard-uri-toast", "role") == "status"
    assert len(app.posts()) == 1
    page.context.close()


def test_a_stopped_app_is_started_only_after_confirming(browser, app):
    app.resolve = lambda q: (200, resolved(q, action="start", state="stopped"))
    page = open_page(browser, app, MIXED)
    wait_known(page, 3)
    page.click(".hoard-uri >> nth=0")
    dialog = page.locator("[role=alertdialog]")
    dialog.wait_for()
    assert dialog.inner_text().startswith("Kafka está parada. ¿Arrancarla y abrir el elemento?")
    assert page.evaluate("document.activeElement.textContent") == "Arrancar y abrir"
    page.keyboard.press("Escape")
    assert dialog.count() == 0 and app.posts() == []
    assert page.evaluate("document.activeElement.dataset.hoardUri") == "hoard://kafka/document/41"
    page.click(".hoard-uri >> nth=0")
    dialog.wait_for()
    page.keyboard.press("Enter")
    deadline = time.time() + 3
    while not app.posts() and time.time() < deadline:
        time.sleep(0.05)
    assert app.posts() == [{"uri": "hoard://kafka/document/41", "start": True, "locator": "page:3"}]
    page.context.close()


def test_a_stopped_app_that_cannot_start_only_says_so(browser, app):
    app.resolve = lambda q: (200, resolved(q, action="unavailable", state="stopped"))
    page = open_page(browser, app, MIXED)
    wait_known(page, 3)
    page.click(".hoard-uri >> nth=2")
    page.wait_for_function("(document.querySelector('.hoard-uri-toast')||{}).textContent?.includes('no se puede arrancar')")
    assert page.inner_text(".hoard-uri-toast") == "Talos está parada y no se puede arrancar desde aquí."
    assert app.posts() == []
    page.context.close()


def test_the_open_event_can_be_cancelled(browser, app):
    page = open_page(browser, app, MIXED)
    page.evaluate("window.cancelOpen = true")
    page.click(".hoard-uri >> nth=0")
    page.wait_for_function("window.opened.length === 1")
    page.wait_for_timeout(200)
    assert app.posts() == [] and page.evaluate("window.tabs") == []
    page.context.close()


def test_when_the_hub_cannot_show_a_window_the_address_opens_in_a_tab(browser, app):
    app.open = lambda body: (200, {"ok": True, "opened": False, "mode": "headless", "status": 200})
    page = open_page(browser, app, MIXED)
    page.click(".hoard-uri >> nth=0")
    page.wait_for_function("window.tabs.length === 1")
    assert page.evaluate("window.tabs") == ["http://127.0.0.1:5200/#/kafka/41"]
    page.context.close()


def test_ctrl_click_opens_a_tab_and_never_posts(browser, app):
    page = open_page(browser, app, MIXED)
    page.click(".hoard-uri >> nth=1", modifiers=["Control"])
    page.wait_for_function("window.tabs.length === 1")
    assert app.posts() == []
    page.context.close()


@pytest.mark.parametrize("url", ["https://example.invalid/steal", "javascript:alert(1)", "file:///C:/x"])
def test_only_local_http_addresses_are_opened(browser, app, url):
    app.resolve = lambda q: (200, resolved(q, url=url))
    page = open_page(browser, app, MIXED)
    page.click(".hoard-uri >> nth=0")
    page.wait_for_function("(document.querySelector('.hoard-uri-toast') || {hidden: true}).hidden === false")
    assert page.inner_text(".hoard-uri-toast") in ("La dirección no es de este equipo: no se abre.",
                                                   "No se pudo abrir el enlace.")
    assert app.posts() == [] and page.evaluate("window.tabs") == [] and page.evaluate("window.opened") == []
    page.context.close()


def test_a_title_is_only_ever_text(browser, app):
    TITLES["hoard://kafka/document/666"] = ("Kafka's Hoard", '<img src=x onerror="window.pwned=1">Bad')
    try:
        page = open_page(browser, app, "<p>hoard://kafka/document/666</p>")
        wait_known(page, 1)
        assert page.evaluate("document.querySelectorAll('.hoard-uri img').length") == 0
        assert page.evaluate("window.pwned") is None
        assert page.inner_text(".hoard-uri").endswith('<img src=x onerror="window.pwned=1">Bad')
    finally:
        del TITLES["hoard://kafka/document/666"]
    page.context.close()


# ---------------------------------------------------------------------------------------------------------------------
# copying, keyboard, accessibility
# ---------------------------------------------------------------------------------------------------------------------

def test_copying_a_selection_gives_the_original_uris(browser, app):
    page = open_page(browser, app, MIXED)
    wait_known(page, 3)
    page.evaluate("""() => { const r = document.createRange(); r.selectNodeContents(document.getElementById('p1'));
      const s = getSelection(); s.removeAllRanges(); s.addRange(r); document.execCommand('copy'); }""")
    assert page.evaluate("window.copies") == [
        "Lee hoard://kafka/document/41#page:3, y también hoard://links/link/7."]
    page.evaluate("""() => { const t = document.querySelector('.hoard-uri .hu-title').firstChild; const r = document.createRange();
      r.setStart(t, 2); r.setEnd(t, 6); const s = getSelection(); s.removeAllRanges(); s.addRange(r); document.execCommand('copy'); }""")
    assert page.evaluate("window.copies[1]") == "hoard://kafka/document/41#page:3"       # part of a label: the whole URI
    page.context.close()


def test_keyboard_enter_opens_and_the_menu_key_copies(browser, app):
    page = open_page(browser, app, "<p><button id=before>antes</button> hoard://links/link/7 y hoard://kafka/document/41</p>")
    wait_known(page, 2)
    page.focus("#before")
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.dataset.hoardUri") == "hoard://links/link/7"
    page.keyboard.press("Enter")
    page.wait_for_function("window.opened.length === 1")
    page.keyboard.press("Shift+F10")
    menu = page.locator("[role=menu]")
    menu.wait_for()
    assert menu.get_attribute("aria-label") == "Enlace de la familia"
    assert page.locator("[role=menuitem]").all_inner_texts() == ["Abrir", "Copiar enlace"]
    assert page.evaluate("document.activeElement.textContent") == "Abrir"
    page.keyboard.press("ArrowDown")
    assert page.evaluate("document.activeElement.textContent") == "Copiar enlace"
    page.keyboard.press("Enter")
    page.wait_for_function("window.events.length === 1")
    assert page.evaluate("window.events[0]") == {"uri": "hoard://links/link/7", "ok": True}
    assert page.evaluate("navigator.clipboard.readText()") == "hoard://links/link/7"
    assert menu.count() == 0
    assert page.evaluate("document.activeElement.dataset.hoardUri") == "hoard://links/link/7"
    page.keyboard.press("Shift+F10")
    menu.wait_for()
    page.keyboard.press("Escape")
    assert menu.count() == 0 and page.evaluate("document.activeElement.dataset.hoardUri") == "hoard://links/link/7"
    page.context.close()


def test_right_click_menu_and_accessible_names(browser, app):
    page = open_page(browser, app, MIXED, lang="en")
    wait_known(page, 3)
    page.click(".hoard-uri >> nth=1", button="right")
    page.locator("[role=menu]").wait_for()
    assert page.locator("[role=menuitem]").all_inner_texts() == ["Open", "Copy link"]
    page.keyboard.press("Escape")
    link = page.get_by_role("link", name="Links · Lease guide")
    assert link.count() == 1
    assert link.get_attribute("title") == "hoard://links/link/7\nOpen in its app"
    link.focus()
    page.keyboard.press("Shift")                                         # keyboard modality for :focus-visible
    style = page.evaluate("getComputedStyle(document.activeElement).outlineStyle")
    assert style == "solid"
    page.context.close()


def test_five_hundred_uris_in_a_long_document(browser, app):
    script = """
      const root = document.getElementById('doc'); const parts = [];
      for (let i = 0; i < 3000; i++) {
        const p = document.createElement('p');
        p.textContent = (i % 6 === 0) ? `Paso ${i}: revisar hoard://kafka/document/${i}#page:${i % 9} y seguir con el texto de relleno.`
                                      : `Párrafo ${i} de relleno sin ningún enlace, con algo de texto para que pese.`;
        parts.push(p);
      }
      root.append(...parts);
      const t0 = performance.now(); window.h = enhance(root); window.took = performance.now() - t0;
      const extra = document.createElement('div'); let html = '';
      window.addMore = () => { const t1 = performance.now();
        for (let i = 0; i < 100; i++) { const p = document.createElement('p'); p.textContent = `Más hoard://links/link/${i} aquí.`; extra.appendChild(p); }
        root.appendChild(extra); return t1; };
    """
    page = open_page(browser, app, "<div id=doc></div>", root=False, script=script)
    took = page.evaluate("window.took")
    assert page.evaluate("document.querySelectorAll('#doc .hoard-uri').length") == 500
    assert took < 1500, took
    t1 = page.evaluate("addMore()")
    page.wait_for_function("document.querySelectorAll('#doc .hoard-uri').length === 600")
    added = page.evaluate(f"performance.now() - {t1}")
    time.sleep(0.5)
    asked = len(app.described())
    assert asked < 40, asked                                         # only what is on screen
    print(f"\nPERF enhance 500 URIs in 3000 paragraphs: {took:.1f} ms; 100 more appended linked in {added:.1f} ms; "
          f"titles asked: {asked}")
    page.context.close()
