from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
import json
from threading import RLock
from types import SimpleNamespace
from urllib.parse import urljoin

from hoard_link.hub.copilot import CopilotProxy
from hoard_link.hub.server import _HubHandler
from tests.test_copilot_stdlib import request, serve


INFO = "/api/copilot/info"
SELECT = INFO + "?recheck=1"
SETTINGS = "/studio/settings"
CAPABILITIES = "/api/hoard-copilot/capabilities"


class Upstream(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path == CAPABILITIES:
            body = b'{"contract_version":"fixture"}'
        elif self.path == SETTINGS:
            body = b"fixture settings"
        else:
            body = b"fixture panel"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def address(server):
    return f"http://127.0.0.1:{server.server_port}"


@contextmanager
def serve_hub(tmp_path, upstream):
    hub = SimpleNamespace(
        _lock=RLock(),
        config=SimpleNamespace(data_dir=str(tmp_path), isolated=False, isolated_catalog=False,
                               faustus_urls=[upstream]),
        copilot=CopilotProxy([upstream], token=""),
    )

    class Handler(_HubHandler):
        def log_message(self, *_):
            pass

    Handler.hub = hub
    with serve(Handler) as server:
        yield hub, server


def settings_url(server, path=INFO):
    status, _, body = request(server, "GET", path)
    assert status == 200
    return json.loads(body)["settings_url"]


def test_cold_hub_info_opens_settings_from_a_single_metadata_read(tmp_path):
    with serve(Upstream) as upstream, serve_hub(tmp_path, address(upstream)) as (_, hub):
        initial = settings_url(hub)
        assert request(hub, "GET", "/api/copilot/panel.js")[0] == 200
        expected = address(upstream) + SETTINGS
        assert settings_url(hub) == expected

        assert initial
        if initial.startswith("/"):
            status, headers, body = request(hub, "GET", initial)
            assert (status, body) == (302, b"")
            assert headers["Cache-Control"] == "no-store"
            initial = urljoin(address(hub), headers["Location"])
        assert initial == expected
        assert request(upstream, "GET", SETTINGS)[2] == b"fixture settings"
