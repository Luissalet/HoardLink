"""The ``<hoard-related>`` element in a headless browser against a toy app server (invented data only).

The toy server plays the app: it serves a detail page, the element's script (``RELATED_JS``) and the two routes the
element calls (``/api/family/related`` and ``/api/family/related/open``), answering what each test sets."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from hoard_link.known_element import KNOWN_JS
from hoard_link.related_element import RELATED_JS

BODY_TEXT = "The landlord Aurelio Montoya sent the lease renewal. " * 60
READY = {"ok": True, "reason": None, "took_ms": 12, "terms": ["lease", "renewal", "montoya"],
         "items": [
             {"uri": "hoard://links/link/7", "title": "Lease guide", "app": "links", "kind": "link",
              "snippet": "How a lease renewal works in Valencia…", "when": "2026-11-02T10:00:00Z", "locator": "p3", "score": 0.9,
              "scope": {"sphere": "personal"}},
             {"uri": "hoard://links/link/8", "title": "Deposit rules", "app": "links", "kind": "link",
              "snippet": "Deposit of two months", "when": None, "locator": None, "score": 0.7},
             {"uri": "hoard://talos/minutes/3", "title": "Flat meeting", "app": "talos", "kind": "minutes",
              "snippet": "Renewal agreed with Montoya", "when": "2026-10-01", "locator": "item:2", "score": 0.6,
              "scope": {"sphere": "work", "project": "Proyecto de prueba"}}],
         "apps": [{"app": "links", "name": "Links's Hoard", "url": "http://127.0.0.1:9/links", "icon": "", "count": 2},
                  {"app": "talos", "name": "Talos's Hoard", "url": "", "icon": "", "count": 1}]}


class App:
    def __init__(self):
        self.answer = lambda q: (200, READY)
        self.open = lambda q: (200, {"ok": True, "url": "http://127.0.0.1:9/exact?at=" + q.get("locator", [""])[0],
                                     "app": "links", "state": "running", "exact": True})
        self.delay = lambda q: 0.0
        self.requests: list[tuple[str, dict]] = []
        self.page = ""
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
                    pass                                   # the page cancelled the request

            def do_GET(self):  # noqa: N802
                url = urlsplit(self.path)
                query = parse_qs(url.query)
                if url.path == "/":
                    return self._send(200, outer.page, "text/html; charset=utf-8")
                if url.path == "/related.js":
                    return self._send(200, RELATED_JS, "application/javascript")
                if url.path == "/known.js":
                    return self._send(200, KNOWN_JS, "application/javascript")
                if url.path.startswith("/api/family/related"):
                    outer.requests.append((url.path, query))
                    time.sleep(outer.delay(query))
                    status, body = (outer.open if url.path.endswith("/open") else outer.answer)(query)
                    return self._send(status, body)
                return self._send(404, {"error": "not found"})

            def do_POST(self):  # noqa: N802
                url = urlsplit(self.path)
                size = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(size) or b"null")
                if url.path == "/api/family/known":              # its own tests: test_fam_known.py
                    return self._send(200, {"ok": False, "reason": "memory_unavailable"})
                if url.path == "/api/family/related/open" and outer.post is not None:
                    outer.posts.append(payload)
                    status, body = outer.post(payload)
                    return self._send(status, body)
                return self._send(404, {"error": "not found"})

        self.post = None
        self.posts: list[dict] = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/"

    def related_calls(self):
        return [q for path, q in self.requests if path == "/api/family/related"]


def page_html(*, attrs="", html_attrs="", offset=0, take_over=True):
    cancel = "e.preventDefault()" if take_over else ""
    return _page_html(attrs=attrs, html_attrs=html_attrs, offset=offset).replace("e.preventDefault()", cancel)


def _page_html(*, attrs="", html_attrs="", offset=0):
    return f"""<!doctype html><html lang="es" data-hoard-app="kafka" {html_attrs}><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Fixture</title>
