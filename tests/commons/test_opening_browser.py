"""Opening something is one gesture: a window where there is one, this page on a phone, the Hub's frame on a trip."""
from __future__ import annotations

import json
from urllib.parse import urlsplit

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from hoard_link import fam_gestures                                               # noqa: E402

URI = "hoard://demo/chapter/9"
THERE = "http://127.0.0.1:5290/c/9"


@pytest.fixture(scope="module")
def chromium():
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"no browser: {exc}")
        yield browser
        browser.close()


def opened(chromium, answer, *, app="hub", host="hub.test", phone=False, before="", run=f"hoardGestures.openThing({{uri: '{URI}', title: 'El desván', locator: 'p. 4'}})", status=200):
    """What the page asked and where it went, for one answer of the Hub."""
    page = chromium.new_context(viewport={"width": 390, "height": 800}, **({"has_touch": True, "is_mobile": True} if phone else {})).new_page()
    asked, went = [], []

    def reply(route):
        path = urlsplit(route.request.url).path
        send = lambda body, kind="application/json", code=200: route.fulfill(status=code, content_type=kind, body=body if isinstance(body, (str, bytes)) else json.dumps(body))  # noqa: E731
        if urlsplit(route.request.url).hostname != host or urlsplit(route.request.url).port:
            went.append(route.request.url)
            return send("<!doctype html><title>there</title>", "text/html")
        if path == "/":
            return send(f'<!doctype html><html lang="es"><head><title>x</title></head><body><script>window.went = [];{before}</script><script type="module" src="/api/family/gestures.js"></script></body></html>', "text/html")
        if path == fam_gestures.INFO_PATH:
            return send({**fam_gestures.describe({}, app, app.title()), **({"hub": ""} if app == "hub" else {})})
        if packed := fam_gestures.serve_file(path):
            return send(packed[0], packed[1])
        if route.request.method == "POST" and path.endswith("/open"):
            asked.append((path, route.request.post_data_json))
            return send(answer, code=status)
        return send({"ok": True, "items": [], "things": [], "blocks": [{"as": "text", "text": "Subió al desván."}]})

    page.context.route("**/*", reply)
    page.goto(f"http://{host}/")
    page.wait_for_function("window.hoardGestures?.openThing && document.querySelector('hoard-gestures')")
    tabs = len(page.context.pages)
    page.evaluate(f"() => {{ {run} }}")
    page.wait_for_timeout(500)
    here = page.url
    found = {"asked": asked, "went": went, "tab": len(page.context.pages) > tabs, "here": here, "told": page.evaluate("window.went || []") if here.startswith(f"http://{host}") else [],
             "text": page.evaluate("document.querySelector('hoard-gestures')?.shadowRoot?.textContent || ''") if here.startswith(f"http://{host}") else ""}
    page.context.close()
    return found


def test_on_the_computer_the_hub_opens_the_window_and_the_page_stays(chromium):
    got = opened(chromium, {"ok": True, "opened": True, "mode": "window", "url": THERE, "app": "demo"}, host="localhost")
    path, body = got["asked"][0]
    assert path == "/api/open" and body["mode"] == "window" and body["start"] is True and body["locator"] == "p. 4" and "page" in body["origin"]
    assert not got["went"] and not got["tab"] and got["here"] == "http://localhost/"


def test_from_another_computer_the_page_goes_to_the_address_that_reaches_it(chromium):
    got = opened(chromium, {"ok": True, "opened": False, "mode": "page", "url": THERE, "app": "demo"})
    assert got["asked"][0][1]["mode"] == "page" and got["tab"] and got["went"] == ["http://hub.test:5290/c/9"]


def test_on_a_phone_the_same_page_goes(chromium):
    got = opened(chromium, {"ok": True, "opened": False, "mode": "page", "url": THERE, "app": "demo"}, phone=True)
    assert not got["tab"] and got["here"] == "http://hub.test:5290/c/9"
    app = opened(chromium, {"ok": True, "mode": "url", "url": "http://127.0.0.1:5290/", "app": "demo"}, phone=True, run="hoardGestures.openApp('demo')")
    assert app["asked"] == [("/api/apps/demo/open", {"mode": "page"})] and app["here"] == "http://hub.test:5290/"


