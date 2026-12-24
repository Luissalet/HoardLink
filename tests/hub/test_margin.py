"""The margin of a thing: the Hub says which parts have something about it, and the page of an app shows only those, in order."""

from __future__ import annotations

import os
import time
import urllib.error
import urllib.request

import pytest

from hoard_link import fam_gestures, fam_known, fam_proposals, fam_related
from hoard_link.hub import tools
from hoard_link.hub.margin import section
from hoard_link.known_element import KNOWN_JS
from hoard_link.related_element import RELATED_JS

from ._hub_fakes import http, serve, ui_headers
from .test_materials import READER, _slides, family  # noqa: F401 - the fixture
from .test_proposals import store

ARTICLE, DECK, DOC = "hoard://reader/article/1", "hoard://slides/deck/1", "hoard://slides/deck/9"


@pytest.fixture
def house(family):  # noqa: F811
    """An article with a presentation made from it, that then changed; it is embedded in another deck and has changes proposed."""
    add, new_hub = family
    reader, slides = add("reader", READER), _slides(add)
    reader.put("article", "1", "Café de altura", "# Café\n\nTexto", updated=_ago(5))
    slides.put("deck", "9", "Consejo de enero", "x", updated=_ago(5))
    hub = new_hub()
    materials = hub.facet("materials")
    materials.refresh_all()
    made = tools.call(hub, "hub_convert", {"uri": ARTICLE, "to": "deck"})
    assert made["result"]["uri"] != DOC
    docs = {"1": {"title": "Café de altura", "text": "Texto"}}
    kept = fam_proposals.Proposals(hub.get("reader").data_dir, app="reader", emit=lambda t, d: None)
    kept.kind("article", load=lambda _c, i: docs.get(i), apply=lambda _c, ref, v: docs[ref.id].update({ref.path: v}))
    hub.kept, hub.docs, hub.reader, hub.deck = kept, docs, reader, made["result"]["uri"]
    yield hub
    kept.close()


def _change(hub):
    hub.reader.put("article", "1", "Café de altura", "# Café\n\nOtro texto", updated=_ago(2))
    hub.facet("materials").refresh("reader")


def _ago(hours):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600 * hours))


def _full(hub):
    _change(hub)
    hub.facet("embeds").placed({"host": DOC, "title": "Consejo de enero", "items": [{"uri": ARTICLE, "title": "Café de altura"}]}, "slides")
    one = hub.kept.open(ARTICLE, "Que se entienda antes", agent="faustus", changes=[{"path": "title", "after": "Café de montaña"}, {"path": "text", "after": "Texto claro"}])["id"]
    hub.kept.ready(one, "Título y texto")


def test_the_hub_says_which_parts_there_are(house):
    hub, margin = house, house.facet("margin")
    hub.facet("coming_back").place = lambda uri: {"last": None, "days": 0, "left": []}       # nothing was left half way yet
    assert margin.of("hoard://reader/article/77")["sections"] == [] and margin.of("nada")["reason"] == "bad_uri"
    assert [(s["id"], s["uris"]) for s in margin.of(ARTICLE)["sections"]] == [("made", [hub.deck])]
    assert [(s["id"], s["uris"]) for s in margin.of(hub.deck)["sections"]] == [("from", [ARTICLE])]
    _full(hub)
    parts = margin.of(ARTICLE)["sections"]
    assert [(s["id"], s["tag"], s["script"], s["n"]) for s in parts] == [("proposals", "hoard-proposal", "proposals.js", 2), ("made", "hoard-made", "world.js", 1),
                                                                         ("embeds", "hoard-embedded", "embed.js", 1)]
    # a deck that only shows the article does not come from it
    assert [s["id"] for s in margin.of(DOC)["sections"]] == ["embeds"]
    # a facet of tomorrow adds its part, and one that fails leaves the others
    hub.facet("notify").margin = lambda uri: [section("trips", 45, "hoard-trip", "trips.js")]
    hub.facet("refs").margin = lambda uri: 1 / 0
    # where it was left is said only days later, and only with something to pick up
    was = {"last": {"at": 1.0, "text": {"es": "La cambiaste", "en": "You changed it"}}, "days": 1.0, "left": [{"text": {"es": "a", "en": "a"}}]}
    hub.facet("coming_back").place = lambda uri: was
    assert [s["id"] for s in margin.of(ARTICLE)["sections"]] == ["proposals", "made", "trips", "embeds"]
    was["days"] = 3.0
    assert [s["id"] for s in margin.of(ARTICLE)["sections"]] == ["place", "proposals", "made", "trips", "embeds"]
    server = serve(hub)
    try:
        path = hub.config.url + "/api/things/margin?uri=" + ARTICLE
        assert http(path)[0] == 401 and [s["id"] for s in http(path, headers=ui_headers(hub))[1]["sections"]][0] == "place"
        assert fam_gestures.GET_ALLOWED.fullmatch("/api/things/margin")             # the way the pages of the apps have
    finally:
        server.shutdown()