<style>body{{margin:0;padding:16px;background:#171919;color:#e1eaec;font-family:sans-serif}}</style></head>
<body><article><h1>Lease renewal 2026</h1><p id="doc-body">{BODY_TEXT}</p></article>
<div style="margin-top:{offset}px"><hoard-related uri="hoard://kafka/document/41" title="Lease renewal 2026"
 text-from="#doc-body" {attrs}></hoard-related></div>
<script>window.states=[];window.opened=null;
addEventListener('hoard-related-state',e=>states.push(e.detail.state));
addEventListener('hoard-related-open',e=>{{window.opened=e.detail;e.preventDefault()}});</script>
<script type="module" src="/related.js"></script></body></html>"""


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


def open_page(browser, app, width=900, **page_options):
    app.page = page_html(**page_options)
    page = browser.new_page(viewport={"width": width, "height": 800}, reduced_motion="reduce")
    page.goto(app.url)
    return page


def wait_state(page, state, timeout=5000):
    page.wait_for_function(f"document.querySelector('hoard-related').state === {json.dumps(state)}", timeout=timeout)


def test_ready_lists_items_grouped_by_app_with_marks_and_dates(browser, app):
    page = open_page(browser, app, attrs='scope="todos"')
    wait_state(page, "ready")
    [query] = app.related_calls()
    assert query["scope"] == ["todos"]
    assert query["uri"] == ["hoard://kafka/document/41"] and query["title"] == ["Lease renewal 2026"]
    assert 0 < len(query["text"][0]) <= 1500 and query["text"][0].startswith("The landlord Aurelio")
    host = page.locator("hoard-related")
    assert host.locator("h3.app > span:last-child").all_text_contents() == ["Links's Hoard", "Talos's Hoard"]
    assert host.locator("section").get_attribute("aria-labelledby") == "hr-title"
    assert host.locator("ul").count() == 2 and host.locator("li").count() == 3
    assert host.locator(".badge").inner_text() == "3"
    assert host.locator(".scope").all_text_contents() == ["Personal", "Proyecto de prueba"]
    assert host.locator("li").nth(1).locator(".scope").count() == 0
    marks = [m.lower() for m in host.locator("li").first.locator("mark").all_inner_texts()]
    assert marks == ["lease", "renewal"]
    assert host.locator("time").first.get_attribute("datetime") == "2026-11-02T10:00:00Z"
    when = host.locator("time").first.inner_text()                     # Spanish relative time ("hace 5 semanas", "el mes pasado")
    assert when.startswith("hace") or when.endswith("pasado") or when.endswith("pasada")
    assert host.locator("a").first.get_attribute("href") == "http://127.0.0.1:9/links"
    assert host.locator("a").nth(2).get_attribute("href") == "#"
    page.close()


def test_keyboard_moves_between_entries_and_folds_the_panel(browser, app):
    page = open_page(browser, app)
    wait_state(page, "ready")
    host = page.locator("hoard-related")
    links = host.locator(".group a")
    links.first.focus()
    focused = "document.querySelector('hoard-related').shadowRoot.activeElement?.dataset.uri"
    page.keyboard.press("ArrowDown")
    assert page.evaluate(focused) == "hoard://links/link/8"
    page.keyboard.press("End")
    assert page.evaluate(focused) == "hoard://talos/minutes/3"
    page.keyboard.press("ArrowDown")
    assert page.evaluate(focused) == "hoard://talos/minutes/3"
    page.keyboard.press("Home")
    assert page.evaluate(focused) == "hoard://links/link/7"
    outline = page.evaluate("getComputedStyle(document.querySelector('hoard-related').shadowRoot.activeElement).outlineStyle")
    assert outline == "solid"                                 # focus is visible
    head = host.locator("button.head")
    head.focus()
    page.keyboard.press("Enter")
    assert head.get_attribute("aria-expanded") == "false" and not links.first.is_visible()
    assert page.evaluate("localStorage.getItem('hoard-related:collapsed')") == "1"
    page.keyboard.press("Space")
    assert head.get_attribute("aria-expanded") == "true" and links.first.is_visible()
    page.close()


def test_loading_skeleton_then_empty(browser, app):
    app.delay = lambda q: 1.0
    app.answer = lambda q: (200, {"ok": True, "items": [], "apps": [], "terms": [], "took_ms": 3, "reason": None})
    page = open_page(browser, app)
    wait_state(page, "loading")
    host = page.locator("hoard-related")
    assert host.locator(".sk").count() == 2 and host.locator(".body").get_attribute("aria-busy") == "true"
    wait_state(page, "empty")
    assert host.locator(".note").inner_text() == "Nada relacionado en otras aplicaciones"
    assert page.evaluate("states") == ["loading", "empty"]
    page.close()


def test_unavailable_is_quiet_and_retries(browser, app):
    app.answer = lambda q: (200, {"ok": False, "items": [], "apps": [], "terms": [], "took_ms": 2, "reason": "memory_unavailable"})
    page = open_page(browser, app, attrs='lang="en"')
    wait_state(page, "unavailable")
    host = page.locator("hoard-related")
    assert host.locator(".note").inner_text() == "The memory is stopped."
    assert host.locator("button.retry").inner_text() == "Retry"
    app.answer = lambda q: (200, READY)
    host.locator("button.retry").click()
    wait_state(page, "ready")
    assert len(app.related_calls()) == 2
    assert host.locator("h3.app > span:last-child").first.text_content() == "Links's Hoard"
    page.close()


def test_server_error_reads_as_unavailable(browser, app):
    app.answer = lambda q: (500, {"detail": "boom"})
    page = open_page(browser, app)
    wait_state(page, "unavailable")
    assert page.locator("hoard-related .note").inner_text() == "No se ha podido preguntar a la memoria."
    page.close()


def _failed(reason, **extra):
    return 200, {"ok": False, "items": [], "apps": [], "terms": [], "took_ms": 2, "reason": reason, **extra}


def test_a_slow_memory_is_not_a_stopped_one(browser, app):
    """A late answer followed by one in time: the panel says that it is still looking, asks again by itself and ends up
    with the list, without ever saying that the memory does not answer."""
    app.answer = lambda q: _failed("timeout") if len(app.related_calls()) < 3 else (200, READY)
    page = open_page(browser, app)
    page.wait_for_function("states.includes('slow')")
    host = page.locator("hoard-related")
    assert host.locator(".note").inner_text() == "La memoria tarda. Sigo buscando."
    assert host.locator("button.retry").count() == 0
    wait_state(page, "ready")
    assert page.evaluate("states") == ["loading", "slow", "ready"] and len(app.related_calls()) == 3
    page.close()


@pytest.mark.parametrize("reason, detail, says", [
    ("memory_unavailable", "app_down", "La memoria está parada."),
    ("memory_unavailable", "hub_down", "El Hub no responde."),
    ("memory_error", None, "La memoria ha dado un error."),
])
def test_each_failure_says_what_it_is(browser, app, reason, detail, says):
    app.answer = lambda q: _failed(reason, **({"detail": detail} if detail else {}))
    page = open_page(browser, app)
    wait_state(page, "unavailable")
    assert page.locator("hoard-related .note").inner_text() == says
    assert len(app.related_calls()) == 1                          # stopped or failed: nothing to wait for
    page.close()


def test_asks_only_once_on_screen(browser, app):
    page = open_page(browser, app, offset=4000)
    page.wait_for_timeout(600)
    assert app.related_calls() == [] and page.evaluate("document.querySelector('hoard-related').state") == "idle"
    page.locator("hoard-related").scroll_into_view_if_needed()
    wait_state(page, "ready")
    assert len(app.related_calls()) == 1
    page.close()


@pytest.mark.parametrize("where", ["html", "ancestor", "self"])
def test_private_pages_send_nothing(browser, app, where):
    options = {"html": {"html_attrs": "data-private"}, "self": {"attrs": "data-private"}}.get(where, {})
    app.page = page_html(**options)
    if where == "ancestor":
        app.page = app.page.replace('<div style="margin-top:0px">', '<div data-private style="margin-top:0px">')
    page = browser.new_page()
    page.goto(app.url)
    wait_state(page, "private")
    page.wait_for_timeout(300)
    assert app.requests == []
    assert page.locator("hoard-related .note").inner_text() == "Página privada: no se consulta la memoria."
    page.close()


def test_exact_place_and_fallbacks_when_opening(browser, app):
    page = open_page(browser, app)
    wait_state(page, "ready")
    host = page.locator("hoard-related")
    host.locator(".group a").first.click()
    page.wait_for_function("window.opened")
    opened = page.evaluate("window.opened")
    assert opened["exact"] is True and opened["url"] == "http://127.0.0.1:9/exact?at=p3"
    assert opened["item"]["uri"] == "hoard://links/link/7"
    path, query = app.requests[-1]
    assert path == "/api/family/related/open" and query == {"uri": ["hoard://links/link/7"], "locator": ["p3"]}
    assert host.locator(".status").inner_text() == ""
    # Ctrl and the middle button take the same exact place to another tab, without asking the page
    page.evaluate("window.opened = null")
    for how in ({"modifiers": ["Control"]}, {"button": "middle"}):
        with page.context.expect_page() as tab:
            host.locator(".group a").first.click(**how)
        assert tab.value.url == "http://127.0.0.1:9/exact?at=p3" or tab.value.url.startswith("chrome-error")
        tab.value.close()
    assert page.evaluate("window.opened") is None and app.requests[-1][1]["locator"] == ["p3"]
    # the hub knows only the app: the element says it did not land on the exact place
    app.open = lambda q: (200, {"ok": True, "url": "http://127.0.0.1:9/links", "app": "links", "state": "unknown", "exact": False})
    page.evaluate("window.opened = null")
    host.locator(".group a").nth(1).click()
    page.wait_for_function("window.opened")
    assert page.evaluate("window.opened.exact") is False
    assert host.locator(".status").inner_text() == "Abierto en su aplicación (no en el sitio exacto)."
    # the open route fails: an app with an address still opens there; one without says so
    app.open = lambda q: (500, {"detail": "boom"})
    page.evaluate("window.opened = null")
    host.locator(".group a").first.click()
    page.wait_for_function("window.opened")
    assert page.evaluate("window.opened") == {**page.evaluate("window.opened"), "url": "http://127.0.0.1:9/links", "exact": False}
    page.evaluate("window.opened = null")
    host.locator(".group a").nth(2).click()
    page.wait_for_function("document.querySelector('hoard-related').shadowRoot.querySelector('.status').textContent.length > 12")
    assert host.locator(".status").inner_text() == "No se pudo abrir ese elemento."
    assert page.evaluate("window.opened") is None
    page.close()


def test_opening_goes_through_the_hub_and_asks_before_starting(browser, app):
    """Like Buscar and the palette: the Hub opens it (POST), a stopped app is started only after the person says so,
    one that cannot be started is named, and no browser tab is opened behind the Hub's back."""
    app.page = page_html(take_over=False)
    page = browser.new_page(viewport={"width": 900, "height": 800})
    page.add_init_script("window.tabs = []; window.open = (u) => { window.tabs.push(u); return null; };")
    page.goto(app.url)
    wait_state(page, "ready")
    host = page.locator("hoard-related")
    status = host.locator(".status")
    # running: the Hub opens it in the app's window
    app.post = lambda p: (200, {"ok": True, "opened": True, "exact": True, "mode": "window"})
    host.locator(".group a").first.click()
    page.wait_for_function("window.opened")
    deadline = time.monotonic() + 5
    while len(app.posts) < 1 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert app.posts == [{"uri": "hoard://links/link/7", "start": False, "title": "Lease guide", "locator": "p3"}]
    assert page.evaluate("window.tabs") == [] and page.evaluate("window.opened.action") == "open"
    # stopped and startable: the panel asks; cancel sends nothing, «Arrancar y abrir» sends start: true
    app.open = lambda q: (200, {"ok": True, "url": "http://127.0.0.1:9/x", "app": "talos", "app_name": "Talos's Hoard",
                                "state": "down", "exact": True, "action": "start"})
    host.locator(".group a").nth(2).click()
    status.locator(".ask").wait_for()
    assert "Talos's Hoard está parada" in status.inner_text()
    host.locator(".ask-no").click()
    status.locator(".ask").wait_for(state="detached")
    assert len(app.posts) == 1
    host.locator(".group a").nth(2).click()
    host.locator(".ask-yes").click()
    deadline = time.monotonic() + 5
    while len(app.posts) < 2 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert app.posts[-1]["start"] is True and app.posts[-1]["uri"] == "hoard://talos/minutes/3"
    # cannot be started here: it says so and sends nothing
    app.open = lambda q: (200, {"ok": True, "url": "http://127.0.0.1:9/x", "app": "talos", "app_name": "Talos's Hoard",
                                "state": "down", "exact": True, "action": "unavailable"})
    host.locator(".group a").nth(2).click()
    page.wait_for_function("document.querySelector('hoard-related').shadowRoot.querySelector('.status').textContent.includes('no se puede arrancar')")
    assert len(app.posts) == 2
    # an older app without the POST route: a running destination still opens, in a tab
    app.post = None
    app.open = lambda q: (200, {"ok": True, "url": "http://127.0.0.1:9/links", "app": "links", "state": "running", "exact": False})
    host.locator(".group a").nth(1).click()
    page.wait_for_function("window.tabs.length === 1")
    assert page.evaluate("window.tabs") == ["http://127.0.0.1:9/links"]
    page.close()


def test_changing_the_item_cancels_the_question_in_flight(browser, app):
    app.delay = lambda q: 1.2 if q["title"] == ["Lease renewal 2026"] else 0.0
    second = {**READY, "items": [READY["items"][2]], "apps": [READY["apps"][1]]}
    app.answer = lambda q: (200, READY if q["title"] == ["Lease renewal 2026"] else second)
    page = open_page(browser, app)
    wait_state(page, "loading")
    page.evaluate("""() => { const el = document.querySelector('hoard-related');
        el.setAttribute('uri', 'hoard://kafka/document/42'); el.setAttribute('title', 'Insurance policy'); }""")
    wait_state(page, "ready")
    page.wait_for_timeout(1500)                                  # the first answer arrives late and is ignored
    host = page.locator("hoard-related")
    assert host.locator("li").count() == 1 and host.locator("h3.app > span:last-child").text_content() == "Talos's Hoard"
    assert [q["title"][0] for q in app.related_calls()] == ["Lease renewal 2026", "Insurance policy"]
    assert page.evaluate("states").count("ready") == 1
    page.close()


@pytest.mark.parametrize("width", [320, 390])
def test_no_horizontal_overflow_on_narrow_screens(browser, app, width):
    long = {**READY, "items": [{**READY["items"][0], "title": "Averyveryverylongtitlewithoutanyspaces" * 4,
                                "snippet": "x" * 400}, *READY["items"][1:]]}
    app.answer = lambda q: (200, long)
    page = open_page(browser, app, width=width)
    page.locator("hoard-related").scroll_into_view_if_needed()        # a narrow page pushes it below the fold
    wait_state(page, "ready")
    sizes = page.evaluate("""() => { const el = document.querySelector('hoard-related'); const r = el.getBoundingClientRect();
        const inner = [...el.shadowRoot.querySelectorAll('*')].map(n => n.getBoundingClientRect().right);
        return {doc: document.documentElement.scrollWidth, right: r.right, inner: Math.max(...inner)}; }""")
    assert sizes["doc"] <= width and sizes["right"] <= width and sizes["inner"] <= width + 0.5
    page.close()
