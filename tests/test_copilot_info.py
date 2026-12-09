import asyncio
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from hoard_link import copilot, where
from tests.copilot_recheck_cases import RECHECK_CASES, RECHECK_IDS


INFO = "/api/copilot/info"
BASE = "http://127.0.0.2:57001"
REAL_ASYNC_CLIENT = httpx.AsyncClient


class FaustusDouble:
    def __init__(self):
        self.online = True
        self.relay_down = False
        self.discoveries = []
        self.probes = []
        self.relay_calls = []
        self.entered = None
        self.release = None

    def candidates(self, configured, document, *, hub):
        self.discoveries.append(tuple(configured))
        return configured

    async def upstream(self, request):
        if request.url.path == "/api/hoard-copilot/capabilities":
            self.probes.append(str(request.url))
            if self.entered:
                self.entered.set()
                await self.release.wait()
            if self.online:
                return httpx.Response(200, json={"contract_version": "qa/v1"})
            raise httpx.ConnectError("synthetic outage", request=request)
        self.relay_calls.append(str(request.url))
        if self.relay_down:
            raise httpx.ConnectError("synthetic relay outage", request=request)
        return httpx.Response(200, text="export const fromDouble = true;")

    def client(self, **kwargs):
        return REAL_ASYNC_CLIENT(transport=httpx.MockTransport(self.upstream), **kwargs)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    backend = FaustusDouble()
    monkeypatch.setattr(where, "faustus_urls", backend.candidates)
    monkeypatch.setattr(where, "forget", lambda: None)
    monkeypatch.setattr(httpx, "AsyncClient", backend.client)

    def app_for(base=BASE):
        app = FastAPI()
        copilot.install_copilot(app, "qa", tmp_path, app_name="QA Hoard", faustus_urls=[base], token="")
        return app, (tmp_path / "copilot-space-id").read_text(encoding="utf-8")

    return backend, app_for


def publication(response, where, base=None):
    assert response.status_code == 200
    assert response.json()["destination"] == where
    assert response.json()["settings_url"] == (base.rstrip("/") + "/studio/settings" if base else None)


@pytest.mark.parametrize("online", [False, True])
def test_plain_info_is_local_even_on_cold_start(rig, online):
    backend, app_for = rig
    backend.online = online
    app, data_space = app_for()
    got = TestClient(app).get(INFO)
    publication(got, "unknown")
    assert got.json() == {
        "app_id": "qa",
        "app_name": "QA Hoard",
        "data_space_id": data_space,
        "panel_url": "/api/copilot/panel.js",
        "server": "/",
        "tool_server_id": "qa",
        "settings_url": None,
        "destination": "unknown",
    }
    assert backend.discoveries == backend.probes == []


def test_plain_info_retains_published_destination_after_expiry(rig, monkeypatch):
    backend, app_for = rig
    app, _ = app_for()
    client = TestClient(app)
    assert client.get("/api/copilot/panel.js").status_code == 200
    moment = time.monotonic
    with monkeypatch.context() as later:
        later.setattr(time, "monotonic", lambda: moment() + 21)
        publication(client.get(INFO), "pc", BASE)
    assert len(backend.discoveries) == len(backend.probes) == len(backend.relay_calls) == 1


@pytest.mark.parametrize(("base", "dest"), [
    ("http://127.0.0.2:57001", "pc"), ("http://localhost:57001", "pc"),
    ("http://[::1]:57001", "pc"), ("http://qa.invalid:57001", "remote"),
])
def test_recheck_probes_again_while_cached_and_classifies_destination(rig, base, dest):
    backend, app_for = rig
    app, _ = app_for(base)
    client = TestClient(app)
    assert client.get("/api/copilot/panel.js").status_code == 200
    got = client.get(INFO, params={"recheck": 1})
    assert len(backend.discoveries) == len(backend.probes) == 2
    publication(got, dest, base)
    publication(client.get(INFO), dest, base)
    assert len(backend.probes) == 2


def test_failed_recheck_clears_publication(rig):
    backend, app_for = rig
    app, _ = app_for()
    client = TestClient(app)
    assert client.get("/api/copilot/panel.js").status_code == 200
    backend.online = False
    got = client.get(INFO, params={"recheck": 1})
    assert got.status_code == 503
    assert got.json()["detail"] == "Faustus copilot is unavailable on the configured endpoints"
    publication(client.get(INFO), "unknown")
    assert len(backend.discoveries) == len(backend.probes) == 2


def test_relay_connect_failure_clears_publication(rig):
    backend, app_for = rig
    app, _ = app_for()
    client = TestClient(app)
    assert client.get("/api/copilot/panel.js").status_code == 200
    backend.relay_down = True
    got = client.post("/api/copilot/proxy", json={"path": "/api/chat/qa", "method": "GET"})
    assert got.status_code == 503
    assert got.json()["detail"] == "Faustus copilot connection failed"
    publication(client.get(INFO), "unknown")
    assert len(backend.discoveries) == len(backend.probes) == 1
    assert len(backend.relay_calls) == 2


