"""The bridge's preview presence in a real browser: a host page names its hooks with two metas, or uses the defaults."""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from hoard_link.app_bridge import BRIDGE_JS

NAMED = """<!doctype html><html data-hoard-app="canvas"><title>Canvas page</title>
<meta name="hoard-bridge-namespace" content="studio"><meta name="hoard-bridge-source-attribute" content="data-src-line">
<meta name="studio-preview-revision" content="r1"><meta name="studio-preview-session" content="sess">
<body><main><h1 data-src-line="a.html:1:1">Bookings</h1>
<button data-src-line="a.html:2:1" onclick="this.dataset.clicked='yes'">Book now</button>
<button data-src-line="a.html:3:1" onclick="this.dataset.clicked='yes'">Cancel</button>
<figure aria-label="Opening hours chart"><svg width="80" height="40"><title>Hours chart</title><rect width="80" height="40"/></svg></figure>
<img alt="Team portrait" width="40" height="40" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=">
</main><script>window.changed=[];document.addEventListener('studio:canvas-changed',e=>changed.push(e.detail.textContent))</script>
<script src="/bridge.js"></script></body></html>"""

PLAIN = """<!doctype html><html data-hoard-app="plain"><title>Plain page</title>
<body><main><h1 data-hoard-src="p.html:1:1">Plain</h1><button data-hoard-src="p.html:2:1">Go</button></main>
<script>window.changed=[];document.addEventListener('hoard:canvas-changed',e=>changed.push(e.detail.textContent))</script>
<script src="/bridge.js"></script></body></html>"""

HOST = """<!doctype html><title>Host</title><iframe src="/__PAGE__" style="width:100%;height:600px"></iframe>
<script>
window.messages=[];window.pending=new Map();window.counter=0;
addEventListener('message',e=>{messages.push(e.data);if(e.data.type==='dock/result'){pending.get(e.data.id)?.(e.data);pending.delete(e.data.id)}});
window.send=(type,fields={})=>document.querySelector('iframe').contentWindow.postMessage({hoardDock:1,type,...fields},location.origin);
window.ask=(type,fields)=>new Promise(resolve=>{const id=String(++counter);pending.set(id,resolve);send(type,{id,...fields})});
</script>"""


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


def open_host(browser, server, which):
    page = browser.new_page(reduced_motion="reduce")
    page.goto(f"{server}/host-{which}")
    page.frame_locator("iframe").locator("h1").wait_for()
    page.evaluate("send('dock/hello',{host:'faustus',session:'test'})")
    page.wait_for_function("messages.some(m=>m.type==='dock/ready')")
    return page, page.frames[1]


ACTOR = {"id": "one", "name": "Agent one", "color": "#b7472a"}


def test_presence_points_at_the_named_source_only_for_the_current_revision(browser, server):
    page, frame = open_host(browser, server, "named")
    shown = page.evaluate("a=>ask('canvas/presence',{expires_at:Date.now()+3000,revision:'r1',actor:a,target:{source:'a.html:2:1'}})", ACTOR)
    assert shown["ok"] and shown["result"] == {"shown": True}
    cursor = frame.locator("[data-actor=one]")
    assert cursor.count() == 1 and cursor.evaluate("e=>e.style.opacity") == "1"
    stale = page.evaluate("a=>ask('canvas/presence',{expires_at:Date.now()+3000,revision:'old',actor:a,target:{source:'a.html:2:1'}})", ACTOR)
    assert stale["result"] == {"shown": False}
    expired = page.evaluate("a=>ask('canvas/presence',{expires_at:Date.now()-1,revision:'r1',actor:a,target:{vsrc:'a.html:2:1'}})", ACTOR)
    assert expired["result"] == {"shown": False}
    # The cursor pose is kept per preview session under the page's namespace.
    assert frame.evaluate("Object.keys(sessionStorage)") == ["studio-cursor:sess:one"]


def test_a_tool_call_with_a_presence_hint_acts_on_that_source_and_announces_the_change(browser, server):
    page, frame = open_host(browser, server, "named")
    result = page.evaluate("a=>ask('dock/call',{tool:'app_click',args:{},actor:a,presence:{source:'a.html:3:1'}})", ACTOR)
    assert result["ok"] and result["result"]["clicked"] == "Cancel"
    assert frame.locator("button", has_text="Cancel").get_attribute("data-clicked") == "yes"
    assert frame.locator("button", has_text="Book now").get_attribute("data-clicked") is None
    assert frame.evaluate("changed") == ["Cancel"]
    missing = page.evaluate("a=>ask('dock/call',{tool:'app_click',args:{},actor:a,presence:{source:'a.html:9:1'}})", ACTOR)
    assert missing["error"]["code"] == "not_found"


def test_figures_images_and_svg_titles_are_targets(browser, server):
    page, frame = open_host(browser, server, "named")
    for text in ("Hours chart", "Team portrait", "Opening hours chart"):
        result = page.evaluate("([t,a])=>ask('dock/call',{tool:'app_highlight',args:{text:t,note:'here'},actor:a})", [text, ACTOR])
        assert result["ok"], (text, result)


def test_point_to_and_clear_point_drive_a_cursor_from_the_page(browser, server):
    page, frame = open_host(browser, server, "named")
    frame.evaluate("HoardApp.pointTo(document.querySelector('h1'),{id:'host',name:'Host'})")
    frame.locator("[data-actor=host]").wait_for()
    assert frame.locator("[data-actor=host] .name").inner_text() == "Host"
    frame.evaluate("HoardApp.clearPoint({id:'host'})")
    frame.locator("[data-actor=host]").wait_for(state="detached")


def test_without_metas_the_defaults_apply(browser, server):
    page, frame = open_host(browser, server, "plain")
    shown = page.evaluate("a=>ask('canvas/presence',{expires_at:Date.now()+3000,actor:a,target:{source:'p.html:2:1'}})", ACTOR)
    assert shown["result"] == {"shown": True}   # no revision meta and none asked for
    result = page.evaluate("a=>ask('dock/call',{tool:'app_click',args:{},actor:a,presence:{source:'p.html:2:1'}})", ACTOR)
    assert result["ok"] and result["result"]["clicked"] == "Go"
    assert frame.evaluate("changed") == ["Go"]
    assert frame.evaluate("Object.keys(sessionStorage)") == []   # no preview session: no stored pose
