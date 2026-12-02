"""End-to-end HTTP checks for error responses whose bodies end early."""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from hoard_link import _hubclient, family


@pytest.fixture(params=[
    pytest.param((401, b'{"error":"unauthorized"', None), id="401"),
    pytest.param((404, b'{"request_id":"fixture","detail":"', {"request_id": "fixture"}), id="404"),
    pytest.param((404, b'{"error":"no_model"}', {"error": "no_model"}), id="404-complete-json"),
])
def truncated_hub(request, monkeypatch):
    status, partial, receipt = request.param

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(partial) + 10))
            self.end_headers()
            self.wfile.write(partial)
            self.close_connection = True

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.do_GET()

        def log_message(self, format, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            monkeypatch.setitem(family._state, "hub_url", url)
            monkeypatch.setitem(family._state, "token_file", "")
            yield url, status, receipt
        finally:
            server.shutdown()
            thread.join(timeout=5)


def test_fetch_detailed_keeps_http_status_and_receipt(truncated_hub):
    url, status, receipt = truncated_hub
    assert _hubclient.fetch_detailed(url, timeout=5) == (status, receipt, "response_lost")


def test_chat_reports_the_received_http_error(truncated_hub):
    _, status, _ = truncated_hub
    result = family.chat([{"role": "user", "content": "fixture"}], timeout=5)
    assert result["ok"] is False
    assert result["error"] == f"http_{status}"
    if status == 401:
        assert "refused" in result["detail"]


def test_link_status_reports_the_received_http_error(truncated_hub):
    _, status, _ = truncated_hub
    result = family.link_status(timeout=5)
    assert result["ok"] is False
    assert result["error"] == f"http_{status}"
