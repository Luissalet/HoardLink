import asyncio
import importlib
import json
import threading
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import pytest

from hoard_link import lease

lease_mod = importlib.import_module("hoard_link.lease")


@pytest.fixture
def transport(monkeypatch):
    def install(respond, **options):
        def fetch(url, body=None, **_):
            return respond(urlsplit(url).path, body)

        def handle(request):
            body = json.loads(request.content) if request.content else None
            status, reply = respond(request.url.path, body)
            if status is None:
                raise httpx.ReadError("connection dropped", request=request)
            return httpx.Response(status, json=reply)

        monkeypatch.setattr(lease_mod._hubclient, "fetch", fetch)
        client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        held = lease(vram_mb=1, hub_url="http://127.0.0.1:1", autostart=False,
                     client=client, **options)
        return held, client

    return install


@pytest.mark.asyncio
@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("renewed", [False, True], ids=["initial-grant", "renewed-grant"])
async def test_transport_loss_expires_last_confirmed_grant(monkeypatch, transport, asynchronous, renewed):
    now = 1000.0
    expires = 1120.0
    last_confirmed_expiry = 1160.0 if renewed else expires
    failed = threading.Event()
    renewal_count = 0

    def respond(path, body):
        nonlocal renewal_count
        if path == "/api/health":
            return 200, {"ok": True, "service": "hoard-hub"}
        if path == "/api/lease/request":
            return 200, {"ok": True, "state": "granted", "lease_id": "held", "gpu": 0, "expires_at": expires}
        if path == "/api/lease/renew":
            renewal_count += 1
            if renewed and renewal_count == 1:
                return 200, {"ok": True, "lease_id": "held", "expires_at": last_confirmed_expiry}
            failed.set()
            return None, None
        assert path == "/api/lease/release"
        return 200, {"ok": True}

    monkeypatch.setattr(lease_mod, "time", SimpleNamespace(time=lambda: now, monotonic=lambda: now))
    held, client = transport(respond)
    monkeypatch.setattr(held, "_renew_every", lambda: 0.001)
    async with client:
        try:
            if asynchronous:
                await held.aacquire()
            else:
                held.acquire()
            assert await asyncio.to_thread(failed.wait, 5)
            assert held.info["expires_at"] == last_confirmed_expiry
            now = last_confirmed_expiry - 0.01
            assert held.state == "granted"
            now = last_confirmed_expiry
            assert held.state == "lost"
        finally:
            if asynchronous:
                await held.arelease()
            else:
                held.release()
        assert held.state == "released"
