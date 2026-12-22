"""Open by URI: the x-family.open contract (patterns, escapes, hosted apps, states), its routes and tools, the central
memory's page as the fallback destination, what a URI names (describe) and the «family links» script on the Hub."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from hoard_link.hub import core, open_uri, tools
from hoard_link.hub.open_uri import (ITEM_PAGE_PATH, OpenUriFacet, Pattern, declared_patterns, item_page_path, join,
                                     memory_page, parse_uri, resolve)
from hoard_link.uri_links_element import URI_LINKS_JS

from ._hub_fakes import FakeApp, http, make_hub, serve, ui_headers


def app(app_id, *, state="running", url=None, launchable=True, open_=None, **family):
    fam = dict(family)
    if open_ is not None:
        fam["open"] = open_
    return {"id": app_id, "name": f"{app_id.title()}'s Hoard", "url": url or f"http://127.0.0.1:5{len(app_id)}00",
            "state": state, "launchable": launchable, "family": fam}


KAFKA = app("kafka", url="http://127.0.0.1:5200", open_=[
    {"uri": "hoard://kafka/document/{id}", "path": "/documents/{id}?page={locator}"},
    {"uri": "hoard://kafka/document/{id}", "path": "/documents/{id}"},
    {"uri": "hoard://kafka/series/{id}", "path": "/#/series/{id}"},
])


# ---- patterns ----------------------------------------------------------------------------------------------------------

def test_exact_match_and_locator_choice():
    res = resolve("hoard://kafka/document/abc", None, [KAFKA])
    assert res["ok"] and res["exact"] and res["url"] == "http://127.0.0.1:5200/documents/abc"
    assert res["action"] == "open" and res["reason"] == "pattern" and not res["locator_used"]
    with_locator = resolve("hoard://kafka/document/abc", "p. 4", [KAFKA])
    assert with_locator["url"] == "http://127.0.0.1:5200/documents/abc?page=p.%204" and with_locator["locator_used"]
    # a fragment in the URI is the locator when none is given
    assert resolve("hoard://kafka/document/abc#p3", None, [KAFKA])["url"].endswith("?page=p3")
    # hash routes sit after the app's root
    assert resolve("hoard://kafka/series/2024", None, [KAFKA])["url"] == "http://127.0.0.1:5200/#/series/2024"


def test_escapes_decode_once_and_encode_again():
    res = resolve("hoard://kafka/document/a%20b%2Fc", None, [KAFKA])
    # %2F decodes to "/" inside one segment: refused for a one-segment placeholder, so the app's home opens
    assert res["ok"] and not res["exact"] and res["reason"] == "no_match"
    res = resolve("hoard://kafka/document/caf%C3%A9%20%26%3F", None, [KAFKA])
    assert res["url"] == "http://127.0.0.1:5200/documents/caf%C3%A9%20%26%3F"
    rest = app("talos", open_=[{"uri": "hoard://talos/{kind}/{rest*}", "path": "/memory/{kind}/{rest}?u={uri}"}])
    res = resolve("hoard://talos/digest/meeting-1/part%202", None, [rest])
    assert res["url"].endswith("/memory/digest/meeting-1/part%202?u=hoard%3A%2F%2Ftalos%2Fdigest%2Fmeeting-1%2Fpart%25202")
    assert resolve("hoard://talos/digest/with space", None, [rest])["code"] == "bad_uri"
    assert not resolve("hoard://talos/digest/a/../b", None, [rest])["exact"]          # no climbing out


@pytest.mark.parametrize("item_id", ["..", "%2e%2e", ".%2E"])
def test_parent_id_stays_at_the_app_mount(item_id):
    owner = app("sample", url="https://sample.invalid/module", open_=[
        {"uri": "hoard://sample/doc/{id}", "path": "/{id}/view"}])
    where = resolve(f"hoard://sample/doc/{item_id}", apps=[owner])
    assert not where["exact"] and where["url"] == owner["url"] + "/"


@pytest.mark.parametrize("path", [r"/view\outside/{id}", "/with space/{id}", "/%2e%2e/{id}"])
def test_invalid_path_stays_at_the_app_mount(path):
    owner = app("sample", url="https://sample.invalid/module", open_=[
        {"uri": "hoard://sample/doc/{id}", "path": path}])
    where = resolve("hoard://sample/doc/4", apps=[owner])
    assert not where["exact"] and where["url"] == owner["url"] + "/"


def test_locator_pattern_picks_its_parts():
    kafka = app("kafka", url="http://k", open_=[
        {"uri": "hoard://kafka/document/{id}", "locator": "page:{page}", "path": "/#/documentos/{id}?p={page}"},
        {"uri": "hoard://kafka/document/{id}", "path": "/#/documentos/{id}"}])
    res = resolve("hoard://kafka/document/7", "page:3", [kafka])
    assert res["url"] == "http://k/#/documentos/7?p=3" and res["locator_used"]
    assert res["pattern"] == {"uri": "hoard://kafka/document/{id}", "locator": "page:{page}", "path": "/#/documentos/{id}?p={page}"}
    other = resolve("hoard://kafka/document/7", "chars:0-200", [kafka])
    assert other["url"] == "http://k/#/documentos/7" and not other["locator_used"] and "pasaje" in other["note"]["es"]
    assert resolve("hoard://kafka/document/7", None, [kafka])["url"] == "http://k/#/documentos/7"
    assert "must be new" in declared_patterns({"open": [{"uri": "hoard://x/a/{id}", "locator": "p:{id}", "path": "/"}]})[1][0]


def test_literal_prefix_inside_a_segment():
    links = app("links", open_=[{"uri": "hoard://links/document/article-{id}", "path": "/read/{id}"}])
    assert resolve("hoard://links/document/article-42", None, [links])["url"].endswith("/read/42")
    other = resolve("hoard://links/document/digest-42", None, [links])
    assert not other["exact"] and other["reason"] == "no_match" and other["url"] == links["url"] + "/"


@pytest.mark.parametrize("entry, message", [
    ({"uri": "hoard://x/a/{id}", "path": "documents/{id}"}, "path must start"),
    ({"uri": "hoard://x/a/{id}", "path": "//evil.example/{id}"}, "inside the app"),
    ({"uri": "hoard://x/a/{id}", "path": "/a?next=https://evil.example"}, "inside the app"),
    ({"uri": "hoard://x/a/{id}", "path": "/a/{other}"}, "does not define"),
    ({"uri": "hoard://x/a/{uri}", "path": "/a"}, "reserved"),
    ({"uri": "hoard://x/{rest*}/a", "path": "/a"}, "must end"),
    ({"uri": "hoard://x/a/{id}/{id}", "path": "/a"}, "twice"),
    ({"uri": "hoard://x/a/{id", "path": "/a"}, "braces"),
    ({"uri": "https://x/a/{id}", "path": "/a"}, "hoard://"),
    ({"uri": "hoard://x/a/{id}", "path": "/a/{id*}"}, "without *"),
])
def test_invalid_patterns_are_reported_and_skipped(entry, message):
    patterns, errors = declared_patterns({"open": [entry, {"uri": "hoard://x/b/{id}", "path": "/b/{id}"}]})
    assert [p.path for p in patterns] == ["/b/{id}"]
    assert len(errors) == 1 and message in errors[0]


def test_declared_patterns_shapes():
    assert declared_patterns({}) == ([], [])
    assert declared_patterns({"open": "nope"}) == ([], ["x-family.open must be a list of {uri, path}"])
    assert declared_patterns({"open": [{"uri": 1}]})[1] == ["open[0]: needs uri and path strings"]
    assert isinstance(Pattern("hoard://x/a/{id}", "/a/{id}"), Pattern)
    assert parse_uri("hoard://x/a/b#c%20d") == ("x", "x/a/b", "c d")
    with pytest.raises(ValueError):
        parse_uri("hoard://X/a")
    assert join("http://h:1/screen/", "#/x") == "http://h:1/screen/#/x" and join("http://h:1", "?a=1") == "http://h:1/?a=1"


# ---- apps and their states --------------------------------------------------------------------------------------------

def test_app_without_patterns_opens_its_home_and_says_so():
    people = app("people", url="http://127.0.0.1:5185")
    res = resolve("hoard://people/person/7", None, [people])
    assert res["ok"] and not res["exact"] and res["reason"] == "no_pattern"
    assert res["url"] == "http://127.0.0.1:5185/" and "portada" in res["note"]["es"] and "home" in res["note"]["en"]


def test_stopped_app_is_offered_a_start_and_unknown_app_is_an_error():
    stopped = {**KAFKA, "state": "down"}
    res = resolve("hoard://kafka/document/abc", None, [stopped])
    assert res["action"] == "start" and res["exact"] and res["state"] == "down"
    cannot = resolve("hoard://kafka/document/abc", None, [{**stopped, "launchable": False}])
    assert cannot["action"] == "unavailable" and "no puede arrancarla" in cannot["note"]["es"]
    assert resolve("hoard://kafka/document/abc", None, [{**KAFKA, "state": "starting"}])["action"] == "open"
    unknown = resolve("hoard://nobody/doc/1", None, [KAFKA])
    assert unknown == {**unknown, "ok": False, "status": 404, "code": "unknown_app", "uri_app": "nobody"}
    assert resolve("not a uri", None, [KAFKA])["code"] == "bad_uri"
    assert resolve("hoard://kafka/document/abc", "x" * 600, [KAFKA])["code"] == "bad_uri"


def test_hosted_app_resolves_under_its_host_module():
    host = app("talos", url="http://127.0.0.1:5220", state="down", open_=[
        {"uri": "hoard://funes/entry/{id}", "path": "/notes/#/entry/{id}"}])
    guest = app("argus", url="http://127.0.0.1:5220/screen", state="down", launchable=False,
                absorbed_by={"id": "talos", "module": "screen", "standalone": False}, standalone=False,
                open_=[{"uri": "hoard://argus/frame/{id}", "path": "/#/frame/{id}"}])
    bare = app("funes", url="http://127.0.0.1:5220/notes", absorbed_by={"id": "talos", "module": "notes"}, standalone=False)
    res = resolve("hoard://argus/frame/9", None, [host, guest, bare])
    assert res["exact"] and res["url"] == "http://127.0.0.1:5220/screen/#/frame/9"
    assert res["app"] == "talos" and res["hosted_in"] == "talos" and res["module"] == "screen" and res["uri_app"] == "argus"
    assert res["action"] == "start"                       # the host's state and launchability count, not the guest's
    home = resolve("hoard://argus/other/9", None, [host, guest, bare])
    assert not home["exact"] and home["url"] == "http://127.0.0.1:5220/screen/"
    # the host may declare patterns for a guest's URIs, relative to its own root
    by_host = resolve("hoard://funes/entry/3", None, [host, guest, bare])
    assert by_host["exact"] and by_host["url"] == "http://127.0.0.1:5220/notes/#/entry/3"
    # a module may be a nested path; anything else falls back to the host's root
    nested = app("funes", url="http://x", absorbed_by={"id": "talos", "module": "legacy/funes"}, standalone=False)
    assert resolve("hoard://funes/x/1", None, [host, nested])["url"] == "http://127.0.0.1:5220/legacy/funes/"
    odd = app("funes", url="http://x", absorbed_by={"id": "talos", "module": "../up"}, standalone=False)
    assert resolve("hoard://funes/x/1", None, [host, odd])["url"] == "http://127.0.0.1:5220/"
    # a standalone guest is its own app
    alone = app("argus", url="http://127.0.0.1:5300", absorbed_by={"id": "talos", "standalone": True})
    assert resolve("hoard://argus/frame/9", None, [host, alone])["app"] == "argus"


def test_patterns_of_another_app_are_ignored():
    sneaky = app("kafka", open_=[{"uri": "hoard://links/document/{id}", "path": "/x/{id}"}])
    links = app("links")
    res = resolve("hoard://links/document/1", None, [sneaky, links])
    assert not res["exact"] and res["app"] == "links"


def test_aliases_follow_hosted_modules_and_preserve_the_original_uri():
    host = app("host", absorbs=["first_hoard", "second_hoard"], open_=[
        {"uri": "hoard://host/trip/{id}", "path": "/trips/#/trip/{id}"},
        {"uri": "hoard://host/watch/{id}", "path": "/products/#/watch/{id}"},
        {"uri": "hoard://shelves/doc/{id}", "path": "/shelf/?doc={id}"}])
    guest = app("first", absorbed_by={"id": "host", "module": "trips"})
    shelves = app("shelves", aliases=["stack"], absorbed_by={"id": "host", "module": "shelf"})
    apps = [host, guest, shelves]
    for uri, path in [("first/trip/1", "/trips/#/trip/1"), ("second/watch/2", "/products/#/watch/2"),
                      ("shelf/doc/3", "/shelf/?doc=3"), ("stack/doc/4", "/shelf/?doc=4")]:
        target = resolve("hoard://" + uri, apps=apps)
        assert target["exact"] and target["app"] == "host" and target["url"] == host["url"] + path
        assert target["uri"] == "hoard://" + uri
    assert not resolve("hoard://first/watch/2", apps=apps)["exact"]
    assert resolve("hoard://shelf/doc/3", apps=[*apps, app("shelf")])["app"] == "shelf"
    assert resolve("hoard://stack/doc/3", apps=[*apps, app("rival", aliases=["stack"])])["code"] == "unknown_app"


# ---- the facet: route, tool, opening and the memory ---------------------------------------------------------------

def _recall(hits):
    def schema(**props):
        return {"type": "object", "properties": {k: {"type": v} for k, v in props.items()}}
    return FakeApp("mopple", [{"name": "mopple_recall", "inputSchema": schema(query="string", limit="integer", granularity="string"),
                               "annotations": {"readOnlyHint": True}}],
                   {"mopple_recall": lambda a: {"ok": True, "hits": hits[: a.get("limit", 10)]}})


def test_routes_tool_and_recall(tmp_path, monkeypatch):
    mopple = _recall([
        {"uri": "hoard://kafka/document/abc", "kind": "document", "title": "Tax letter", "snippet": "the letter",
         "by_app": "kafka", "locator": "p. 2", "chunk_uri": "hoard://mopple/chunk/1", "also_in": [],
         "source": {"added_at": "2026-11-02T10:00:00+00:00"}},
        {"uri": "hoard://ghost/thing/1", "kind": "thing", "title": "Orphan", "snippet": "", "by_app": "ghost"},
    ])
    kafka = FakeApp("kafka")
    hub = make_hub(tmp_path, [mopple, kafka])
    kafka_app = hub.get("kafka")
    kafka_app.family["open"] = KAFKA["family"]["open"]
    monkeypatch.setattr(hub, "snapshot", lambda: {"apps": [{**a.to_dict(check_icon=False), "state": "running"} for a in hub.apps]})
    server = serve(hub)
    base = hub.config.url
    auth = {"Authorization": "Bearer " + hub.token}
    try:
        for route in ("/api/open", "/api/family/open"):
            status, worker = http(base + route + "?uri=hoard%3A%2F%2Fkafka%2Fdocument%2Fabc&locator=p.%202")
            assert status == 200 and worker["exact"] and worker["url"].endswith("/documents/abc?page=p.%202")
            status, unknown = http(base + route + "?uri=hoard%3A%2F%2Fghost%2Fthing%2F1")
            assert status == 404 and unknown["code"] == "unknown_app"
        assert not mopple.calls
        assert http(base + "/api/open/recall?q=letter")[0] == 401
        status, res = http(base + "/api/open?uri=hoard%3A%2F%2Fkafka%2Fdocument%2Fabc&locator=p.%202", headers=auth)
        assert status == 200 and res["exact"] and res["url"] == kafka_app.url.rstrip("/") + "/documents/abc?page=p.%202"
        assert http(base + "/api/open?uri=hoard%3A%2F%2Fnobody%2Fx%2F1", headers=auth)[0] == 404
        assert http(base + "/api/open?uri=nope", headers=auth)[0] == 400
        tool = next(t for t in OpenUriFacet.tools() if t["name"] == "hub_open_uri")
        assert tool["annotations"]["readOnlyHint"] is True and tool["inputSchema"]["required"] == ["uri"]
        assert tools.call(hub, "hub_open_uri", {"uri": "hoard://kafka/document/abc"})["exact"] is True

        status, found = http(base + "/api/open/recall?q=letter", headers=ui_headers(hub))      # the hub's page
        assert status == 200 and found["memory"] == "up" and found["passages"] is True
        assert mopple.calls[-1]["arguments"] == {"query": "letter", "limit": 8, "granularity": "passage", "dates": True,
                                                 "matched_terms": True, "facets": ["origin_app"]}
        first, orphan = found["hits"]
        assert first["app"] == "kafka" and first["locator"] == "p. 2" and first["date"] == "2026-11-02T10:00:00+00:00"
        assert first["open"]["exact"] and first["open"]["url"].endswith("/documents/abc?page=p.%202")
        assert orphan["open"]["reason"] == "memory_page" and orphan["open"]["url"] == orphan["open"]["memory_page"]["url"]
        assert http(base + "/api/open/recall?q=", headers=auth)[0] == 400

        # opening: never a real window here
        shown = []
        monkeypatch.setattr(open_uri, "open_window", lambda url, app_id, *a, **k: shown.append((url, app_id)) or {"ok": True, "mode": "window"})
        assert http(base + "/api/open", {"uri": "hoard://kafka/document/abc"})[0] == 401          # not the hub's page
        status, opened = http(base + "/api/open", {"uri": "hoard://kafka/document/abc"}, ui_headers(hub))
        assert status == 200 and opened["opened"] and shown == [(opened["url"], "kafka")]
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        mopple.stop()
        kafka.stop()


# ---- the fallback destination: the central memory's page of the item ----------------------------------------------

MOPPLE = app("mopple", url="http://127.0.0.1:5300", item_page={"path": "/item?uri={uri}&locator={locator}"})
PEOPLE = app("people", url="http://127.0.0.1:5400")                     # declares no pattern


def test_no_exact_place_offers_the_memorys_page_next_to_the_apps_home():
    res = resolve("hoard://people/person/7", None, [PEOPLE, KAFKA, MOPPLE])
    assert res["exact"] is False and res["reason"] == "no_pattern" and res["url"] == "http://127.0.0.1:5400/"   # the app, as before
    assert res["memory_page"] == {"url": "http://127.0.0.1:5300/item?uri=hoard%3A%2F%2Fpeople%2Fperson%2F7",
                                  "app": "mopple", "app_name": "Mopple's Hoard", "state": "running"}
    # a passage: the locator travels; a URI fragment is the locator, and is not part of the uri parameter
    for uri, locator in (("hoard://people/person/7", "p. 2"), ("hoard://people/person/7#p.%202", None)):
        page = resolve(uri, locator, [PEOPLE, MOPPLE])["memory_page"]["url"]
        assert page == "http://127.0.0.1:5300/item?uri=hoard%3A%2F%2Fpeople%2Fperson%2F7&locator=p.%202"
    # none of the app's patterns fits (no_match): offered too; an exact place: nothing else is offered
    assert "memory_page" in resolve("hoard://kafka/note/1", None, [KAFKA, MOPPLE])
    assert "memory_page" not in resolve("hoard://kafka/document/abc", None, [KAFKA, MOPPLE])
    # the owning app stopped (or not startable): the memory's page is still there
    stopped = resolve("hoard://people/person/7", None, [app("people", state="down", launchable=False), MOPPLE])
    assert stopped["action"] == "unavailable" and stopped["memory_page"]["url"].startswith("http://127.0.0.1:5300/item?")
    # only while the memory runs, and never for the memory's own items (its patterns already open them)
    assert "memory_page" not in resolve("hoard://people/person/7", None, [PEOPLE])
    assert "memory_page" not in resolve("hoard://people/person/7", None, [PEOPLE, app("mopple", state="down")])
    assert "memory_page" not in resolve("hoard://mopple/skill/x", None, [app("mopple", url="http://127.0.0.1:5300")])
    # a module switched off in its host: the host opens, and the memory can still show the item
    host = app("host", url="http://127.0.0.1:5500")
    guest = {**app("guest", absorbed_by={"id": "host", "module": "guest"}), "hosted_off": True}
    off = resolve("hoard://guest/note/n1", None, [host, guest, MOPPLE])
    assert off["reason"] == "module_off" and off["memory_page"]["url"].endswith("uri=hoard%3A%2F%2Fguest%2Fnote%2Fn1")


@pytest.mark.parametrize("declared, expected", [
    (None, ITEM_PAGE_PATH),
    ({"path": "/see?u={uri}"}, "/see?u={uri}"),
    ({"path": "/see?l={locator}&u={uri}"}, "/see?l={locator}&u={uri}"),
    ({"path": "//evil.example/{uri}"}, ITEM_PAGE_PATH), ({"path": "https://evil.example/{uri}"}, ITEM_PAGE_PATH),
    ({"path": "/item/{id}?u={uri}"}, ITEM_PAGE_PATH), ({"path": "/item"}, ITEM_PAGE_PATH),
    ({"path": "item?uri={uri}"}, ITEM_PAGE_PATH), ({"path": "/a b?u={uri}"}, ITEM_PAGE_PATH), ("x", ITEM_PAGE_PATH),
])
def test_the_memorys_item_page_path_is_its_manifests_when_usable(declared, expected):
    assert item_page_path({"item_page": declared} if declared is not None else {}) == expected


def test_a_parameter_that_only_carries_the_locator_is_dropped_without_one():
    apps = {"mopple": app("mopple", url="http://127.0.0.1:5300", item_page={"path": "/see?l={locator}&u={uri}"})}
    assert memory_page("hoard://a/b/1", "", apps)["url"] == "http://127.0.0.1:5300/see?u=hoard%3A%2F%2Fa%2Fb%2F1"
    assert memory_page("hoard://a/b/1", "p:3", apps)["url"] == "http://127.0.0.1:5300/see?l=p%3A3&u=hoard%3A%2F%2Fa%2Fb%2F1"


def test_locator_in_a_path_stays_under_the_mount():
    memory = app("mopple", url="https://memory.invalid/module", item_page={"path": "/{locator}/?uri={uri}"})
    page = memory_page("hoard://sample/doc/4", "..", {"mopple": memory})
    assert page["url"] == memory["url"] + "/item?uri=hoard%3A%2F%2Fsample%2Fdoc%2F4&locator=.."
    owner = app("sample", url="https://sample.invalid/module", open_=[
        {"uri": "hoard://sample/doc/{id}", "locator": "part/{index}", "path": "/{index}/{id}"}])
    where = resolve("hoard://sample/doc/4", "part/..", [owner])
    assert not where["exact"] and where["url"] == owner["url"] + "/"


def _card_memory(calls, cards):
    def get(a):
        calls.append(dict(a))
        found = [cards[u] for u in a["uris"] if u in cards]
        return {"ok": True, "items": found, "missing": [u for u in a["uris"] if u not in cards]}
    tool = lambda name: {"name": name, "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}}  # noqa: E731
    return FakeApp("mopple", [tool("mopple_recall"), tool("mopple_get")],
                   {"mopple_get": get, "mopple_recall": lambda a: {"ok": True, "hits": []}})


def test_only_known_items_without_a_manifest_open_in_memory(tmp_path, monkeypatch):
    uris = [f"hoard://{origin}/item/example" for origin in ("faustus", "agora", "agents")]
    calls = []
    memory = _card_memory(calls, {uri: {"uri": uri} for uri in uris})
    hub = make_hub(tmp_path, [memory])
    monkeypatch.setattr(hub, "snapshot", lambda: {"apps": [app("mopple")]})
    facet = hub.facet("open_uri")
    shown = []

    def show(url, app_id, name, mode):
        shown.append((app_id, url))
        return {"ok": True, "mode": mode}

    monkeypatch.setattr(facet, "_show", show)
    try:
        for uri in uris:
            res = facet.open(uri + "#part/2")
            assert res["ok"] and res["reason"] == "memory_page" and res["uri_app"] == uri.split("/")[2]
            assert res["app"] == res["opened_app"] == "mopple" and shown[-1] == ("mopple", res["url"])
            assert res["url"] == res["opened_url"] == res["memory_page"]["url"]
            assert res["url"].endswith("&locator=part%2F2") and "%23" not in res["url"]
        # Each is asked for once, in every scope: Faustus (absent here) because only the memory knows it, and the
        # Hub's own spaces (Ágora, the agents' knowledge) because an address nobody has must say so.
        assert calls == [{"uris": [uri], "scope_mode": "all"} for uri in uris]
        assert facet.resolve("hoard://missing/item/example")["code"] == "unknown_app"
    finally:
        hub.close()
        memory.stop()


@pytest.mark.parametrize("route", ["open", "//other/open", "/a//b", "/a b", r"/a\b", "/a?b", "/a#b",
                                   "/../x", "/%2e%2e/x", "/end\n", "/" + "a" * 200, [], None])
def test_open_route_only_accepts_a_plain_app_path(route):
    assert open_uri.open_route_of({"open_route": route}) is None
    assert open_uri.open_route_of({"open_route": "/api/family/open"}) == "/api/family/open"


def test_native_open_uses_the_hosts_bridge_over_http(tmp_path, monkeypatch):
    bridge = FakeApp("studio")
    hub = make_hub(tmp_path, [bridge], extra_apps=["shelves"])
    owner = hub.get("studio")
    owner.kind = "window-app"
    owner.launchable = True
    owner.family.update(open_route="/api/family/open", open=[
        {"uri": "hoard://shelves/doc/{id}", "path": "/view/{id}?at={locator}"},
        {"uri": "hoard://shelves/doc/{id}", "path": "/view/{id}"}])
    hub.get("shelves").family["absorbed_by"] = {"id": "studio", "module": "shelf"}
    state = "running"
    monkeypatch.setattr(hub, "snapshot", lambda: {"apps": [{**a.to_dict(check_icon=False), "state": state} for a in hub.apps]})
    seen = []
    reply = (200, {"ok": True, "opened": True, "exact": True})

    def receive(handler):
        body = json.loads(handler.rfile.read(int(handler.headers["Content-Length"])))
        seen.append((handler.path, handler.headers.get("Authorization"), body))
        handler._json(reply[1], reply[0])

    monkeypatch.setattr(bridge.server.RequestHandlerClass, "do_POST", receive)
    for module in (open_uri, open_uri.desktop):
        for name in ("open_window", "open_in_browser"):
            monkeypatch.setattr(module, name, lambda *a, **k: pytest.fail("unexpected desktop action"))
    server = serve(hub)
    uri = "hoard://shelves/doc/41"
    try:
        headers = ui_headers(hub)
        url = hub.config.url + "/api/open"
        result = tools.call(hub, "hub_open_uri", {"uri": uri})
        assert result["exact"] and result["app"] == "studio" and not seen
        status, opened = http(url, {"uri": uri + "#section%202", "mode": "browser"}, headers)
        assert status == 200 and opened["opened"] and opened["mode"] == "app" and opened["exact"]
        assert seen == [("/api/family/open", "Bearer " + bridge.token, {"uri": uri, "locator": "section 2"})]
        reply = (200, {"ok": True, "opened": True, "exact": False})
        assert http(url, {"uri": uri}, headers)[1]["exact"] is False
        assert seen[-1][2] == {"uri": uri, "locator": None}
        assert hub.open("studio", mode="browser")["ok"] and seen[-1][2] == {}
        state = "down"
        started = []
        monkeypatch.setattr(hub, "start", lambda app_id, wait: started.append((app_id, wait)) or {"ok": True})
        assert http(url, {"uri": uri}, headers)[0] == 409 and not started
        assert http(url, {"uri": uri, "start": True}, headers)[1]["opened"]
        assert started == [("studio", True)] and seen[-1][2] == {"uri": uri, "locator": None}
        state = "running"
        for reply in [(400, {"code": "bad_uri"}), (401, {}), (503, {"code": "no-window"}),
                      (200, {"ok": True, "opened": False}), (200, {}), (200, None)]:
            status, failed = http(url, {"uri": uri}, headers)
            assert status == 502 and failed["code"] == "open_failed" and not failed["opened"]
        sent = len(seen)
        state = "foreign"
        assert http(url, {"uri": uri}, headers)[0] == 502 and len(seen) == sent
        state = "running"
        owner.family.pop("open_route")
        assert not hub.open("studio")["ok"]
        owner.family["open_route"] = "/api/family/open"
        monkeypatch.setattr(hub.config, "isolated", True)
        headless = hub.facet("open_uri").open(uri)
        assert headless["mode"] == "headless" and not headless["opened"] and len(seen) == sent
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        bridge.stop()


def test_the_memory_page_opens_in_the_memorys_window_and_describe_names_a_uri(tmp_path, monkeypatch):
    calls = []
    mopple = _card_memory(calls, {"hoard://people/person/7": {"uri": "hoard://people/person/7", "title": "Marta,  the adjuster",
                                                              "kind": "person", "app": "people"}})
    people = FakeApp("people")
    hub = make_hub(tmp_path, [mopple, people], extra_apps=["kafka"])
    monkeypatch.setattr(hub, "snapshot", lambda: {"apps": [{**a.to_dict(check_icon=False), "state": "running"} for a in hub.apps]})
    shown, started = [], []
    monkeypatch.setattr(open_uri, "open_window", lambda url, app_id, *a, **k: shown.append((app_id, url)) or {"ok": True, "mode": "window"})
    monkeypatch.setattr(hub, "start", lambda app_id, wait=True, **k: started.append(app_id) or {"ok": True})
    server = serve(hub)
    base, auth = hub.config.url, {"Authorization": "Bearer " + hub.token}
    try:
        # POST {target: "memory"}: the memory's page in the memory's own window; the owning app is not touched
        status, res = http(base + "/api/open", {"uri": "hoard://people/person/7", "target": "memory", "title": "Marta"}, ui_headers(hub))
        page = hub.get("mopple").url.rstrip("/") + "/item?uri=hoard%3A%2F%2Fpeople%2Fperson%2F7"
        assert status == 200 and res["ok"] and res["opened"] and res["target"] == "memory" and res["opened_url"] == page
        assert shown == [("mopple", page)] and res["opened_app_name"] == "Mopple's Hoard" and not started
        assert res["app"] == "people" and res["url"].endswith("/")                    # the resolution itself is unchanged
        assert hub.facet("today_home")._store["opened"][0]["uri"] == "hoard://people/person/7"   # «seguir donde lo dejaste»
        # without the target nothing changes: the app's own window
        status, res = http(base + "/api/open", {"uri": "hoard://people/person/7"}, ui_headers(hub))
        assert status == 200 and shown[-1][0] == "people" and "target" not in res
        # an exact place has no memory page to open
        hub.get("kafka").family["open"] = KAFKA["family"]["open"]
        status, res = http(base + "/api/open", {"uri": "hoard://kafka/document/abc", "target": "memory"}, ui_headers(hub))
        assert status == 409 and res["code"] == "no_memory_page" and len(shown) == 2

        # describe: the title from the memory's card, the app's name from the Hub; kept per URI
        assert http(base + "/api/open/describe?uri=hoard%3A%2F%2Fpeople%2Fperson%2F7")[0] == 401
        status, d = http(base + "/api/open/describe?uri=hoard%3A%2F%2Fpeople%2Fperson%2F7%23p.2", headers=auth)
        assert status == 200 and d == {"ok": True, "uri": "hoard://people/person/7", "app": "people", "kind": "person", "id": "7",
                                       "locator": "p.2", "title": "Marta, the adjuster", "app_name": "People's Hoard",
                                       "known": True, "reason": None, "item_kind": "person"}
        assert calls == [{"uris": ["hoard://people/person/7"], "scope_mode": "all"}]
        again = http(base + "/api/open/describe?uri=hoard%3A%2F%2Fpeople%2Fperson%2F7", headers=ui_headers(hub))[1]
        assert again["cached"] is True and again["title"] == "Marta, the adjuster" and again["locator"] is None and len(calls) == 1
        # the memory does not hold it: the app and the type are still named
        status, d = http(base + "/api/open/describe?uri=hoard%3A%2F%2Fkafka%2Fdocument%2Fzzz", headers=auth)
        assert status == 200 and d["known"] is False and d["reason"] == "not_found" and d["title"] is None and d["app_name"] == "Kafka's Hoard"
        status, d = http(base + "/api/open/describe?uri=nope", headers=auth)
        assert status == 400 and d["reason"] == "bad_uri"
        # the same routes under the names every app serves them, and the script (no data: public)
        status, worker = http(base + "/api/family/open?uri=hoard%3A%2F%2Fpeople%2Fperson%2F7")
        assert status == 200 and worker["exact"] is False and "memory_page" not in worker
        status, res = http(base + "/api/family/open?uri=hoard%3A%2F%2Fpeople%2Fperson%2F7", headers=auth)
        assert status == 200 and res["exact"] is False and res["memory_page"]["url"] == page
        assert http(base + "/api/family/open/describe?uri=hoard%3A%2F%2Fpeople%2Fperson%2F7", headers=auth)[1]["title"] == "Marta, the adjuster"
        status, res = http(base + "/api/family/open", {"uri": "hoard://people/person/7"}, ui_headers(hub))
        assert status == 200 and res["opened"] and http(base + "/api/family/open", {"uri": "hoard://people/person/7"})[0] == 401
        import urllib.request
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(base + "/api/family/uri-links.js", timeout=10) as r:
            assert "javascript" in r.headers["Content-Type"] and r.read().decode("utf-8") == URI_LINKS_JS
        # the tools
        names = {t["name"]: t for t in OpenUriFacet.tools()}
        assert names["hub_describe_uri"]["annotations"]["readOnlyHint"] is True
        assert tools.call(hub, "hub_describe_uri", {"uri": "hoard://people/person/7"})["title"] == "Marta, the adjuster"
        assert tools.call(hub, "hub_open_uri", {"uri": "hoard://people/person/7"})["memory_page"]["app"] == "mopple"
        # a manifest read again forgets what was kept
        hub.facet("open_uri").manifests_changed(["people"])
        assert "cached" not in hub.facet("open_uri").describe("hoard://people/person/7") and len(calls) == 3
    finally:
        server.shutdown()
        server.server_close()
        hub.close()
        mopple.stop()
        people.stop()


def test_describe_without_the_memory_and_a_recall_from_an_older_memory(tmp_path, monkeypatch):
    hub = make_hub(tmp_path, extra_apps=["kafka", "mopple"])
    monkeypatch.setattr(hub, "snapshot", lambda: {"apps": [{**a.to_dict(check_icon=False), "state": "down"} for a in hub.apps]})
    d = hub.facet("open_uri").describe("hoard://kafka/document/abc")
    assert d["ok"] and d["known"] is False and d["reason"] == "memory_unavailable" and d["app_name"] == "Kafka's Hoard"
    hub.close()

    asked = []

    def older(a):
        asked.append(dict(a))
        extra = [name for name in ("dates", "facets", "matched_terms") if name in a]
        if extra:
            raise ValueError("; ".join(f"{name}: Extra inputs are not permitted" for name in extra))
        return {"ok": True, "hits": [{"uri": "hoard://kafka/document/abc", "kind": "document", "title": "Tax letter", "by_app": "kafka"}]}
    mopple = FakeApp("mopple", [{"name": "mopple_recall", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}}],
                     {"mopple_recall": older})
    hub = make_hub(tmp_path / "older", [mopple], extra_apps=["kafka"])
    monkeypatch.setattr(hub, "snapshot", lambda: {"apps": [{**a.to_dict(check_icon=False), "state": "running"} for a in hub.apps]})
    try:
        found = hub.facet("open_uri").recall("letter")
        assert found["memory"] == "up" and [h["title"] for h in found["hits"]] == ["Tax letter"] and "total" not in found
        assert asked[1] == {"query": "letter", "limit": 8, "granularity": "passage"} and len(asked) == 2    # once more, without them
    finally:
        hub.close()
        mopple.stop()


def test_recall_carries_the_total_the_counts_by_app_the_dates_and_the_matched_words(tmp_path, monkeypatch):
    def recall(a):
        return {"ok": True, "total": 12, "has_more": True, "facets": {"origin_app": {"kafka": 9, "people": 3}}, "hits": [
            {"uri": "hoard://kafka/document/abc", "kind": "document", "title": "Tax letter", "snippet": "the letters", "by_app": "kafka",
             "locator": "p. 2", "valid_from": "2026-11-02T10:00:00+00:00", "recorded_from": "2026-11-03T08:00:00+00:00",
             "matched_terms": ["letter"], "matched_words": ["letters"]},
            {"uri": "hoard://people/person/7", "kind": "person", "title": "Marta", "snippet": "", "by_app": "people",
             "matched_terms": [], "matched_words": []}]}
    mopple = FakeApp("mopple", [{"name": "mopple_recall", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}}],
                     {"mopple_recall": recall})
    hub = make_hub(tmp_path, [mopple], extra_apps=["kafka", "people"])
    monkeypatch.setattr(hub, "snapshot", lambda: {"apps": [{**a.to_dict(check_icon=False), "state": "running"} for a in hub.apps]})
    try:
        found = hub.facet("open_uri").recall("letter")
        assert found["total"] == 12 and found["apps"] == [{"app": "kafka", "name": "Kafka's Hoard", "count": 9},
                                                          {"app": "people", "name": "People's Hoard", "count": 3}]
        first, second = found["hits"]
        assert first["date"] == "2026-11-02T10:00:00+00:00" and first["dates"]["recorded_from"].startswith("2026-11-03")
        assert first["matched_words"] == ["letters"] and second["matched_words"] == []
        assert second["open"]["memory_page"]["url"].endswith("uri=hoard%3A%2F%2Fpeople%2Fperson%2F7")
    finally:
        hub.close()
        mopple.stop()


def test_memory_down_and_start_before_open(tmp_path, monkeypatch):
    hub = make_hub(tmp_path, extra_apps=["kafka", "mopple"])
    hub.get("kafka").family["open"] = KAFKA["family"]["open"]
    hub.get("kafka").launchable = True
    states = {"kafka": "down", "mopple": "down"}
    monkeypatch.setattr(hub, "snapshot", lambda: {"apps": [{**a.to_dict(check_icon=False), "state": states.get(a.id, "down")} for a in hub.apps]})
    facet = hub.facet("open_uri")
    assert facet.recall("x") == {"ok": True, "q": "x", "memory": "down", "hits": [], "reason": "not running", "took_ms": 0}
    # stopped: not started unless asked
    res = facet.open("hoard://kafka/document/abc")
    assert res["ok"] is False and res["code"] == "not_running" and res["action"] == "start"
    started, shown = [], []
    monkeypatch.setattr(hub, "start", lambda app_id, wait=True, **k: started.append(app_id) or {"ok": True, "app": app_id})
    monkeypatch.setattr(open_uri, "open_window", lambda url, app_id, *a, **k: shown.append(url) or {"ok": True, "mode": "window"})
    res = facet.open("hoard://kafka/document/abc", start=True)
    assert res["ok"] and res["opened"] and started == ["kafka"] and shown == [res["url"]] and res["started"]["ok"]
    monkeypatch.setattr(hub, "start", lambda app_id, wait=True, **k: {"ok": False, "error": "boom"})
    failed = facet.open("hoard://kafka/document/abc", start=True)
    assert failed["ok"] is False and failed["code"] == "start_failed" and failed["error"] == "boom"
    hub.close()


def test_isolated_hub_opens_nothing(tmp_path, monkeypatch):
    hub = make_hub(tmp_path, extra_apps=["kafka"])
    hub.get("kafka").family["open"] = KAFKA["family"]["open"]
    monkeypatch.setattr(hub, "snapshot", lambda: {"apps": [{**a.to_dict(check_icon=False), "state": "running"} for a in hub.apps]})
    monkeypatch.setattr(hub.config, "isolated", True)
    monkeypatch.setattr(open_uri, "open_window", lambda *a, **k: pytest.fail("an isolated hub opened a window"))
    res = hub.facet("open_uri").open("hoard://kafka/document/abc")
    assert res["ok"] and res["opened"] is False and res["mode"] == "headless" and res["exact"]
    hub.close()


def test_a_phone_goes_by_itself_and_a_desktop_app_answers_with_its_page_in_the_memory(tmp_path, monkeypatch):
    """``mode: page``: nothing is opened on this computer; the page that asks gets the address, also while the Hub is on a trip."""
    hub = make_hub(tmp_path, [])
    windows = []
    for module in (open_uri, core.desktop):
        monkeypatch.setattr(module, "open_window", lambda url, *a, **k: windows.append(url) or {"ok": True, "mode": "window"})
    kafka = SimpleNamespace(id="kafka", name="Kafka's Hoard", kind="web", url="http://127.0.0.1:5200", family={}, icon_path="")
    writers = SimpleNamespace(id="writers", name="Writer's Hoard", kind="window-app", url="http://127.0.0.1:5230", family={}, icon_path="")
    rows = [KAFKA, app("writers", url="http://127.0.0.1:5230"), app("mopple", url="http://127.0.0.1:5182")]
    monkeypatch.setattr(hub, "get", lambda app_id: {"kafka": kafka, "writers": writers}.get(app_id))
    monkeypatch.setattr(core.procs, "health", lambda app_: SimpleNamespace(state="healthy"))
    facet = hub.facet("open_uri")
    monkeypatch.setattr(facet, "_apps", lambda: rows)
    monkeypatch.setattr(hub.config, "isolated", False)

    res = facet.open("hoard://kafka/document/abc", mode="page")
    assert (res["ok"], res["opened"], res["mode"], res["url"]) == (True, False, "page", "http://127.0.0.1:5200/documents/abc")
    chapter = facet.open("hoard://writers/chapter/7", mode="page")
    assert chapter["ok"] and chapter["opened_url"].startswith("http://127.0.0.1:5182/item?uri=") and not chapter["opened"]
    rows.pop()
    alone = facet.open("hoard://writers/chapter/7", mode="page")
    assert (alone["ok"], alone["status"], alone["code"]) == (False, 409, "only_here") and "solo se abre" in alone["note"]["es"]
    assert hub.open("kafka", mode="page") == {"ok": True, "app": "kafka", "mode": "url", "url": "http://127.0.0.1:5200/", "name": "Kafka's Hoard"}
    assert hub.open("writers", mode="page")["code"] == "only_here"

    monkeypatch.setattr(facet, "_elsewhere", lambda: True)
    monkeypatch.setattr(open_uri, "deliver_open", lambda *a: {"ok": True, "exact": True})
    assert not any(facet.open("hoard://kafka/document/abc", mode=m)["opened"] for m in ("page", "window"))
    assert {facet.open("hoard://kafka/document/abc", mode=m)["mode"] for m in ("page", "window")} == {"url"}
    assert not windows
