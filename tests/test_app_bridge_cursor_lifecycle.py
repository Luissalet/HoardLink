"""Agent cursor lifecycle in a real browser: expiry removes the cursor, reduced motion draws none for presence
points, and a live refresh moves the cursor to the replaced element or retires it when the element is gone."""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from hoard_link.app_bridge import BRIDGE_JS

FIELD = '<div style="height:900px"></div><input id="field">'

NAMED = """<!doctype html><html><title>Named page</title>
<meta name="hoard-bridge-namespace" content="studio"><meta name="hoard-bridge-source-attribute" content="data-src-line">
<body style="margin:0"><main><h1 data-src-line="a.html:1:1">Bookings</h1>
<button data-src-line="a.html:2:1">Book now</button><button id="cancel">Cancel</button></main>
<script src="/bridge.js"></script></body></html>"""

PLAIN = """<!doctype html><html><title>Plain page</title>
<body style="margin:0"><main><h1 data-hoard-src="p.html:1:1">Plain</h1><button data-hoard-src="p.html:2:1">Go</button></main>
<script src="/bridge.js"></script></body></html>"""

HOST = """<!doctype html><title>Host</title><iframe src="/__PAGE__" style="width:100%;height:600px"></iframe>
<script>
window.messages=[];addEventListener('message',e=>messages.push(e.data));
window.send=(type,fields={})=>document.querySelector('iframe').contentWindow.postMessage({hoardDock:1,type,...fields},location.origin);
</script>"""

POINT = "([id, expiryMs]) => window.HoardApp.pointTo(document.getElementById('field'), {id}, {presence: true, expiryMs})"
# A live refresh: the element is replaced by a new node further down the page, then the page announces the update.
REPLACE = """([selector, event]) => {
    const old = document.querySelector(selector);
    const fresh = old.cloneNode(true);
    const spacer = document.createElement('div');
    spacer.style.height = '220px';
    old.replaceWith(spacer, fresh);
    window.dispatchEvent(new Event(event));
}"""
REMOVE = "([selector, event]) => { document.querySelector(selector).remove(); window.dispatchEvent(new Event(event)); }"


@pytest.fixture(scope="module")
def server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            pages = {"/named": NAMED, "/plain": PLAIN, "/bridge.js": BRIDGE_JS,
                     "/host-named": HOST.replace("__PAGE__", "named"), "/host-plain": HOST.replace("__PAGE__", "plain")}
            body = pages.get(self.path, "").encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript" if self.path.endswith(".js") else "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def browser():
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    with sync_playwright() as playwright:
        chrome = playwright.chromium.launch(channel="chrome", headless=True)
        yield chrome
        chrome.close()


def bare_page(browser, **options):
    page = browser.new_page(viewport={"width": 390, "height": 640}, **options)
    return page


def test_an_expired_cursor_is_removed_from_the_page(browser):
    expect = pytest.importorskip("playwright.sync_api").expect
    page = bare_page(browser)
    page.clock.install()
    page.set_content(FIELD)
    page.add_script_tag(content=BRIDGE_JS)
    actor = page.locator('.cursor[data-actor="assistant"]')
    other = page.locator('.cursor[data-actor="other"]')
    page.evaluate(POINT, ["other"])
    page.evaluate(POINT, ["assistant", 2500])
    expect(actor).to_be_visible()
    page.clock.fast_forward(1900)
    expect(actor).to_be_visible()
    page.clock.fast_forward(700)
    expect(actor).to_have_count(0)
    expect(other).to_be_visible()
    page.clock.fast_forward(1500)   # presence cursors without their own expiry last four seconds
    expect(other).to_have_count(0)
    # A later point draws a fresh, visible cursor for the same actor.
    page.evaluate(POINT, ["assistant", 2500])
    expect(actor).to_have_count(1)
    assert actor.evaluate("e => e.style.opacity") == "1"
    # A plain (non-presence) point is removed after its longer default expiry too.
    page.evaluate("() => window.HoardApp.pointTo(document.getElementById('field'), {id: 'plain'})")
    page.clock.fast_forward(19000)
    expect(page.locator('.cursor[data-actor="plain"]')).to_have_count(1)
    page.clock.fast_forward(1500)
    expect(page.locator('.cursor[data-actor="plain"]')).to_have_count(0)
    page.close()


def test_reduced_motion_presence_points_only_bring_the_element_into_view(browser):
    expect = pytest.importorskip("playwright.sync_api").expect
    page = bare_page(browser, reduced_motion="reduce")
    page.set_content(FIELD)
    page.add_script_tag(content=BRIDGE_JS)
    field = page.locator("#field")
    expect(field).not_to_be_in_viewport()
    page.evaluate(POINT, ["assistant", 2500])
    expect(field).to_be_in_viewport()
    expect(page.locator(".cursor")).to_have_count(0)
    # A point that is not presence still draws its cursor under reduced motion.
    page.evaluate("() => window.HoardApp.pointTo(document.getElementById('field'), {id: 'host'})")
    expect(page.locator('.cursor[data-actor="host"]')).to_have_count(1)
    page.close()


