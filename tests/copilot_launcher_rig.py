"""A page with the shared copilot launcher and a simulated ``<faustus-chat>``, for headless browser tests.

The rig serves the page, the launcher, the simulated panel and a relay whose answers each test tunes. A chat turn answers
one ``delta`` frame and the end; after ``window.__hold()`` in the page the end waits for ``window.__release()``, to check
what ends a turn on screen while Faustus is still answering. (The hold lives in the page, not in the server: some
machines buffer a streamed loopback answer until it ends.)"""
from __future__ import annotations

import base64
import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest

from hoard_link.copilot_launcher import LAUNCHER_JS

FIRST_FRAME = 'data: {"type":"delta","delta":"hi"}\n\n'
DONE_FRAME = 'data: [DONE]\n\n'
SPACE = 'rig'
INFO = {'app_id': 'demo', 'app_name': 'Demo', 'data_space_id': SPACE, 'panel_url': '/api/copilot/panel.js',
        'tool_server_id': 'demo', 'settings_url': '/settings'}

# The simulated panel: what the launcher relies on (fetch, contextProvider, session, loadHistory, events) and helpers a
# test drives through ``page.evaluate``. ``window.__chats`` counts the panels built.
WIDGET = r"""
class Chat extends HTMLElement {
  constructor() {
    super();
    window.__chats = (window.__chats || 0) + 1;
    this.number = window.__chats;
    this.attachShadow({ mode: 'open' }).innerHTML = '<p role="status">chat</p><textarea aria-label="Message"></textarea>';
  }
  async loadHistory() { this.loaded = (this.loaded || 0) + 1; }
  async refreshConversations() { this.refreshed = (this.refreshed || 0) + 1; }
  emit(type, detail) { this.dispatchEvent(new CustomEvent(type, { detail, bubbles: true, composed: true })); }
  setSession(id) { this.session = id; this.emit('faustus:session-change', { sessionId: id }); }
  async send(message) {
    this.emit('faustus:turn-start', { message });
    const context = await this.contextProvider();
    const response = await this.fetch(location.origin + '/api/chat_stream', { method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message, session: this.session || null, hoard_context: context }) });
    this.runId = response.headers.get('X-Odysseus-Run-Id');
    return response.text();
  }
  async stop() {
    const response = await this.fetch(location.origin + '/api/chat/stop/' + encodeURIComponent(this.session || 'none'),
      { method: 'POST', headers: { 'X-Odysseus-Run-Id': this.runId || '' } });
    return response.status;
  }
}
customElements.define('faustus-chat', Chat);
"""


# Wraps the page's fetch: while a hold is on, a streamed relay answer gives its first frame and keeps the rest until
# ``window.__release()``.
HOLD = r"""
(() => {
  const real = window.fetch.bind(window);
  let release = null;
  window.__hold = () => { window.__held = new Promise((resolve) => { release = resolve; }); };
  window.__release = () => { if (release) release(); release = null; window.__held = null; };
  window.fetch = async (input, init) => {
    const response = await real(input, init);
    const held = window.__held;
    if (!held || typeof input !== 'string' || !input.endsWith('/api/copilot/proxy')
        || !(response.headers.get('Content-Type') || '').startsWith('text/event-stream')) return response;
    const text = await response.text();
    const cut = text.indexOf('\n\n') + 2;
    const encoder = new TextEncoder();
    const body = new ReadableStream({ start(controller) {
      controller.enqueue(encoder.encode(text.slice(0, cut)));
      held.then(() => { try { controller.enqueue(encoder.encode(text.slice(cut))); controller.close(); } catch { /* cancelled */ } });
    } });
    return new Response(body, { status: response.status, headers: response.headers });
  };
})();
"""


