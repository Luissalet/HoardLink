"""The way back: what is opened from one window says where from, and goes back to it with the row and the scroll."""
from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

import pytest

from hoard_link import fam_gestures, fam_open
from hoard_link.hub import arrivals, facets

from ._hub_fakes import FakeApp, make_hub

OPEN = [{"uri": "hoard://kafka/document/{id}", "path": "/#/documents/{id}"}]
LINKS = [{"uri": "hoard://links/link/{id}", "path": "/#/link/{id}"}]


@pytest.fixture
def hub(tmp_path, monkeypatch):
    made = make_hub(tmp_path, [FakeApp("kafka"), FakeApp("links")])
    made.get("kafka").family["open"], made.get("links").family["open"] = OPEN, LINKS
    made.shown = []
    for module in (arrivals, facets.importlib.import_module("hoard_link.hub.open_uri")):
        monkeypatch.setattr(module, "open_window", lambda url, app_id, *a, **k: made.shown.append((app_id, url, k.get("home"))) or {"ok": True, "mode": "window"})
    return made


def ask(hub, method, path, caller, **data):
    request = facets.Request(method, path, {k: [str(v)] for k, v in data.items()} if method == "GET" else {}, data if method == "POST" else {},
                             caller=lambda: caller, agent=lambda: False)
    return facets.dispatch(list(hub._facets_by_id.values()), request)


def test_an_item_opened_from_an_app_goes_back_to_its_page(hub):
    origin = {"page": "/#/documents/41", "title": "Contrato", "row": "hoard://links/link/5", "scroll": [["#list", 300], ["", 40.0]]}
    assert ask(hub, "POST", "/api/open", "kafka", uri="hoard://links/link/5", title="El precio del alquiler", origin=origin)["opened"]
    base, home = hub.get("links").url.rstrip("/"), hub.get("kafka").url.rstrip("/")
    assert hub.shown[-1][:2] == ("links", base + "/#/link/5") and hub.shown[-1][2].rstrip("/") == base
    got = ask(hub, "GET", "/api/arrival", "links", page="/#/link/5")
    assert got["found"] and got["exact"] and got["origin"]["app"] == "kafka" and got["origin"]["title"] == "Contrato" and "row" not in got["origin"]
    assert ask(hub, "GET", "/api/arrival", "links", page="/#/other")["exact"] is False                 # the app rewrote its address as it loaded
    assert ask(hub, "GET", "/api/arrival", "kafka", page="/#/documents/41") == {"ok": True, "found": False}
    back = ask(hub, "POST", "/api/arrival/back", "links", id=got["id"])
    assert back["opened"] and back["url"] == home + "/#/documents/41" and hub.shown[-1][:2] == ("kafka", back["url"])
    came = ask(hub, "GET", "/api/arrival", "kafka", page="/#/documents/41")["returned"]
    assert came["row"] == "hoard://links/link/5" and came["scroll"] == [["#list", 300], ["", 40]]
    assert "returned" not in ask(hub, "GET", "/api/arrival", "kafka", page="/#/elsewhere")
    assert arrivals.ArrivalsFacet(hub).find("links", "/#/link/5")["found"]                              # it survives a restart of the Hub


def test_the_hub_search_an_app_that_says_nothing_and_what_is_refused(hub):
    old = {"view": "search", "hash": "#hub/search?q=alquiler&sel=hoard%3A%2F%2Fkafka%2Fdocument%2F41", "label": "alquiler"}
    ask(hub, "POST", "/api/open", "ui", uri="hoard://kafka/document/41", origin=old)
    got = ask(hub, "GET", "/api/arrival", "kafka", page="/#/documents/41")
    assert got["origin"]["app"] == "hub" and got["origin"]["view"] == "search" and got["origin"]["hash"] == old["hash"]
    assert ask(hub, "POST", "/api/arrival/back", "kafka", uri="hoard://kafka/document/41")["url"].endswith("/" + old["hash"])
    ask(hub, "POST", "/api/open", "kafka", uri="hoard://links/link/6")                                   # opened by the app's own server: its window is enough
    assert ask(hub, "POST", "/api/arrival/back", "links", app="links")["url"] == hub.get("kafka").url.rstrip("/") + "/"
    for page in ("https://other.example/", "//other.example/", "javascript:1", "/a b", "/" + "x" * 5000):
        assert arrivals.clean_origin({"page": page}, "ui") is None
        assert arrivals.clean_origin({"page": page}, "kafka") == {"app": "kafka", "page": None}
    assert ask(hub, "POST", "/api/arrival/back", "links", id="nothing")["status"] == 404
    assert ask(hub, "GET", "/api/arrival", None, page="/")["status"] == 401
    tool = hub.facet("today_home").handlers()["hub_return_point"]
    assert tool({"app": "links"})["origin"]["app"] == "kafka" and tool({"app": "links", "go": True})["opened"]


