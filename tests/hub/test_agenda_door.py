"""The calendar of a computer read and changed from a phone through the real door, with and without signal, and its subscription."""

from __future__ import annotations

import asyncio
import threading
import urllib.error
import urllib.request

import pytest

from hoard_link.hub.loopback_ports import free_loopback_ports
from hoard_link.hub.server import make_server
from hoard_link.hub.travel_front import Front

from ..commons.line import Line
from . import _agenda_year as year
from ._hub_fakes import wait_for

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def away(tmp_path):
    hub, apps = year.build(tmp_path)
    year.settle(hub, lambda: year.NOW.timestamp())
    server = make_server(hub)
    threading.Thread(target=lambda: server.serve_forever(poll_interval=0.05), daemon=True).start()
    data, (listen, outside) = tmp_path / "data", free_loopback_ports(2)
    address = f"http://pc.localhost:{outside}"                                        # not this computer for the page, and as trusted as the HTTPS name of a real one
    front = Front({"home": True, "hub": {"port": hub.config.port, "token_file": str(data / "mcp-token"), "launch_file": str(data / "hub-ui-launch-token")},
                   "routes": [{"app": "hub", "name": "Hub", "port": hub.config.port, "listen": listen, "public": address}]}, state=lambda: {"phase": "active"})
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    asyncio.run_coroutine_threadsafe(front.open(), loop).result(10)
    line = Line(listen, outside)
    yield hub, apps, address, line
    line.sock.close()
    asyncio.run_coroutine_threadsafe(front.close(), loop).result(10)
    loop.call_soon_threadsafe(lambda: [task.cancel() for task in asyncio.all_tasks(loop)])
    loop.call_soon_threadsafe(loop.stop)
    server.shutdown()
    hub.close()
    for app in apps.values():
        app.close()


def test_the_tabs_of_a_phone_share_one_connection_through_the_door_and_lose_nothing_without_signal(away):
    from .test_stream_browser import COUNT, HEAR
    hub, _apps, address, line = away
    with playwright.sync_playwright() as p:
        try:
            browser = p.chromium.launch(args=["--no-proxy-server"])
        except playwright.Error as exc:
            pytest.skip(str(exc)[:80])
        context = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-ES")
        context.add_init_script(COUNT)
        pages = [context.new_page() for _ in range(3)]
        for page, path in zip(pages, ("/map?screen=1",) * 3):
            page.goto(address + path)
            page.wait_for_function("window.hubEvents?.live", timeout=20000)
            page.evaluate(HEAR)
        assert sum(q.evaluate("window.__streams.filter(s => s.readyState !== 2).length") for q in pages) == 1
        said = lambda n: hub.events.emit("prueba.uno", source="hub", data={"n": n})                       # noqa: E731
        heard = lambda want, s: all(wait_for(lambda q=q: q.evaluate("window.__ids") == want, timeout=s, step=0.05) for q in pages)      # noqa: E731
        said(1)
        assert heard([1], 1.5)
        line.up = False
        assert wait_for(lambda: not any(q.evaluate("hubEvents.live") for q in pages), timeout=10)
        said(2)
        said(3)
        line.up = True
        assert heard([1, 2, 3], 15)
        browser.close()


def test_the_subscription_goes_through_the_door(away):
    hub, _apps, address, _line = away
    agenda = hub.facet("agenda")
    agenda.book.save_feed({"name": "Móvil", "what": {}})
    path = "/calendar/" + agenda.feeds(look=False)["feeds"][0]["urls"]["here"].rsplit("/", 1)[1]

    def read(where):
        request = urllib.request.Request("http://127.0.0.1:" + address.rsplit(":", 1)[1] + where, headers={"Host": address.split("//")[1], "User-Agent": "CalendarAgent"})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=30) as answer:
            return answer.headers.get("Content-Type"), answer.read().decode()
    kind, text = read(path)
    assert kind.startswith("text/calendar") and "TZID=Asia/Tokyo" in text
    with pytest.raises(urllib.error.HTTPError) as refused:
        read("/calendar/" + "x" * 32 + ".ics")
    assert refused.value.code == 404
