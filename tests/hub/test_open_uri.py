"""Open by URI: the x-family.open contract (patterns, escapes, hosted apps, states) and its routes and tool."""
from __future__ import annotations

import pytest

from hoard_link.hub import open_uri, tools
from hoard_link.hub.open_uri import OpenUriFacet, Pattern, declared_patterns, join, parse_uri, resolve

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
        assert http(base + "/api/open?uri=hoard%3A%2F%2Fkafka%2Fdocument%2Fabc")[0] == 401          # nobody known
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
        assert mopple.calls[-1]["arguments"] == {"query": "letter", "limit": 8, "granularity": "passage"}
        first, orphan = found["hits"]
        assert first["app"] == "kafka" and first["locator"] == "p. 2" and first["date"] == "2026-11-02T10:00:00+00:00"
        assert first["open"]["exact"] and first["open"]["url"].endswith("/documents/abc?page=p.%202")
        assert orphan["open"]["ok"] is False and orphan["open"]["note"]["en"]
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