def test_where_any_thing_comes_from_and_what_came_out_of_it(house):
    hub, world = house, house.facet("world")
    assert world.from_made("hoard://reader/article/77") == {"ok": True, "from": None}
    found = world.from_made(hub.deck)
    assert found["plain"] is True and found["from"]["uri"] == ARTICLE and found["state"] == "ok" and found["from"]["app"] == "reader" and found["stages"] == []
    assert world.made_of(ARTICLE)["made"][0]["state"] == "ok"
    _change(hub)
    behind = world.made_of(ARTICLE)
    assert behind["behind"] == 1 and behind["made"][0]["why"][0]["text"]["es"] == "Ha cambiado desde entonces" and behind["made"][0]["can_redo"] is True
    # it is fine as it is: measured against what there is now
    assert world.accept({"uri": hub.deck})["ok"] is True and world.from_made(hub.deck)["state"] == "ok"
    hub.reader.put("article", "1", "Café de altura", "# Café\n\nY otro", updated=_ago(1))
    hub.facet("materials").refresh("reader")
    again = tools.call(hub, "hub_world_redo", {"uri": hub.deck})
    assert again["state"] == "done"
    rows = world.made_of(ARTICLE)
    assert rows["behind"] == 0 and len(rows["made"]) == 1 and rows["made"][0]["offer"]["result"]["uri"] == again["result"]["uri"]
    offer = world.from_made(hub.deck)["offer"]
    assert world.from_made(again["result"]["uri"])["is_offer"] is True
    assert world.decide({"id": offer["id"], "keep": True})["kept"] is True
    assert [r["result"]["uri"] for r in world.made_of(ARTICLE)["made"]] == [again["result"]["uri"]] and world.from_made(hub.deck)["state"] == "replaced"


# ---- in the page of an app ---------------------------------------------------------------------------------------------------------

PAGE = """<!doctype html><html lang="es" data-hoard-app="reader"><head><meta name="viewport" content="width=device-width"><link rel="stylesheet" href="/api/family/theme.css"></head>
<body class="h"><main style="display:grid;grid-template-columns:minmax(0,1fr) minmax(0,320px);gap:16px"><article id="text"><h1>Café de altura</h1><p>Texto</p>%s</article>
<aside class="h-inspector"><hoard-related id="r" uri="hoard://reader/article/1" item-title="Café de altura" text-from="#text"></hoard-related></aside></main>
<script type="module" src="/api/family/gestures.js"></script><script type="module" src="/api/family/related.js"></script></body></html>"""


@pytest.fixture
def page():
    pytest.importorskip("playwright")
    from playwright.sync_api import Error, sync_playwright
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Error as exc:
            pytest.skip(f"no browser: {str(exc)[:80]}")
        shown = browser.new_page(viewport={"width": 1100, "height": 860}, locale="es-ES")
        shown.problems, shown.asked = [], []
        shown.on("pageerror", lambda e: shown.problems.append(str(e)))
        yield shown
        browser.close()


