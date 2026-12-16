"""Every data route added to the Hub answers only its own page or a family token, and the Hub's actions only its own
page or token. An anonymous local process gets 401/403 and no data; nothing is run on its behalf."""
from __future__ import annotations

import pytest

from ._hub_fakes import http, make_hub, serve, ui_headers

#: "family" = the Hub's page or any family token, "hub" = the Hub's page or token, "directory" = declared routes.
ROUTES = [
    ("GET", "/api/open?uri=hoard%3A%2F%2Fkafka%2Fdocument%2F1", None, "directory"),
    ("POST", "/api/open", {"uri": "hoard://kafka/document/1"}, "family"),
    ("GET", "/api/open/recall?q=letter", None, "family"),
    ("GET", "/api/open/describe?uri=hoard%3A%2F%2Fkafka%2Fdocument%2F1", None, "family"),
    ("GET", "/api/family/open?uri=hoard%3A%2F%2Fkafka%2Fdocument%2F1", None, "directory"),
    ("POST", "/api/family/open", {"uri": "hoard://kafka/document/1"}, "family"),
    ("GET", "/api/family/open/describe?uri=hoard%3A%2F%2Fkafka%2Fdocument%2F1", None, "family"),
    ("GET", "/api/today/home", None, "family"),
    ("POST", "/api/today/home/settings", {"history": True}, "hub"),
    ("POST", "/api/today/home/history/clear", {}, "hub"),
    ("GET", "/api/app-restore", None, "family"),
    ("POST", "/api/app-restore", {"wait": False}, "hub"),
    ("POST", "/api/app-restore/settings", {"restore_on_start": "off"}, "hub"),
    ("GET", "/api/knowledge/status", None, "family"),
    ("GET", "/api/search?q=letter", None, "family"),
    ("POST", "/api/search", {"q": "letter"}, "family"),
    ("GET", "/api/manifests", None, "family"),
    ("POST", "/api/manifests/reload", {}, "hub"),
]


@pytest.fixture
def served(tmp_path):
    hub = make_hub(tmp_path, extra_apps=["kafka", "mopple"])
    server = serve(hub)
    try:
        yield hub
    finally:
        server.shutdown()
        server.server_close()
        hub.close()


def _call(hub, method, path, body, headers=None):
    return http(hub.config.url + path, body if method == "POST" else None, headers, method)


@pytest.mark.parametrize("method,path,body,who", ROUTES, ids=[f"{m} {p.split('?')[0]}" for m, p, _b, _w in ROUTES])
def test_anonymous_callers_get_only_directory_routes(served, method, path, body, who):
    restore = served.facet("app_restore")
    settings_before = restore.settings()
    status, reply = _call(served, method, path, body or {})
    if who == "directory":
        assert status == 200 and reply["app"] == "kafka" and "memory_page" not in reply
    else:
        assert status in (401, 403), (path, status, reply)
        assert reply["ok"] is False and set(reply) <= {"ok", "error", "code"}
    # another site's page reading is refused; a write that claims to be the Hub's page without its session too
    # (the cross-site guard answers a cross-site POST before reading its body, which may reset the connection)
    forged = ({"Sec-Fetch-Site": "cross-site", "Origin": "http://evil.example"} if method == "GET"
              else {"Sec-Fetch-Site": "same-origin", "Origin": served.config.url})
    assert _call(served, method, path, body or {}, forged)[0] in (401, 403)
    assert restore.settings() == settings_before and restore._last is None     # nothing ran


@pytest.mark.parametrize("method,path,body,who", ROUTES, ids=[f"{m} {p.split('?')[0]}" for m, p, _b, _w in ROUTES])
def test_known_callers_get_through(served, method, path, body, who, monkeypatch):
    from hoard_link.hub import open_uri
    monkeypatch.setattr(open_uri, "open_window", lambda *a, **k: {"ok": True, "mode": "window"})
    app_token = {"Authorization": "Bearer token-kafka"}
    hub_token = {"Authorization": "Bearer " + served.token}
    if method == "POST" and path == "/api/app-restore":
        monkeypatch.setattr(served.facet("app_restore"), "run", lambda *a, **k: {"ok": True, "started": True})
    status, _ = _call(served, method, path, body or {}, app_token)
    assert (status == 403) if who == "hub" else (status not in (401, 403)), (path, status)
    for headers in (hub_token, ui_headers(served)):
        status, _ = _call(served, method, path, body or {}, headers)
        assert status not in (401, 403), (path, status)
