from types import SimpleNamespace

import pytest

from hoard_link import LeaseTimeout
from tests.hub.test_lease_expiry import lease_mod, transport

@pytest.mark.asyncio
@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("elapsed", [1.99, 2.0, 2.01], ids=["before", "at", "after"])
async def test_missing_queued_lease_respects_acquisition_deadline(monkeypatch, transport, asynchronous, elapsed):
    now = 0.0
    requests = []
    releases = []

    def respond(path, body):
        nonlocal now
        if path == "/api/health":
            return 200, {"ok": True, "service": "hoard-hub"}
        if path == "/api/lease/release":
            releases.append(body["lease_id"])
            return 200, {"ok": True}
        assert path == "/api/lease/request"
        requests.append(body)
        if len(requests) == 1:
            return 200, {"ok": True, "state": "queued", "lease_id": "queued", "position": 3}
        if len(requests) == 2:
            now = elapsed
            return 404, {"ok": False, "lease_id": "queued"}
        return 200, {"ok": True, "state": "granted", "lease_id": "next", "gpu": 0}

    monkeypatch.setattr(lease_mod, "time", SimpleNamespace(time=lambda: now, monotonic=lambda: now))
    held, client = transport(respond, timeout_s=2)
    async with client:
        try:
            if elapsed < 2:
                if asynchronous:
                    await held.aacquire()
                else:
                    held.acquire()
                assert held.state == "granted" and held.lease_id == "next"
                assert len(requests) == 3 and "lease_id" not in requests[-1]
            else:
                with pytest.raises(LeaseTimeout) as error:
                    if asynchronous:
                        await held.aacquire()
                    else:
                        held.acquire()
                assert error.value.position == 3
                assert len(requests) == 2
                assert releases == []
            assert requests[1] == {"lease_id": "queued", "wait": True, "wait_s": 2.0}
        finally:
            if held.state != "released":
                if asynchronous:
                    await held.arelease()
                else:
                    held.release()