def _app(page, hub, body=""):
    """The app: its page, the files of the family, its proposals and its way to the Hub. Its memory knows two things."""
    starlette = pytest.importorskip("starlette.applications")
    from starlette.testclient import TestClient
    app = starlette.Starlette()
    fam_proposals.install_fastapi(app, hub.kept)
    client, headers = TestClient(app), ui_headers(hub)

    def answer(route):
        request, path = route.request, route.request.url.split("demo.test", 1)[1]
        plain = path.split("?")[0]
        page.asked.append(plain)
        if path == "/":
            return route.fulfill(content_type="text/html; charset=utf-8", body=PAGE % body)
        if plain == fam_gestures.INFO_PATH:
            return route.fulfill(json=fam_gestures.describe({}, "reader", "Reader's Hoard"))
        if plain == "/api/family/related.js":
            return route.fulfill(content_type="application/javascript", body=RELATED_JS)
        if plain == fam_known.SCRIPT_PATH:
            return route.fulfill(content_type="application/javascript", body=KNOWN_JS)
        if plain == fam_known.PATH:
            return route.fulfill(json={"ok": True, "facts": [{"label": "tueste", "value": "medio"}], "names": [], "differs": [], "ahead": [], "mentions": [], "notes": [],
                                       "links": [{"uri": hub.deck, "title": "Café", "label": "Salió", "when": "2026-12-21"}, {"uri": "hoard://talos/meeting/4", "title": "Reunión", "label": "Sale en", "when": "2026-12-20"}]})
        if plain == fam_related.RELATED_PATH:
            return route.fulfill(json={"ok": True, "terms": [], "items": [{"uri": "hoard://links/link/7", "title": "Guía de cafés", "app": "links", "kind": "link", "snippet": "Altura", "when": None}],
                                       "apps": [{"app": "links", "name": "Links", "url": "", "count": 1}]})
        if packed := fam_gestures.serve_file(plain):
            return route.fulfill(content_type=packed[1], body=packed[0])
        if plain.startswith(fam_proposals.PATH) or plain == fam_proposals.SCRIPT_PATH:
            got = client.request(request.method, path, content=request.post_data_buffer, headers={"Content-Type": "application/json"})
            return route.fulfill(status=got.status_code, content_type=got.headers["content-type"], body=got.content)
        target = path.removeprefix(fam_gestures.HUB_PATH)
        allowed = fam_gestures.POST_ALLOWED if request.method == "POST" else fam_gestures.GET_ALLOWED
        if not plain.startswith(fam_gestures.HUB_PATH) or not allowed.fullmatch(target.split("?")[0]):
            return route.fulfill(status=404, json={"ok": False})
        try:
            with urllib.request.urlopen(urllib.request.Request(hub.config.url + target, data=request.post_data_buffer, method=request.method,
                                                               headers={**headers, "Content-Type": "application/json"}), timeout=8) as got:
                return route.fulfill(status=got.status, content_type=got.headers["Content-Type"], body=got.read())
        except urllib.error.HTTPError as exc:
            return route.fulfill(status=exc.code, content_type="application/json", body=exc.read())
        except OSError:                                                          # the Hub closed at the end of the test
            return route.abort()
    page.route("http://demo.test/**", answer)
    page.goto("http://demo.test/")


ORDER = """() => { const root = document.querySelector('#r').shadowRoot; const seen = [];
  for (const node of root.querySelectorAll('.above > *, .box, .below > *')) { const it = node.matches('.part') ? node.firstElementChild : node; if (node.getBoundingClientRect().height > 1) seen.push(it.localName === 'section' ? 'list' : it.localName); }
  return seen; }"""


