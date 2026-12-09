"""What a renewal 404 means for a held GPU lease, and what a lost hub means for a queued one.

Only the hub's own answer for this lease (its 404 names the lease) says the lease is gone: it is lost at once, renewals
stop and nothing is released, because the hub may already have given that memory to another holder. Any other 404 (a
proxy, another server on the port) only stops the renewals, and the lease is still released when it ends."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from hoard_link import Lease, lease

from .test_lease_client import live_hub  # noqa: F401  (fixture)
from .test_lease_expiry import lease_mod, transport  # noqa: F401  (fixture)


def _granted(monkeypatch):
    held = Lease(1024, "synthetic", autostart=False)
    held.lease_id, held.via, held.state = "L1", "hub", "granted"
    monkeypatch.setattr(held, "_renew_every", lambda: 0.01)
    return held


HUB_REAPED = {"ok": False, "error": "unknown or expired lease", "lease_id": "L1"}
CASES = [
    pytest.param({"ok": False, "error": "not found"}, "granted", True, id="other-404"),
    pytest.param({"ok": False, "error": "unknown or expired lease", "lease_id": "L0"}, "granted", True,
                 id="404-for-another-lease"),
    pytest.param(None, "granted", True, id="404-without-body"),
    pytest.param(HUB_REAPED, "lost", False, id="reaped"),
]


@pytest.mark.parametrize("reply, state, released", CASES)
def test_sync_renewal_404_is_lost_only_when_the_hub_names_the_lease(monkeypatch, reply, state, released):
    held = _granted(monkeypatch)
    posts, renewed = [], threading.Event()

    def post(path, body, timeout=None):
        posts.append(path)
        if path.endswith("/renew"):
            renewed.set()
            return 404, reply
        return 200, {"ok": True}

    monkeypatch.setattr(held, "_post", post)
    held._start_renewer_thread()
    assert renewed.wait(3)
    held._thread.join(3)
    assert not held._thread.is_alive()   # renewals stop either way
    assert held.state == state
    held.release()
    assert ("/api/lease/release" in posts) is released
    assert held.state == "released"


@pytest.mark.parametrize("reply, state, released", CASES)
def test_async_renewal_404_is_lost_only_when_the_hub_names_the_lease(monkeypatch, reply, state, released):
    held = _granted(monkeypatch)
    posts = []

    async def apost(path, body, timeout=None):
        posts.append(path)
        if path.endswith("/renew"):
            return 404, reply
        return 200, {"ok": True}

    monkeypatch.setattr(held, "_apost", apost)

    async def run():
        await asyncio.wait_for(held._arenew_loop(), 3)
        assert held.state == state
        await held.arelease()

    asyncio.run(run())
    assert ("/api/lease/release" in posts) is released
    assert held.state == "released"


def test_a_renewal_answer_after_release_does_not_change_the_state(monkeypatch):
    held = _granted(monkeypatch)
    in_flight, answer = threading.Event(), threading.Event()
    posts = []

    def post(path, body, timeout=None):
        posts.append(path)
        if path.endswith("/renew"):
            in_flight.set()
            assert answer.wait(3)
            return 404, HUB_REAPED   # the release below already removed it
        return 200, {"ok": True}

    monkeypatch.setattr(held, "_post", post)
    held._start_renewer_thread()
    renewer = held._thread
    assert in_flight.wait(3)
    releaser = threading.Thread(target=held.release)
    releaser.start()
    time.sleep(0.05)
    answer.set()
    releaser.join(3)
    renewer.join(3)
    assert held.state == "released" and posts.count("/api/lease/release") == 1


def test_a_lease_the_live_hub_reaped_is_lost_and_not_released(live_hub):  # noqa: F811
    hub, url = live_hub
    with lease(vram_mb=6000, purpose="whisper", owner="scribe", hub_url=url, ttl_s=6) as held:
        assert held.state == "granted"
        assert hub.leases.release(held.lease_id)["ok"]   # the hub drops it behind the holder's back
        taken = hub.leases.request(owner="other", vram_mb=20000, gpu=0)
        assert taken["state"] == "granted"                # and the memory goes to someone else
        deadline = time.monotonic() + 5
        while held.state != "lost" and time.monotonic() < deadline:
            time.sleep(0.05)
        assert held.state == "lost"
        held._thread.join(3)
        assert not held._thread.is_alive()   # renewals stopped
    assert held.state == "released"
    assert [entry["lease_id"] for entry in hub.leases.status()["leases"]] == [taken["lease_id"]]


@pytest.mark.asyncio
@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
async def test_a_queued_request_is_released_before_the_local_fallback(monkeypatch, transport, asynchronous):  # noqa: F811
    requests, releases = [], []

    def respond(path, body):
        if path == "/api/health":
            return 200, {"ok": True, "service": "hoard-hub"}
        if path == "/api/lease/release":
            releases.append(body["lease_id"])
            return 200, {"ok": True}
        requests.append(body)
        if len(requests) == 1:
            return 200, {"ok": True, "state": "queued", "lease_id": "queued", "position": 1}
        return None, None   # the hub stops answering while the request waits

    monkeypatch.setattr(lease_mod, "gpu_free_mb", lambda: [])
    held, client = transport(respond, timeout_s=5)
    async with client:
        if asynchronous:
            await held.aacquire()
        else:
            held.acquire()
        assert held.via == "local" and held.state == "local" and held.lease_id is None
        assert releases == ["queued"]
        assert requests[1]["lease_id"] == "queued"


@pytest.mark.asyncio
@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
async def test_no_release_is_sent_when_the_first_request_finds_no_hub(monkeypatch, transport, asynchronous):  # noqa: F811
    releases = []

    def respond(path, body):
        if path == "/api/health":
            return 200, {"ok": True, "service": "hoard-hub"}
        if path == "/api/lease/release":
            releases.append(body["lease_id"])
            return 200, {"ok": True}
        return None, None

    monkeypatch.setattr(lease_mod, "gpu_free_mb", lambda: [])
    held, client = transport(respond)
    async with client:
        if asynchronous:
            await held.aacquire()
        else:
            held.acquire()
        assert held.via == "local" and releases == []