def test_the_page_that_opens_is_known_by_its_referer():
    assert fam_open.page_origin(None, "http://127.0.0.1:5200/papers/4?tab=2") == {"page": "/papers/4?tab=2"}
    assert fam_open.page_origin(None, "http://127.0.0.1:5200/") == {}                                     # any page of an app that routes with #
    assert fam_open.page_origin({"page": "/#/x", "title": "X", "other": 1}, "http://127.0.0.1:5200/y") == {"page": "/#/x", "title": "X"}


# ------------------------------------------------------------------------------------------------------------ in a browser

def rows(app, kind):
    return "".join(f'<li tabindex="0" data-hoard-thing="hoard://{app}/{kind}/{n}"><b>{kind} {n}</b></li>' for n in range(1, 121))


def html(app):
    other = rows("links", "link") if app == "kafka" else rows("kafka", "document")
    place = "place: () => ({title: 'alquiler', view: 'search'})," if app == "hub" else ""
    return (f'<!doctype html><html lang="es"><head><title>{app.title()}</title><style>li{{height:36px}}#list{{height:420px;overflow:auto}}</style></head><body><main><h1></h1><ul id="list">{other}</ul></main>'
            f"<script>window.hoardGestures={{{place}}}; const name=()=>{{document.querySelector('h1').textContent=location.hash.startsWith('#/')?'Ficha '+location.hash.split('/').pop():''}}; addEventListener('hashchange',name); name()</script>"
            '<script type="module" src="/api/family/gestures.js"></script></body></html>')


class Desktop:
    """Windows of a desktop: one per app, brought forward or taken to an address the way the shell does it."""

    def __init__(self, hub, context):
        self.hub, self.context, self.windows = hub, context, {}
        self.bases = {"hub": hub.config.url.rstrip("/"), **{a: hub.get(a).url.rstrip("/") for a in ("kafka", "links")}}
        for app, base in self.bases.items():
            context.route(base + "/**", (lambda name: lambda route: self.answer(name, route))(app))

    def answer(self, app, route):
        url = urlsplit(route.request.url)
        send = lambda body, kind="application/json", status=200: route.fulfill(status=status, content_type=kind, body=body if isinstance(body, (str, bytes)) else json.dumps(body))  # noqa: E731
        if url.path == "/":
            return send(html(app), "text/html")
        if url.path == fam_gestures.INFO_PATH:
            family = {"x-family": {"open": {"kafka": OPEN, "links": LINKS}.get(app, [])}}
            return send(fam_gestures.describe(family, app, app.title() + "'s Hoard"))
        if packed := fam_gestures.serve_file(url.path):
            return send(packed[0], packed[1])
        path = url.path.removeprefix(fam_gestures.HUB_PATH)
        allowed = fam_gestures.POST_ALLOWED if route.request.method == "POST" else fam_gestures.GET_ALLOWED
        if not allowed.fullmatch(path):
            return send({"ok": False}, status=404)
        data = route.request.post_data_json or {} if route.request.method == "POST" else {k: v[0] for k, v in parse_qs(url.query).items()}
        if path == "/api/tray":
            return send({"ok": True, "items": []})
        got = ask(self.hub, route.request.method, path, "ui" if app == "hub" else app, **data)
        return send(got or {"ok": False}, status=int((got or {}).get("status") or 200))

    def settle(self, window=True):
        """Do what the last ``open_window`` asked for."""
        app, url, _home = self.hub.shown[-1]
        app = "hub" if app == "_hub" else app
        page = self.windows.get(app)
        if page is None or page.is_closed():
            page = self.windows[app] = self.context.new_page()
            page.goto(url)
        elif page.url != url:
            page.goto(url)
        page.bring_to_front()
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        page.wait_for_function("window.hoardGestures?.goBack && document.querySelector('hoard-gestures')")
        return page