def _shot(page, name):
    if os.environ.get("MARGIN_SHOTS"):
        page.screenshot(path=os.path.join(os.environ["MARGIN_SHOTS"], name + ".png"))


def test_one_line_in_the_app_brings_the_whole_margin_in_order(house, page):
    hub = house
    _full(hub)
    server = serve(hub)
    try:
        _app(page, hub)
        page.get_by_text("Guía de cafés").wait_for()
        page.get_by_text("De aquí salió").wait_for()
        page.get_by_text("Incrustado en").wait_for()
        page.get_by_role("button", name="Conservar todo").wait_for()
        page.get_by_text("Reunión").wait_for()
        assert page.evaluate(ORDER) == ["hoard-proposal", "hoard-made", "hoard-known", "list", "hoard-embedded"]
        known = page.locator("hoard-known")
        assert known.get_by_text("Reunión").count() == 1 and known.get_by_text("Café", exact=True).count() == 0      # already said above
        _shot(page, "margen")
        # what was left behind is made again from here, and the person keeps one
        made = page.locator("hoard-made")
        made.get_by_role("button", name="Rehacer").click()
        made.get_by_role("button", name="Conservar la nueva").click()
        made.get_by_role("button", name="Conservar la nueva").wait_for(state="detached")
        assert len(hub.facet("world").made_of(ARTICLE)["made"]) == 1 and hub.facet("world").made_of(ARTICLE)["behind"] == 0
        # a decision in the margin reaches the app
        page.get_by_role("button", name="Conservar todo").click()
        page.wait_for_function("() => !document.querySelector('#r').shadowRoot.querySelector('hoard-proposal') || document.querySelector('#r').shadowRoot.querySelector('hoard-proposal').shadowRoot.textContent.includes('decididos')")
        assert hub.docs["1"]["title"] == "Café de montaña"
        page.set_viewport_size({"width": 390, "height": 844})
        page.evaluate("() => { document.querySelector('main').style.gridTemplateColumns = 'minmax(0,1fr)'; }")
        assert page.evaluate("document.documentElement.scrollWidth") <= 390
        _shot(page, "margen-movil")
        assert page.problems == []
    finally:
        server.shutdown()


def test_what_the_page_already_shows_or_does_not_want_is_left_out_and_nothing_is_brought_for_nothing(house, page):
    hub = house
    server = serve(hub)
    try:
        _app(page, hub, '<script type="module" src="/api/family/proposals.js"></script><hoard-proposal uri="hoard://reader/article/1"></hoard-proposal>')
        page.get_by_text("Guía de cafés").wait_for()
        page.get_by_text("De aquí salió").wait_for()
        assert "/api/family/embed.js" not in page.asked and page.evaluate(ORDER) == ["hoard-made", "hoard-known", "list"]
        _full(hub)
        page.evaluate("() => { const r = document.querySelector('#r'); r.setAttribute('without', 'embeds'); r.refresh(); }")
        page.wait_for_function("() => document.querySelector('hoard-proposal').shadowRoot.textContent.includes('montaña')", timeout=25000)
        assert "hoard-proposal" not in page.evaluate(ORDER) and "hoard-embedded" not in page.evaluate(ORDER)
        # another thing: the parts of the one before go at once; a private page asks nothing
        page.evaluate("uri => document.querySelector('#r').setAttribute('uri', uri)", hub.deck)
        page.get_by_text("Viene de").wait_for()
        assert page.locator("hoard-made").count() == 0
        page.evaluate("() => document.body.setAttribute('data-private', '')")
        page.get_by_text("Viene de").wait_for(state="detached")
        before = page.asked.count("/api/family/hub/api/things/margin")
        page.evaluate("() => document.querySelector('#r').refresh()")
        page.wait_for_timeout(300)
        assert page.asked.count("/api/family/hub/api/things/margin") == before and page.problems == []
    finally:
        server.shutdown()
