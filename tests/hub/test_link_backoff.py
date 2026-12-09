"""A model server that refuses the Hub's credentials is asked again after an exponentially growing pause, the refusal
is logged once and listed in the Link status, and nothing else the Link asks is held back."""
from __future__ import annotations

import asyncio
import logging

import httpx

from hoard_link.hub.config import HubConfig
from hoard_link.hub.link_backoff import AuthBackoffTransport, find, watched
from hoard_link.hub.linkchat import LinkService

from .conftest import free_port

MODELS = "http://10.0.0.5:30001/v1/models"


def _transport(answers):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        status = answers.pop(0) if answers else 200
        return httpx.Response(status, json={"data": [{"id": "m"}]} if status == 200 else {"error": "no"})

    return httpx.MockTransport(handler), calls


def _get(transport, url):
    async def run():
        async with httpx.AsyncClient(transport=transport) as client:
            return (await client.get(url)).status_code
    return asyncio.run(run())


def test_rejections_back_off_exponentially_and_are_logged_once(caplog):
    inner, calls = _transport([401, 401, 403, 401])
    now = [0.0]
    backoff = AuthBackoffTransport(inner, base_s=30, max_s=120, clock=lambda: now[0], wall=lambda: 1.0)
    # AsyncClient closes its transport on exit: keep it open across the calls of this test
    backoff.aclose = lambda: asyncio.sleep(0)
    caplog.set_level(logging.INFO, logger="hoard_hub.link")
    assert _get(backoff, MODELS) == 401 and len(calls) == 1
    assert _get(backoff, MODELS) == 401 and len(calls) == 1                  # answered by the back-off, not the server
    row = backoff.rejected()[0]
    assert row["url"] == "http://10.0.0.5:30001/v1/models" and row["failures"] == 1 and row["retry_in_s"] == 30
    assert row["state"] == "credentials_rejected" and row["suppressed"] == 1
    pauses = []
    for _ in range(3):
        now[0] += backoff.rejected()[0]["retry_in_s"] + 0.1
        _get(backoff, MODELS)
        pauses.append(backoff.rejected()[0]["retry_in_s"])
    assert len(calls) == 4 and pauses == [60, 120, 120]                       # doubling, capped
    warnings = [r for r in caplog.records if "credentials rejected" in r.getMessage()]
    assert len(warnings) == 1 and warnings[0].levelno == logging.WARNING
    now[0] += 121
    assert _get(backoff, MODELS) == 200 and backoff.rejected() == []          # answers again: the pause ends
    assert any("answers again" in r.getMessage() for r in caplog.records)


def test_other_requests_are_never_held_back():
    inner, calls = _transport([401, 401, 401])
    backoff = AuthBackoffTransport(inner, clock=lambda: 0.0)
    backoff.aclose = lambda: asyncio.sleep(0)
    assert _get(backoff, "http://127.0.0.1:7001/api/models") == 401
    assert _get(backoff, "http://127.0.0.1:7001/api/models") == 401
    assert len(calls) == 2 and backoff.rejected() == []
    assert watched(httpx.Request("GET", MODELS)) and not watched(httpx.Request("POST", MODELS))


def test_the_link_uses_it_and_reports_it(tmp_path):
    svc = LinkService(HubConfig(port=free_port(), data_dir=str(tmp_path / "data"), roots=[], icon_dirs=[],
                                faustus_urls=["http://127.0.0.1:1"]))
    try:
        svc._default_link("hub")
        backoff = find(svc._shared_client)
        assert isinstance(backoff, AuthBackoffTransport)
        backoff._observe("http://10.0.0.5:30001/v1/models", 401)
        status = svc._with_gate({"ok": True})
        assert status["credentials_rejected"][0]["status"] == 401
    finally:
        svc.close()