def test_without_a_connection_an_app_that_works_without_one_opens_where_it_was(chromium):
    lost = "const send = window.fetch; window.fetch = (url, o) => o?.method === 'POST' && window.lost ? Promise.reject(new TypeError('no network')) : send(url, o);"
    away = "window.HubAway = {open: (url, at) => window.went.push([url, at.app, at.name])};"
    twice = "hoardGestures.openApp('demo').then(() => { window.lost = true; return hoardGestures.openApp('demo'); })"
    there = ["https://spark.test:5290/", "demo", "Demo"]
    said = {"ok": True, "mode": "url", "url": there[0], "app": "demo", "name": "Demo"}
    assert opened(chromium, {**said, "offline": True}, phone=True, before=lost + away, run=twice)["told"] == [there, there]
    got = opened(chromium, said, phone=True, before=lost + away, run=twice)
    assert got["told"] == [there] and "no responde" in got["text"]                                    # it would only show the browser's own error


@pytest.mark.parametrize("phone", [True, False])
def test_on_a_trip_it_opens_inside_the_hub_whoever_asks(chromium, phone):
    away = "window.HubAway = {open: (url, at) => window.went.push([url, at.app, at.name])};"
    said = {"ok": True, "opened": False, "mode": "url", "url": "https://spark.test:5290/c/9", "app": "demo", "app_name": "Demo"}
    assert opened(chromium, said, phone=phone, before=away)["told"] == [["https://spark.test:5290/c/9", "demo", "Demo"]]
    framed = "window.name = 'hoard-away'; Object.defineProperty(window, 'parent', {value: {postMessage: (d) => window.went.push([d.type, d.url, d.app])}});"
    got = opened(chromium, said, app="other", host="other.test", phone=phone, before=framed)
    assert got["told"] == [["hoard-open", "https://spark.test:5290/c/9", "demo"]] and got["asked"][0][1]["mode"] == "page"


def test_an_app_on_a_spark_keeps_the_address_the_hub_named(chromium):
    got = opened(chromium, {"ok": True, "opened": False, "mode": "headless", "url": THERE, "app": "demo"}, app="other", host="other.test")
    assert got["asked"][0][0].endswith("/api/open") and got["asked"][0][1]["mode"] == "window" and got["went"] == [THERE]


def test_what_only_opens_on_its_computer_is_shown_here_and_a_stopped_app_is_not_followed(chromium):
    only = {"ok": False, "code": "only_here", "error": "Demo only opens on its own computer", "url": "", "note": {"es": "Demo solo se abre en su ordenador.", "en": "Demo only opens on its own computer."}}
    got = opened(chromium, only, phone=True, status=409)
    assert "Demo solo se abre en su ordenador." in got["text"] and "Convertir en" in got["text"] and not got["went"]
    down = {"ok": False, "code": "unavailable", "error": "demo is not running and cannot be started here", "url": THERE, "note": {"es": "Demo está parada y el Hub no puede arrancarla.", "en": "Demo is stopped."}}
    got = opened(chromium, down, phone=True, status=409)
    assert "Demo está parada" in got["text"] and not got["went"]


def test_from_a_page_of_another_machine_a_phone_does_not_go_where_nothing_answers(chromium):
    got = opened(chromium, {"ok": True, "opened": False, "mode": "page", "url": THERE, "app": "demo"}, app="other", host="spark.test", phone=True)
    assert got["asked"][0][1]["mode"] == "page" and not got["went"] and "Solo se abre en su ordenador" in got["text"] and "Convertir en" in got["text"]
    got = opened(chromium, {"ok": True, "opened": False, "mode": "page", "url": "http://pc.test:5290/c/9", "app": "demo"}, app="other", host="spark.test", phone=True)
    assert got["went"] == ["http://pc.test:5290/c/9"]                              # the Hub's computer is open to the phone, and this is its address