@pytest.mark.parametrize("query", [{}, {"recheck": "0"}, {"recheck": "false"}])
def test_false_recheck_is_plain(rig, query):
    backend, app_for = rig
    app, _ = app_for()
    publication(TestClient(app).get(INFO, params=query), "unknown")
    assert backend.discoveries == backend.probes == []


def test_plain_info_does_not_wait_for_pending_recheck(rig):
    backend, app_for = rig
    app, _ = app_for()

    async def exercise():
        async with REAL_ASYNC_CLIENT(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            assert (await client.get("/api/copilot/panel.js")).status_code == 200
            backend.entered = asyncio.Event()
            backend.release = asyncio.Event()
            slow = asyncio.create_task(client.get(INFO, params={"recheck": 1}))
            try:
                await asyncio.wait_for(backend.entered.wait(), timeout=1)
                assert not slow.done()
                publication(await asyncio.wait_for(client.get(INFO), timeout=1), "pc", BASE)
                assert len(backend.discoveries) == len(backend.probes) == 2
            finally:
                backend.release.set()
                await slow
            publication(slow.result(), "pc", BASE)

    asyncio.run(exercise())


@pytest.mark.parametrize(("old_path", "blocked_upstream", "error"), [
    pytest.param(INFO, "/api/hoard-copilot/capabilities",
                 "Faustus copilot is unavailable on the configured endpoints", id="recheck"),
    pytest.param("/api/copilot/panel.js", "/api/hoard-copilot/panel.js",
                 "Faustus copilot connection failed", id="relay"),
])
def test_old_failure_does_not_clear_a_newer_publication(rig, monkeypatch, old_path, blocked_upstream, error):
    backend, app_for = rig
    app, data_space = app_for()

    async def exercise():
        async with REAL_ASYNC_CLIENT(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            publication(await client.get(INFO, params={"recheck": 1}), "pc", BASE)
            entered, release = asyncio.Event(), asyncio.Event()
            original = backend.upstream
            block_next = True

            async def delay_one_upstream(request):
                nonlocal block_next
                if block_next and request.url.path == blocked_upstream:
                    block_next = False
                    entered.set()
                    await release.wait()
                    if old_path == INFO:
                        return httpx.Response(503)
                    raise httpx.ConnectError("synthetic delayed relay failure", request=request)
                return await original(request)

            monkeypatch.setattr(backend, "upstream", delay_one_upstream)
            old_params = {"recheck": 1} if old_path == INFO else {}
            old = asyncio.create_task(client.get(old_path, params=old_params))
            try:
                await asyncio.wait_for(entered.wait(), timeout=3)
                assert not old.done()
                publication(await asyncio.wait_for(client.get(INFO, params={"recheck": 1}), timeout=3), "pc", BASE)
                publication(await client.get(INFO), "pc", BASE)
            finally:
                release.set()
                failed = await asyncio.wait_for(old, timeout=3)
            assert failed.status_code == 503
            assert failed.json()["detail"] == error
            after = await client.get(INFO)
            assert after.json()["data_space_id"] == data_space
            publication(after, "pc", BASE)

    asyncio.run(exercise())


def test_launcher_mount_requests_a_fresh_info_read(rig):
    backend, app_for = rig
    app, _ = app_for()
    launcher = TestClient(app).get("/api/copilot/launcher.js")
    assert launcher.status_code == 200
    fetch = next(line for line in launcher.text.splitlines() if "fetch('/api/copilot/info" in line)
    assert "fetch('/api/copilot/info?recheck=1'," in fetch
    assert "cache: 'no-store'" in fetch
    assert backend.discoveries == backend.probes == []


@pytest.mark.parametrize(("query", "rechecks"), RECHECK_CASES, ids=RECHECK_IDS)
def test_recheck_values_follow_the_shared_rule(rig, query, rechecks):
    backend, app_for = rig
    app, _ = app_for()
    got = TestClient(app).get(INFO + query)
    assert got.status_code == 200, got.text
    publication(got, "pc" if rechecks else "unknown", BASE if rechecks else None)
    assert len(backend.probes) == (1 if rechecks else 0)


@pytest.mark.parametrize(("query", "rechecks"), RECHECK_CASES, ids=RECHECK_IDS)
def test_recheck_value_matches_the_table(query, rechecks):
    from urllib.parse import parse_qs
    values = parse_qs(query.lstrip("?"), keep_blank_values=True).get("recheck")
    assert copilot.recheck_value(values[-1] if values else None) is rechecks