class Rig:
    def __init__(self, page_script: str = '', *, body: str = '<main><h1>Demo</h1></main>', scripts=()):
        self.page_script = page_script
        self.body = body
        self.scripts = list(scripts)            # extra script URLs loaded before the launcher
        self.files = {}                         # path -> (content type, text)
        self.info_status = 200
        self.info_delay = 0.0
        self.info_destination = 'spark:3'
        self.relay_destination = 'spark:3'
        self.stop_answer = {'stopped': True}
        self.stop_delay = 0.0
        self.rename_status = 200
        self.gone = set()
        self.conversation_delay = 0.0
        self.calls = []
        self.url = ''

    def html(self) -> str:
        extra = ''.join(f'<script src="{src}"></script>' for src in self.scripts)
        return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><script>' + HOLD + '</script></head><body>'
                + self.body
                + '<script>' + self.page_script + '</script>' + extra
                + '<script type="module" src="/api/copilot/launcher.js"></script></body></html>')

    def paths(self):
        return [(call.get('method', 'GET'), call.get('path', '')) for call in self.calls]


def _handler(rig: Rig):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.0'

        def log_message(self, *args):
            pass

        def _send(self, status, body, kind='application/json', headers=None):
            data = body.encode('utf-8') if isinstance(body, str) else body
            self.send_response(status)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802
            path = self.path
            if path == '/api/copilot/launcher.js':
                return self._send(200, LAUNCHER_JS, 'text/javascript; charset=utf-8')
            if path.startswith('/api/copilot/panel.js'):
                return self._send(200, WIDGET, 'text/javascript; charset=utf-8')
            if path.startswith('/api/copilot/info'):
                time.sleep(rig.info_delay)
                if rig.info_status != 200:
                    return self._send(rig.info_status, 'Faustus is not reachable', 'text/plain',
                                      {'X-Hoard-Copilot-Destination': rig.info_destination})
                return self._send(200, json.dumps({**INFO, 'destination': rig.info_destination}))
            if path in rig.files:
                kind, text = rig.files[path]
                return self._send(200, text, kind)
            if path.startswith('/api/'):
                return self._send(404, '{}')
            return self._send(200, rig.html(), 'text/html; charset=utf-8')

        def do_POST(self):  # noqa: N802
            raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
            if self.path != '/api/copilot/proxy':
                return self._send(404, '{}')
            envelope = json.loads(raw or b'{}')
            rig.calls.append(envelope)
            path = envelope.get('path', '')
            method = envelope.get('method', 'GET')
            where = {'X-Hoard-Copilot-Destination': rig.relay_destination}
            if path == '/api/chat_stream' or path.startswith('/api/chat/resume/'):
                return self._send(200, FIRST_FRAME + DONE_FRAME, 'text/event-stream',
                                  {'X-Odysseus-Run-Id': 'run-1', **where})
            if path.startswith('/api/chat/stop/'):
                time.sleep(rig.stop_delay)
                return self._send(200, json.dumps(rig.stop_answer), headers=where)
            if path.startswith('/api/session/') and method == 'PATCH':
                if rig.rename_status != 200:
                    return self._send(rig.rename_status, '{}', headers=where)
                name = parse_qs(base64.b64decode(envelope.get('raw_body', '')).decode()).get('name', [''])[0]
                return self._send(200, json.dumps({'id': path.rsplit('/', 1)[1], 'name': name}), headers=where)
            if path.startswith('/api/hoard-copilot/conversations/'):
                time.sleep(rig.conversation_delay)
                return self._send(404 if path.rsplit('/', 1)[1] in rig.gone else 200, '{}', headers=where)
            return self._send(200, '{}', headers=where)

    return Handler


@contextmanager
def opened(rig: Rig, *, viewport=(1280, 800)):
    """A headless page on the rig; ``page.errors`` collects uncaught page errors."""
    playwright = pytest.importorskip('playwright.sync_api')
    server = ThreadingHTTPServer(('127.0.0.1', 0), _handler(rig))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    rig.url = f'http://127.0.0.1:{server.server_address[1]}'
    try:
        with playwright.sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={'width': viewport[0], 'height': viewport[1]})
                page.errors = []
                page.on('pageerror', lambda error: page.errors.append(str(error)))
                yield page
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()


def open_panel(page, rig: Rig, path='/'):
    """Loads the page, clicks the Faustus button and waits for the simulated chat."""
    page.goto(rig.url + path)
    page.get_by_role('button', name='Faustus', exact=True).click()
    page.wait_for_function('() => document.querySelector("faustus-chat") && window.__chats >= 1')
    return page.locator('faustus-chat')