def open_host(browser, server, which):
    page = browser.new_page(reduced_motion="reduce")
    page.goto(f"{server}/host-{which}")
    page.frame_locator("iframe").locator("h1").wait_for()
    page.evaluate("send('dock/hello',{host:'faustus',session:'test'})")
    page.wait_for_function("messages.some(m=>m.type==='dock/ready')")
    return page, page.frames[1]


def cursor_is_beside(frame, actor, selector):
    """The cursor's vertical centre sits within the target's band."""
    return frame.evaluate("""([actor, selector]) => {
        const cursor = document.querySelector('[data-hoard-dock-layer]').shadowRoot.querySelector('[data-actor="' + actor + '"] .arrow');
        const box = cursor.getBoundingClientRect();
        const target = document.querySelector(selector).getBoundingClientRect();
        const middle = (box.top + box.bottom) / 2;
        return middle >= target.top - 24 && middle <= target.bottom + 24;
    }""", [actor, selector])


def layer_cursors(frame, actor):
    return frame.evaluate("""actor => {
        const layer = document.querySelector('[data-hoard-dock-layer]');
        return layer ? layer.shadowRoot.querySelectorAll('[data-actor="' + actor + '"]').length : 0;
    }""", actor)


@pytest.mark.parametrize(("which", "selector", "event"), [
    ("named", "[data-src-line='a.html:2:1']", "studio:preview-updated"),
    ("plain", "[data-hoard-src='p.html:2:1']", "hoard:preview-updated"),
])
def test_a_refresh_moves_the_cursor_to_the_replaced_element_by_its_source(browser, server, which, selector, event):
    page, frame = open_host(browser, server, which)
    frame.evaluate("s => window.HoardApp.pointTo(document.querySelector(s), {id: 'agent'})", selector)
    frame.wait_for_function("() => document.querySelector('[data-hoard-dock-layer]')")
    assert layer_cursors(frame, "agent") == 1
    assert cursor_is_beside(frame, "agent", selector)
    frame.evaluate(REPLACE, [selector, event])
    frame.wait_for_function("""s => {
        const cursor = document.querySelector('[data-hoard-dock-layer]').shadowRoot.querySelector('[data-actor="agent"] .arrow');
        const box = cursor.getBoundingClientRect(), target = document.querySelector(s).getBoundingClientRect();
        return Math.abs((box.top + box.bottom) / 2 - (target.top + target.bottom) / 2) < 30;
    }""", arg=selector, timeout=3000)
    assert layer_cursors(frame, "agent") == 1
    page.close()


def test_a_refresh_still_finds_a_replaced_element_by_its_id(browser, server):
    page, frame = open_host(browser, server, "named")
    frame.evaluate("() => window.HoardApp.pointTo(document.getElementById('cancel'), {id: 'agent'})")
    frame.evaluate(REPLACE, ["#cancel", "studio:preview-updated"])
    frame.wait_for_function("""() => {
        const cursor = document.querySelector('[data-hoard-dock-layer]').shadowRoot.querySelector('[data-actor="agent"] .arrow');
        const box = cursor.getBoundingClientRect(), target = document.getElementById('cancel').getBoundingClientRect();
        return Math.abs((box.top + box.bottom) / 2 - (target.top + target.bottom) / 2) < 30;
    }""", timeout=3000)
    page.close()


@pytest.mark.parametrize(("which", "selector", "event"), [
    ("named", "[data-src-line='a.html:2:1']", "studio:preview-updated"),
    ("plain", "[data-hoard-src='p.html:2:1']", "hoard:preview-updated"),
])
def test_a_refresh_retires_the_cursor_when_its_element_is_gone(browser, server, which, selector, event):
    page, frame = open_host(browser, server, which)
    frame.evaluate("s => window.HoardApp.pointTo(document.querySelector(s), {id: 'agent'})", selector)
    frame.wait_for_function("() => document.querySelector('[data-hoard-dock-layer]')")
    assert layer_cursors(frame, "agent") == 1
    frame.evaluate(REMOVE, [selector, event])
    frame.wait_for_function("""() => !document.querySelector('[data-hoard-dock-layer]').shadowRoot.querySelector('[data-actor="agent"]')""", timeout=3000)
    # The actor is forgotten too: a new point draws exactly one cursor again.
    frame.evaluate("() => window.HoardApp.pointTo(document.querySelector('h1'), {id: 'agent'})")
    assert layer_cursors(frame, "agent") == 1
    page.close()