@pytest.fixture
def desktop(hub):
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except playwright.Error as exc:
            pytest.skip(str(exc)[:80])
        yield lambda **options: Desktop(hub, browser.new_context(locale="es-ES", **options))
        browser.close()


OPEN_ROW = "n => { const row = document.querySelectorAll('li')[n - 1]; row.scrollIntoView(); row.focus(); return hoardGestures.openThing(row); }"
SEEN = "(uri) => { const n = document.activeElement; const r = n.getBoundingClientRect(); return n.dataset.hoardThing === uri && r.top >= 0 && r.bottom <= innerHeight; }"


def opened(hub, before):
    from ._hub_fakes import wait_for
    wait_for(lambda: len(hub.shown) > before)


def test_from_a_search_to_a_document_to_a_link_and_back(hub, desktop):
    desk = desktop(viewport={"width": 1280, "height": 800})
    search = desk.windows["hub"] = desk.context.new_page()
    search.goto(desk.bases["hub"] + "/#hub/search?q=alquiler&order=recent")
    search.wait_for_function("window.hoardGestures?.openThing && document.querySelector('hoard-gestures')")
    search.evaluate(OPEN_ROW, 80)
    kafka = desk.settle()
    assert kafka.url.endswith("/#/documents/80")
    mark = "hoard-gestures .vuelta button >> nth=0"
    kafka.locator(mark, has_text="Volver a la búsqueda «alquiler»").wait_for()
    kafka.evaluate(OPEN_ROW, 100)
    links = desk.settle()
    links.locator(mark, has_text="Volver a «Ficha 80»").wait_for()
    assert "Kafka" in links.locator(mark).inner_text()
    count = len(hub.shown)
    links.keyboard.press("Alt+Shift+V")
    opened(hub, count)
    links.locator("hoard-gestures .vuelta").wait_for(state="detached")
    assert desk.settle() is kafka                                                     # the same window, never loaded again
    kafka.wait_for_function(SEEN, arg="hoard://links/link/100")
    kafka.locator(mark, has_text="Volver a la búsqueda «alquiler»").wait_for()        # and from here the search is still one step away
    search.close()                                                                    # its window was closed meanwhile
    count = len(hub.shown)
    kafka.keyboard.press("Control+k")
    kafka.locator("hoard-gestures [role=option]", has_text="Volver a la búsqueda").click()
    opened(hub, count)
    again = desk.settle()
    assert again.url.endswith("/#hub/search?q=alquiler&order=recent")
    again.wait_for_function(SEEN, arg="hoard://kafka/document/80")                    # the row, with the focus on it, in a page just loaded


def test_on_a_phone_the_same_tab_goes_and_comes_back(hub, desktop):
    desk = desktop(viewport={"width": 390, "height": 780}, is_mobile=True, has_touch=True)
    page = desk.context.new_page()
    page.goto(desk.bases["hub"] + "/#hub/search?q=alquiler")
    page.wait_for_function("window.hoardGestures?.openThing && document.querySelector('hoard-gestures')")
    page.evaluate(OPEN_ROW, 60)
    page.wait_for_url("**/#/documents/60")
    button = page.locator("hoard-gestures .vuelta button >> nth=0", has_text="Volver a la búsqueda")
    button.wait_for()
    box = button.bounding_box()
    assert box["height"] >= 36 and box["x"] + box["width"] < 390
    button.tap()
    page.wait_for_url("**/#hub/search?q=alquiler")
    page.wait_for_function(SEEN, arg="hoard://kafka/document/60")
    page.locator("hoard-gestures .vuelta").wait_for(state="detached")
    assert not hub.shown                                                              # and no window came up at home
