"""The nonblocking info contract over the threaded, standard-library HTTP host."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from threading import Event
import time
from urllib.error import URLError
from urllib.parse import urlsplit

import pytest

from hoard_link import where
from hoard_link.copilot_stdlib import CopilotRelay, recheck_requested
from tests.copilot_recheck_cases import RECHECK_CASES, RECHECK_IDS
from tests.test_copilot_stdlib import request, serve
from http.server import BaseHTTPRequestHandler


INFO = "/api/copilot/info"
SELECT = INFO + "?recheck=1"
PANEL = "/api/copilot/panel.js"
CAPABILITIES = "/api/hoard-copilot/capabilities"
BASE = "http://127.0.0.2:57001"


class Response(BytesIO):
    status = 200

    def __init__(self, body, content_type="application/json"):
        super().__init__(body)
        self.headers = {"Content-Type": content_type}


class Upstream:
    def __init__(self):
        self.online = True
        self.relay_down = False
        self.discoveries = []
        self.probes = []
        self.relays = []
        self.intercept = None

    def candidates(self, configured, *, hub):
        self.discoveries.append(tuple(configured))
        return configured

    def open(self, request, *, timeout):
        path = urlsplit(request.full_url).path
        if path == CAPABILITIES:
            self.probes.append(request.full_url)
        else:
            self.relays.append(request.full_url)
        if self.intercept:
            self.intercept(path)
        if path == CAPABILITIES:
            if not self.online:
                raise URLError("synthetic outage")
            return Response(b'{"contract_version":"qa/v1"}')
        if self.relay_down:
            raise URLError("synthetic relay outage")
        return Response(b"export const fixture = true;", "application/javascript")


@pytest.fixture
def rig(tmp_path, monkeypatch):
    backend = Upstream()
    monkeypatch.setattr(where, "faustus_urls", backend.candidates)
    monkeypatch.setattr(where, "forget", lambda: None)
    relay = CopilotRelay("qa", tmp_path, app_name="QA host", faustus_urls=[BASE], token="", env={})
    relay._opener = backend

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            assert relay.handle(self)

        do_POST = do_GET

    with serve(Handler) as server:
        yield backend, relay, server


def get(server, path=INFO):
    return request(server, "GET", path)


def publication(reply, destination, base=None):
    status, _, body = reply
    assert status == 200
    info = json.loads(body)
    assert info["destination"] == destination
    assert info["settings_url"] == (base + "/studio/settings" if base else None)
    return info


def unavailable(reply, error):
    status, _, body = reply
    assert status == 503
    assert json.loads(body) == {"code": "copilot_unavailable", "error": error}


@pytest.mark.parametrize("online", [False, True])
def test_plain_info_is_local_even_on_cold_start(rig, online):
    backend, relay, server = rig
    backend.online = online
    assert publication(get(server), "unknown") == {
        "app_id": "qa", "app_name": "QA host", "data_space_id": relay.space_id,
        "panel_url": PANEL, "server": "/", "tool_server_id": "qa",
        "settings_url": None, "destination": "unknown",
    }
    assert backend.discoveries == backend.probes == []


def test_plain_info_retains_published_destination_after_expiry(rig, monkeypatch):
    backend, _, server = rig
    assert get(server, PANEL)[0] == 200
    moment = time.monotonic
    with monkeypatch.context() as later:
        later.setattr(time, "monotonic", lambda: moment() + 21)
        publication(get(server), "pc", BASE)
    assert len(backend.discoveries) == len(backend.probes) == len(backend.relays) == 1


@pytest.mark.parametrize(("base", "dest"), [
    (BASE, "pc"), ("http://localhost:57001", "pc"), ("http://[::1]:57001", "pc"),
    ("http://qa.invalid:57001", "remote"),
])
def test_recheck_probes_again_while_cached_and_classifies_destination(rig, base, dest):
    backend, relay, server = rig
    relay.urls = (base,)
    assert get(server, PANEL)[0] == 200
    publication(get(server, SELECT), dest, base)
    publication(get(server), dest, base)
    assert len(backend.discoveries) == len(backend.probes) == 2


def test_failed_recheck_clears_publication(rig):
    backend, _, server = rig
    assert get(server, PANEL)[0] == 200
    backend.online = False
    unavailable(get(server, SELECT), "Faustus copilot is unavailable on the configured endpoints")
    publication(get(server), "unknown")
    assert len(backend.discoveries) == len(backend.probes) == 2


def test_relay_connect_failure_clears_publication(rig):
    backend, _, server = rig
    assert get(server, PANEL)[0] == 200
    backend.relay_down = True
    broken = request(server, "POST", "/api/copilot/proxy", {"path": "/api/chat/qa", "method": "GET"})
    unavailable(broken, "Faustus copilot connection failed")
    publication(get(server), "unknown")
    assert len(backend.discoveries) == len(backend.probes) == 1
    assert len(backend.relays) == 2


@pytest.mark.parametrize("query", ["", "?recheck=0", "?recheck=false"])
def test_false_recheck_is_plain(rig, query):
    backend, _, server = rig
    publication(get(server, INFO + query), "unknown")
    assert backend.discoveries == backend.probes == []


def test_plain_info_does_not_wait_for_pending_recheck(rig):
    backend, _, server = rig
    entered, release = Event(), Event()

    def hold_first(path):
        if path == CAPABILITIES and len(backend.probes) == 1:
            entered.set()
            assert release.wait(5), "probe was never released"

    backend.intercept = hold_first
    with ThreadPoolExecutor(2) as pool:
        slow = pool.submit(get, server, SELECT)
        try:
            assert entered.wait(2)
            publication(pool.submit(get, server).result(timeout=2), "unknown")
            assert not slow.done()
            assert len(backend.discoveries) == len(backend.probes) == 1
        finally:
            release.set()
        publication(slow.result(timeout=2), "pc", BASE)


@pytest.mark.parametrize(("old_route","blocked_upstream","error"), [
    pytest.param(SELECT, CAPABILITIES, "Faustus copilot is unavailable on the configured endpoints", id="recheck"),
    pytest.param(PANEL, "/api/hoard-copilot/panel.js", "Faustus copilot connection failed", id="relay"),
])
def test_old_failure_does_not_clear_a_newer_publication(rig, monkeypatch, old_route, blocked_upstream, error):
    backend, relay, server = rig
    assert get(server, SELECT)[0] == 200
    if old_route == SELECT:
        moment = time.monotonic
        monkeypatch.setattr(time, "monotonic", lambda: moment() + 21)
    entered, release = Event(), Event()

    def fail_one(path):
        if path == blocked_upstream and not entered.is_set():
            entered.set()
            assert release.wait(5), "old request was never released"
            raise URLError("old synthetic failure")

    backend.intercept = fail_one
    with ThreadPoolExecutor(2) as pool:
        old = pool.submit(get, server, old_route)
        try:
            assert entered.wait(2)
            revised = pool.submit(get, server, SELECT).result(timeout=2)
            assert revised[0] == 200
            assert not old.done()
        finally:
            release.set()
        unavailable(old.result(timeout=2), error)
    assert publication(get(server), "pc", BASE)["data_space_id"] == relay.space_id


def test_launcher_mount_requests_a_fresh_info_read(rig):
    backend, _, server = rig
    status, _, body = get(server, "/api/copilot/launcher.js")
    assert status == 200
    fetch = next(line for line in body.splitlines() if b"fetch('/api/copilot/info" in line)
    assert b"fetch('/api/copilot/info?recheck=1'," in fetch and b"cache: 'no-store'" in fetch
    assert backend.discoveries == backend.probes == []


@pytest.mark.parametrize(("base", "document", "expected"), [
    ("http://spark-3.lan:7000", {"location": "sparks", "node": "Spark 3", "urls": {"faustus": "http://spark-3.lan:7000"}},
     "spark:3"),
    ("http://10.0.0.7:7000", {"location": "sparks", "node": "", "urls": {"faustus": "http://10.0.0.7:7000"}}, "spark"),
    ("http://spark-2:7000", {}, "spark:2"),
    ("http://10.0.0.9:7000", {}, "remote"),
    ("http://10.0.0.9:7000", None, "remote"),
    (BASE, None, "pc"),
])
def test_the_destination_uses_the_same_names_as_the_other_relays(tmp_path, monkeypatch, base, document, expected):
    backend = Upstream()
    asked = []

    def current(hub=None, **_):
        asked.append(hub)
        if document is None:
            raise OSError("synthetic silent hub")
        return document

    monkeypatch.setattr(where, "faustus_urls", backend.candidates)
    monkeypatch.setattr(where, "current", current)
    relay = CopilotRelay("qa", tmp_path, app_name="QA host", faustus_urls=[base], token="", env={})
    relay._opener = backend
    assert relay.info()["destination"] == "unknown"
    assert relay.info(recheck=True)["destination"] == expected
    assert relay.info()["destination"] == expected                       # a plain read keeps the published name
    assert len(asked) == (0 if expected == "pc" else 1)                   # loopback never asks the Hub


@pytest.mark.parametrize(("query", "rechecks"), RECHECK_CASES, ids=RECHECK_IDS)
def test_recheck_values_follow_the_shared_rule(rig, query, rechecks):
    backend, _, server = rig
    publication(get(server, INFO + query), "pc" if rechecks else "unknown", BASE if rechecks else None)
    assert len(backend.probes) == (1 if rechecks else 0)


@pytest.mark.parametrize(("query", "rechecks"), RECHECK_CASES, ids=RECHECK_IDS)
def test_recheck_requested_matches_the_table(query, rechecks):
    assert recheck_requested(query.lstrip("?")) is rechecks
