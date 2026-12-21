"""Global search: tool selection, result normalisation over many shapes, the parallel fan-out against fake
apps, the hub's own stores, ordering, timeouts and the HTTP/tool surface."""

from __future__ import annotations

import json
import threading
import time

import pytest

from hoard_link.hub import tools
from hoard_link.hub.search import SearchFacet, drop_known, find_list, mopple_hits, normalise, normalise_item, pick_search_tools

from ._hub_fakes import FakeApp, RecordingNotify, http, make_hub, serve


def _auth(hub):
    """The search routes answer the hub's page or a family token only."""
    return {"Authorization": "Bearer " + hub.token}

RO = {"readOnlyHint": True}


def schema(**props):
    return {"type": "object", "properties": {k: {"type": v} for k, v in props.items()}}


# ---- choosing the tools -------------------------------------------------------------------------------

def test_pick_search_tools_rules():
    cat = [
        {"name": "notes_search", "inputSchema": schema(query="string", limit="integer"), "annotations": RO},
        {"name": "search_links", "inputSchema": schema(q="string")},                                   # no annotations: fine
        {"name": "search", "inputSchema": schema(text="string")},                                      # the plain one goes first
        {"name": "recall_search", "inputSchema": schema(term="string")},
        {"name": "docs_search", "inputSchema": schema(query="string"), "annotations": {"readOnlyHint": False}},   # changes things
        {"name": "files_search", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "folder": {"type": "string"}},
                                                  "required": ["query", "folder"]}},                    # needs more than a text
        {"name": "tags_search", "inputSchema": schema(name="string")},                                  # no text property
        {"name": "echo", "inputSchema": schema(query="string")},                                        # not a search by name
        {"name": "library_search", "inputSchema": {"type": "object", "properties": {"search": {"type": "string"}}, "required": ["search"]}},
        "junk",
    ]
    picked = pick_search_tools(cat)
    assert [t["name"] for t in picked] == ["search", "recall_search", "library_search"]      # max 3 per app, plain "search" first
    assert picked[0] == {"name": "search", "prop": "text", "limit": False}
    all_ = pick_search_tools(cat[:2] + cat[3:4])
    by = {t["name"]: t for t in all_}
    assert by["notes_search"] == {"name": "notes_search", "prop": "query", "limit": True}
    assert by["search_links"]["prop"] == "q" and by["search_links"]["limit"] is False
    assert pick_search_tools([]) == [] and pick_search_tools(None) == []


# ---- normalising answers -------------------------------------------------------------------------------

def test_normalise_shapes():
    base = "http://127.0.0.1:5000"
    r = normalise({"results": [{"title": "T", "snippet": "S", "id": 4, "url": "/n/4", "score": 0.9}]}, base)
    assert r == [{"title": "T", "snippet": "S", "id": "4", "url": base + "/n/4", "score": 0.9}]
    r = normalise({"links": [{"name": "Docs", "description": "<b>Read</b>  the docs", "href": "https://x.test/d", "link_id": 7}]}, base)
    assert r[0]["title"] == "Docs" and r[0]["snippet"] == "Read the docs" and r[0]["url"] == "https://x.test/d" and r[0]["id"] == "7"
    r = normalise({"cards": [{"front": "Capital of France?", "back": "Paris", "uid": "c1"}]})
    assert r[0] == {"title": "Capital of France?", "snippet": "Paris", "id": "c1", "url": ""}
    r = normalise([{"subject": "Invoice", "excerpt": "Total 20", "key": "k"}, {"label": "L", "text": "t"}, "plain string hit", 5, None])
    assert [x["title"] for x in r] == ["Invoice", "L", "plain string hit"]
    r = normalise({"ok": True, "total": 2, "data": [{"filename": "a.pdf", "summary": "x"}]})
    assert r[0]["title"] == "a.pdf"
    r = normalise({"result": {"matches": [{"title": "Deep"}]}})                      # one level down
    assert r[0]["title"] == "Deep"
    r = normalise({"whatever": 3, "stuff": [{"title": "Any list of dicts"}]})
    assert r[0]["title"] == "Any list of dicts"
    # JSON text and MCP-style content blocks
    r = normalise(json.dumps({"hits": [{"title": "From text"}]}))
    assert r[0]["title"] == "From text"
    r = normalise({"content": [{"type": "text", "text": json.dumps([{"title": "Blocks", "id": 1}])}]})
    assert r[0]["title"] == "Blocks"
    # no title: the snippet, then the id
    long_title = normalise_item({"text": "A long text with no title at all, more than ninety characters long so that it is cut " * 2})["title"]
    assert len(long_title) <= 90 and long_title.endswith("…")
    assert normalise_item({"id": 12})["title"] == "12"
    assert normalise_item({"description": "only text"})["title"] == "only text"
    assert normalise_item({"unrelated": 1}) is None and normalise_item(3) is None
    # refs and relative urls
    r = normalise_item({"title": "x", "uri": "hoard://ledger/tx/1"})
    assert r["ref"] == "hoard://ledger/tx/1" and r["url"] == ""
    assert normalise_item({"title": "x", "url": "#/n/1"}, base)["url"] == base + "#/n/1"
    # limit and non-lists
    assert len(normalise({"results": [{"title": str(i)} for i in range(20)]}, limit=5)) == 5
    assert normalise({"results": []}) == [] and normalise("just text") == [] and normalise(None) == [] and find_list({"a": 1}) is None


# ---- the fan-out ----------------------------------------------------------------------------------------

@pytest.fixture
def family(tmp_path):
    apps = {
        "notes": FakeApp("notes", [{"name": "notes_search", "inputSchema": schema(query="string", limit="integer"), "annotations": RO},
                                    {"name": "notes_add", "inputSchema": schema(text="string")}],
                         {"notes_search": lambda a: {"results": [{"title": "Shopping list", "snippet": "milk " + a["query"], "id": 1, "score": 0.4},
                                                                  {"title": "Gift ideas", "id": 2, "score": 0.9}][: a.get("limit", 9)]}}),
        "links": FakeApp("links", [{"name": "search_links", "inputSchema": schema(q="string")}],
                         {"search_links": lambda a: {"links": [{"name": "Docs for " + a["q"], "href": "/l/9", "description": "d"}]}}),
        "hypatia": FakeApp("hypatia", [{"name": "cards_search", "inputSchema": schema(text="string"), "annotations": RO}],
                           {"cards_search": lambda a: {"cards": [{"front": "Q " + a["text"], "back": "A", "uid": "c1"}] * 3}}),
        "funes": FakeApp("funes", [{"name": "recall_search", "inputSchema": schema(query="string")}],
                         {"recall_search": lambda a: {"content": [{"type": "text", "text": json.dumps([{"title": "Memory", "snippet": "x"}])}]}}),
        "broken": FakeApp("broken", [{"name": "search", "inputSchema": schema(query="string")}],
                          {"search": lambda a: (_ for _ in ()).throw(ValueError("index is rebuilding"))}),
        "empty": FakeApp("empty", [{"name": "search", "inputSchema": schema(query="string")}], {"search": lambda a: {"results": []}}),
        "nosearch": FakeApp("nosearch", [{"name": "echo", "inputSchema": schema(query="string")}], {}),
        "legacy": FakeApp("legacy", catalogue_status=404),
    }
    hub = make_hub(tmp_path, list(apps.values()), extra_apps=["down"])
    yield hub, apps
    hub.close()
    for a in apps.values():
        a.stop()


def groups_by_app(res):
    return {g["app"]: g for g in res["groups"]}


def test_search_fans_out_normalises_and_orders(family):
    hub, apps = family
    search = hub.facet("search")
    res = search.search("tea", limit=2)
    assert res["ok"] and res["q"] == "tea" and res["took_ms"] >= 0
    g = groups_by_app(res)
    # each app got its own argument name, and `limit` only where the schema has it
    assert apps["notes"].calls[-1]["arguments"] == {"query": "tea", "limit": 2}
    assert apps["links"].calls[-1]["arguments"] == {"q": "tea"}
    assert apps["hypatia"].calls[-1]["arguments"] == {"text": "tea"}
    assert [r["title"] for r in g["notes"]["results"]] == ["Shopping list", "Gift ideas"]
    assert g["notes"]["tool"] == "notes_search" and g["notes"]["name"] == "Notes's Hoard" and g["notes"]["ms"] >= 0
    assert g["links"]["results"][0] == {"title": "Docs for tea", "snippet": "d", "id": "", "url": hub.get("links").url + "/l/9"}
    assert len(g["hypatia"]["results"]) == 1                       # three copies of the same card
    assert g["funes"]["results"][0]["title"] == "Memory"           # MCP-style content block
    assert g["broken"]["error"] == "index is rebuilding" and g["broken"]["results"] == []
    assert g["empty"]["results"] == [] and "error" not in g["empty"]
    assert "nosearch" not in g and "legacy" not in g and "down" not in g and "notes_add" not in json.dumps(res)
    reasons = {s["app"]: s["reason"] for s in res["skipped"]}
    assert reasons["nosearch"] == "no search tool" and "legacy" in reasons and "down" in reasons
    assert not any(c["name"] == "notes_add" for c in apps["notes"].calls)      # a non-search tool is never called
    # the best score first, apps with hits before empty ones, failures last
    order = [x["app"] for x in res["groups"] if not x.get("own")]
    assert order[0] == "notes"
    assert order.index("broken") > order.index("hypatia") and order.index("empty") > order.index("hypatia")
    assert res["hits"] == sum(len(x["results"]) for x in res["groups"])


def test_apps_filter_and_catalogue_cache(family):
    hub, apps = family
    search = hub.facet("search")
    res = search.search("x", apps=["links", "funes"])
    assert {g["app"] for g in res["groups"]} == {"links", "funes"}
    before = len(apps["links"].calls)
    search.search("y", apps=["links"])
    assert len(apps["links"].calls) == before + 1
    # the catalogue is cached: dropping the tool from the app does not matter until the cache expires
    apps["links"].tools = []
    assert groups_by_app(search.search("z", apps=["links"]))["links"]["results"]
    search.reset_cache()
    res = search.search("z", apps=["links"])
    assert res["groups"] == [] and res["skipped"][0]["reason"] == "no search tool"
    assert search.search("")["ok"] is False and search.search("   ")["status"] == 400


def test_a_slow_app_times_out_without_holding_the_others(tmp_path):
    slow = FakeApp("slow", [{"name": "search", "inputSchema": schema(query="string")}], {"search": lambda a: {"results": [{"title": "late"}]}},
                   delay=10.0)
    fast = FakeApp("fast", [{"name": "search", "inputSchema": schema(query="string")}], {"search": lambda a: {"results": [{"title": "now"}]}})
    hub = make_hub(tmp_path, [slow, fast])
    try:
        search = hub.facet("search")
        search.call_timeout_s = 0.6
        res = search.search("q")
        g = groups_by_app(res)
        assert g["fast"]["results"][0]["title"] == "now"
        assert g["slow"]["results"] == [] and g["slow"]["error"]
        assert res["took_ms"] < 6000          # far below the slow app's 10 s; slow CI runners need the margin
        assert [x["app"] for x in res["groups"] if not x.get("own")][0] == "fast"
    finally:
        hub.close()
        slow.stop()
        fast.stop()


# ---- the hub's own stores ----------------------------------------------------------------------------------

class FakeMail:
    id = "mailgate"

    def __init__(self):
        self.calls = []

    def search(self, q, sphere=None, days=30, limit=20):
        self.calls.append((q, sphere, days, limit))
        return [{"id": 5, "kind": "mail", "subject": "Your invoice", "from_name": "Shop", "snippet": "total 20 EUR", "score": 0.7},
                {"id": 6, "kind": "chat", "snippet": "invoice sent", "from_addr": "ann@x.test"}]


class FakeNotifyHistory(RecordingNotify):
    def history(self, limit=50, **kw):
        return {"items": [{"id": 1, "title": "Payment failed", "body": "Shop invoice", "url": "http://x/1"},
                          {"id": 2, "title": "Backup done", "body": "ok"}]}


def test_own_groups_mail_refs_and_notify(family):
    hub, _ = family
    hub._facets_by_id["mailgate"] = FakeMail()
    hub._facets_by_id["notify"] = FakeNotifyHistory()
    hub.facet("refs").link("hoard://ledger/tx/1", "hoard://kafka/document/2", "purchase", from_label="Invoice Shop 20 EUR")
    res = hub.facet("search").search("invoice", limit=5)
    g = groups_by_app(res)
    assert g["mail"]["own"] and [r["title"] for r in g["mail"]["results"]] == ["Your invoice", "invoice sent"]
    assert g["mail"]["results"][0]["snippet"].startswith("Shop")
    assert hub.facet("mailgate").calls[0] == ("invoice", None, 30, 5)
    assert g["refs"]["results"][0]["uri"] == "hoard://ledger/tx/1"
    assert [r["title"] for r in g["notify"]["results"]] == ["Payment failed"] and g["notify"]["results"][0]["url"] == "http://x/1"
    # asking for some apps only does not drag the hub's stores in, unless named
    assert not any(x.get("own") for x in hub.facet("search").search("invoice", apps=["notes"])["groups"])
    only = hub.facet("search").search("invoice", apps=["mail"])
    assert [x["app"] for x in only["groups"]] == ["mail"]
    # a facet that blows up becomes a group error, not a failed search
    class Boom:
        def search(self, *a, **k):
            raise RuntimeError("db locked")
    hub._facets_by_id["mailgate"] = Boom()
    res = hub.facet("search").search("invoice", apps=["mail"])
    assert res["ok"] and res["groups"][0]["error"].startswith("RuntimeError")
    # facets that are not there simply add nothing
    for fid in ("mailgate", "notify", "refs"):
        hub._facets_by_id.pop(fid, None)
    assert not any(x.get("own") for x in hub.facet("search").search("invoice")["groups"])


# ---- HTTP and tool ----------------------------------------------------------------------------------------------

def test_http_and_tool(family):
    hub, apps = family
    server = serve(hub)
    try:
        status, body = http(hub.config.url + "/api/search?q=gift&apps=notes,links&limit=1", headers=_auth(hub))
        assert status == 200 and body["ok"] and {g["app"] for g in body["groups"]} == {"notes", "links"}
        assert len(next(g for g in body["groups"] if g["app"] == "notes")["results"]) == 1
        status, body = http(hub.config.url + "/api/search", headers=_auth(hub))
        assert status == 400 and "q is required" in body["error"]
    finally:
        server.shutdown()
    tool = next(t for t in SearchFacet.tools() if t["name"] == "hub_search")
    assert tool["annotations"]["readOnlyHint"] and len(tool["description"].splitlines()[0]) <= 110
    res = tools.call(hub, "hub_search", {"q": "tea", "apps": "notes", "limit": 3})
    assert res["ok"] and res["groups"][0]["app"] == "notes" and "status" not in res
    assert tools.call(hub, "hub_search", {"q": ""})["ok"] is False


def test_finders_count_and_the_internet_does_not():
    from hoard_link.hub.search import pick_search_tools
    q = {"type": "object", "properties": {"query": {"type": "string"}}}
    t = {"type": "object", "properties": {"text": {"type": "string"}}}
    ro = {"readOnlyHint": True}
    tools = [
        {"name": "web_search", "inputSchema": q, "annotations": ro, "description": "Search the internet"},
        {"name": "studio_stock_search", "inputSchema": q, "annotations": ro},
        {"name": "find_people", "inputSchema": q, "annotations": ro},
        {"name": "shipments_list", "inputSchema": t, "annotations": ro},
        {"name": "media_list", "inputSchema": q},                       # does not say it only reads
        {"name": "mail_scan", "inputSchema": q, "annotations": {"readOnlyHint": False}},
        {"name": "doc_search", "inputSchema": q, "description": "Search the archived papers"},
        {"name": "hf_search", "inputSchema": q, "annotations": ro},
        {"name": "lots_search", "inputSchema": q, "annotations": {"readOnlyHint": True, "openWorldHint": True}},
    ]
    assert {p["name"] for p in pick_search_tools(tools)} == {"find_people", "doc_search"}


# ---- Mopple, the first knowledge source ----------------------------------------------------------------------------

UUID = "1f2b6847-3fdc-40c8-ae63-80e16bde53cf"


def mopple_app(delay=0.0, answer=None):
    """A fake Mopple: ``mopple_recall`` answers like the real one (hits with a hoard:// URI and the app they came from)."""
    hits = [
        {"uri": "hoard://notes/note/1", "kind": "note", "title": "Shopping list", "snippet": "milk", "score": 0.03, "by_app": "notes",
         "scope": {"sphere": "personal", "project": None, "world": None}},
        {"uri": f"hoard://links/link/{UUID}", "kind": "link", "title": "Docs", "snippet": "<b>read</b> it", "score": 0.02, "by_app": "links"},
        {"uri": "hoard://mopple/skill/invoice", "kind": "skill", "title": "invoice", "score": 0.01, "by_app": "mopple"},
    ]
    return FakeApp("mopple", [{"name": "mopple_recall", "inputSchema": schema(query="string", limit="integer", source_app="string"),
                               "annotations": RO}],
                   {"mopple_recall": answer or (lambda a: {"ok": True, "hits": hits[: a.get("limit", 10)], "pruned": 0})}, delay=delay)


def search_family():
    notes = FakeApp("notes", [{"name": "notes_search", "inputSchema": schema(query="string", limit="integer"), "annotations": RO}],
                    {"notes_search": lambda a: {"results": [{"title": "Shopping list", "id": 1, "uri": "hoard://notes/note/1", "score": 0.9},
                                                             {"title": "Only here", "id": 2, "score": 0.5}]}})
    links = FakeApp("links", [{"name": "search_links", "inputSchema": schema(q="string")}],
                    {"search_links": lambda a: {"links": [{"name": "Docs", "id": UUID}, {"name": "Short id", "id": "7"}]}})
    return notes, links


def test_mopple_answers_first_with_origin_apps_and_dedupes(tmp_path):
    notes, links = search_family()
    mopple = mopple_app()
    hub = make_hub(tmp_path, [notes, links, mopple])
    try:
        res = hub.facet("search").search("shop", limit=5)
        g = groups_by_app(res)
        assert res["groups"][0]["app"] == "mopple" and res["groups"][0]["knowledge"] and res["groups"][0]["tool"] == "mopple_recall"
        assert mopple.calls[-1]["name"] == "mopple_recall" and mopple.calls[-1]["arguments"] == {"query": "shop", "limit": 5}
        hits = g["mopple"]["results"]
        assert [h["app"] for h in hits] == ["notes", "links", "mopple"]                  # the origin of each item, from its URI
        assert hits[0].pop("open")["reason"] == "no_pattern"                              # where it opens: the app's home
        assert hits[0] == {"title": "Shopping list", "snippet": "milk", "id": "hoard://notes/note/1", "url": "", "app": "notes",
                           "kind": "note", "ref": "hoard://notes/note/1", "score": 0.03,
                           "scope": {"sphere": "personal", "project": None, "world": None}}
        assert hits[1]["snippet"] == "read it"                                             # HTML stripped
        # the fan-out still answers, minus what Mopple returned: same URI, same long id; a short id is never merged
        assert [r["title"] for r in g["notes"]["results"]] == ["Only here"]
        assert [r["title"] for r in g["links"]["results"]] == ["Short id"]
        assert res["providers"]["mopple"]["ok"] and res["providers"]["mopple"]["hits"] == 3 and res["providers"]["mopple"]["deduped"] == 2
        assert res["hits"] == sum(len(x["results"]) for x in res["groups"]) and not res["skipped"]
    finally:
        hub.close()
        for a in (notes, links, mopple):
            a.stop()


def test_mopple_down_is_skipped_and_the_fan_out_is_intact(tmp_path):
    notes, links = search_family()
    hub = make_hub(tmp_path, [notes, links], extra_apps=["mopple"])                      # known to the hub, not running
    try:
        res = hub.facet("search").search("shop")
        assert "mopple" not in groups_by_app(res) and "mopple" not in res["providers"]
        assert [s["reason"] for s in res["skipped"] if s["app"] == "mopple"] == ["not running"]      # once
        g = groups_by_app(res)
        assert len(g["notes"]["results"]) == 2 and len(g["links"]["results"]) == 2        # nothing deduped
    finally:
        hub.close()
        notes.stop()
        links.stop()
    # not installed at all: no group, no skipped entry, no provider entry
    notes, links = search_family()
    hub = make_hub(tmp_path / "b", [notes, links]) if (tmp_path / "b").mkdir() is None else None
    try:
        res = hub.facet("search").search("shop")
        assert not any(s["app"] == "mopple" for s in res["skipped"]) and res["providers"] == {}
    finally:
        hub.close()
        notes.stop()
        links.stop()


def test_mopple_failing_or_slow_never_fails_the_search(tmp_path):
    def boom(a):
        raise ValueError("index is rebuilding")
    notes, links = search_family()
    broken = mopple_app(answer=boom)
    hub = make_hub(tmp_path, [notes, links, broken])
    try:
        res = hub.facet("search").search("shop")
        assert res["ok"] and "mopple" not in groups_by_app(res) and len(groups_by_app(res)["notes"]["results"]) == 2
        assert res["providers"]["mopple"]["ok"] is False
        assert any(s["app"] == "mopple" and "index is rebuilding" in s["reason"] for s in res["skipped"])
    finally:
        hub.close()
        for a in (notes, links, broken):
            a.stop()
    # an answer that says ok:false is an error too, not an empty group
    notes, links = search_family()
    refused = mopple_app(answer=lambda a: {"ok": False, "error": "busy"})
    hub = make_hub(tmp_path / "c", [notes, links, refused]) if (tmp_path / "c").mkdir() is None else None
    try:
        res = hub.facet("search").search("shop")
        assert "mopple" not in groups_by_app(res) and any(s["app"] == "mopple" and "busy" in s["reason"] for s in res["skipped"])
    finally:
        hub.close()
        for a in (notes, links, refused):
            a.stop()


def test_a_slow_mopple_times_out_without_holding_the_search(tmp_path):
    notes, links = search_family()
    slow = mopple_app(delay=10.0)
    hub = make_hub(tmp_path, [notes, links, slow])
    try:
        search = hub.facet("search")
        search.mopple_timeout_s = 0.6
        res = search.search("shop")
        assert res["ok"] and res["took_ms"] < 6000
        assert "mopple" not in groups_by_app(res) and len(groups_by_app(res)["notes"]["results"]) == 2
        assert res["providers"]["mopple"]["ok"] is False
        assert any(s["app"] == "mopple" and s["reason"].startswith("mopple_recall") for s in res["skipped"])
    finally:
        hub.close()
        for a in (notes, links, slow):
            a.stop()


def test_mopple_and_the_apps_filter(tmp_path):
    notes, links = search_family()
    mopple = mopple_app()
    hub = make_hub(tmp_path, [notes, links, mopple])
    try:
        search = hub.facet("search")
        res = search.search("shop", apps=["notes"])                                       # one app: Mopple is asked for it only
        assert mopple.calls[-1]["arguments"]["source_app"] == "notes"
        assert [h["app"] for h in groups_by_app(res)["mopple"]["results"]] == ["notes"]
        res = search.search("shop", apps=["notes", "links"])                              # several: the memory's own list
        assert mopple.calls[-1]["arguments"] == {"query": "shop", "limit": 8, "source_app": ["links", "notes"]}
        assert [h["app"] for h in groups_by_app(res)["mopple"]["results"]] == ["notes", "links"]
        calls = len(mopple.calls)
        res = search.search("shop", apps=["mail"])                                         # only the hub's own stores: no Mopple
        assert len(mopple.calls) == calls and "mopple" not in res["providers"]
    finally:
        hub.close()
        for a in (notes, links, mopple):
            a.stop()


def test_mopple_hits_and_drop_known_units():
    assert mopple_hits({"ok": True, "hits": [{"uri": "hoard://a/x/1", "title": "T"}, "junk", {}, {"title": "No uri", "by_app": "b"}]}, 9) == [
        {"title": "T", "snippet": "", "id": "hoard://a/x/1", "url": "", "app": "a", "kind": "", "ref": "hoard://a/x/1"},
        {"title": "No uri", "snippet": "", "id": "", "url": "", "app": "b", "kind": ""}]
    assert mopple_hits({"hits": [{"uri": "hoard://a/x/1", "title": "T"}, {"uri": "hoard://b/x/2", "title": "U"}]}, 9, {"b"})[0]["app"] == "b"
    assert mopple_hits("not json", 3) == [] and mopple_hits({"ok": True}, 3) == []
    known = mopple_hits({"hits": [{"uri": "hoard://a/x/1", "title": "T"}]}, 9)
    groups = [{"app": "a", "results": [{"ref": "hoard://a/x/1"}, {"ref": "hoard://a/x/2"}, {"id": "1"}, {"id": "1", "title": "T"}]},
              {"app": "mail", "own": True, "results": [{"ref": "hoard://a/x/1"}]}]
    assert drop_known(groups, known) == 3 and len(groups[0]["results"]) == 2 and not groups[1]["results"]


# ---- Mopple passages ----------------------------------------------------------------------------------------------

PASSAGE_HITS = [
    {"uri": "hoard://notes/note/1", "kind": "note", "title": "Shopping list", "snippet": "milk and <i>bread</i>", "score": 0.04,
     "by_app": "notes", "locator": "p2", "chunk_uri": "hoard://notes/note/1#p2",
     "also_in": [{"uri": f"hoard://links/link/{UUID}", "title": "Docs", "chunk_uri": f"hoard://links/link/{UUID}#c1", "locator": "c1"},
                 "junk", {"title": "no uri"}]},
    {"uri": "hoard://mopple/skill/invoice", "kind": "skill", "title": "invoice", "snippet": "send it", "score": 0.01,
     "by_app": "mopple", "locator": "", "chunk_uri": None, "also_in": []},
]


def passage_mopple(refuse: bool = False):
    def recall(a):
        if a.get("granularity") is None:
            return {"ok": True, "hits": [{"uri": "hoard://notes/note/1", "title": "Shopping list", "snippet": "milk", "locator": "p2"}]}
        if refuse:
            raise ValueError("granularity: Extra inputs are not permitted")
        return {"ok": True, "hits": PASSAGE_HITS[: a.get("limit", 10)], "granularity": "passage"}
    return mopple_app(answer=recall)


def test_passages_ask_mopple_for_passages_and_show_the_cited_passage(tmp_path):
    notes, links = search_family()
    mopple = passage_mopple()
    hub = make_hub(tmp_path, [notes, links, mopple])
    try:
        search = hub.facet("search")
        res = search.search("shop", limit=5, passages=True)
        assert res["passages"] is True
        assert mopple.calls[-1]["arguments"] == {"query": "shop", "limit": 5, "granularity": "passage"}
        hits = groups_by_app(res)["mopple"]["results"]
        assert hits[0]["snippet"] == "milk and bread" and hits[0]["locator"] == "p2"
        assert hits[0]["chunk_uri"] == "hoard://notes/note/1#p2"
        assert hits[0]["also_in"] == [{"uri": f"hoard://links/link/{UUID}", "title": "Docs",
                                       "chunk_uri": f"hoard://links/link/{UUID}#c1", "locator": "c1", "app": "links"}]
        assert hits[1]["chunk_uri"] is None and hits[1]["also_in"] == [] and hits[1]["locator"] == ""
        # the apps' own searches are asked as always, and still lose what Mopple returned
        assert [r["title"] for r in groups_by_app(res)["notes"]["results"]] == ["Only here"]
        # by default nothing changes: no granularity sent, no passage fields, no passages flag
        res = search.search("shop", limit=5)
        assert mopple.calls[-1]["arguments"] == {"query": "shop", "limit": 5} and "passages" not in res
        assert set(groups_by_app(res)["mopple"]["results"][0]) == {"title", "snippet", "id", "url", "app", "kind", "ref", "open"}
        # with one app asked for, source_app and granularity travel together
        search.search("shop", apps=["notes"], passages=True)
        assert mopple.calls[-1]["arguments"] == {"query": "shop", "limit": 8, "source_app": "notes", "granularity": "passage"}
    finally:
        hub.close()
        for a in (notes, links, mopple):
            a.stop()


def test_passages_with_an_older_mopple_are_named_not_retried(tmp_path):
    notes, links = search_family()
    older = passage_mopple(refuse=True)
    hub = make_hub(tmp_path, [notes, links, older])
    try:
        res = hub.facet("search").search("shop", passages=True)
        assert res["ok"] and "mopple" not in groups_by_app(res) and len(groups_by_app(res)["notes"]["results"]) == 2
        entry = next(s for s in res["skipped"] if s["app"] == "mopple" and s["reason"].startswith("mopple_recall"))
        assert "granularity" in entry["reason"] and "update" in entry["hint"]
        assert res["providers"]["mopple"]["unsupported"] == ["granularity"] and not res["providers"]["mopple"]["ok"]
        assert len(older.calls) == 1                                                       # no silent retry without passages
        assert groups_by_app(hub.facet("search").search("shop"))["mopple"]["results"]       # without passages it answers
    finally:
        hub.close()
        for a in (notes, links, older):
            a.stop()


def test_passages_over_http_and_the_tool(tmp_path):
    notes, links = search_family()
    mopple = passage_mopple()
    hub = make_hub(tmp_path, [notes, links, mopple])
    server = serve(hub)
    try:
        status, body = http(hub.config.url + "/api/search?q=shop&passages=1", headers=_auth(hub))
        assert status == 200 and body["passages"] is True
        assert body["groups"][0]["results"][0]["locator"] == "p2"
        assert mopple.calls[-1]["arguments"]["granularity"] == "passage"
        status, body = http(hub.config.url + "/api/search?q=shop&passages=0", headers=_auth(hub))
        assert status == 200 and "passages" not in body and "granularity" not in mopple.calls[-1]["arguments"]
        tool = next(t for t in SearchFacet.tools() if t["name"] == "hub_search")
        assert tool["inputSchema"]["properties"]["passages"]["type"] == "boolean"
        res = tools.call(hub, "hub_search", {"q": "shop", "passages": True})
        assert res["ok"] and res["groups"][0]["results"][0]["also_in"][0]["app"] == "links"
        res = tools.call(hub, "hub_search", {"q": "shop"})
        assert "passages" not in res and "granularity" not in mopple.calls[-1]["arguments"]
    finally:
        server.shutdown()
        hub.close()
        for a in (notes, links, mopple):
            a.stop()


# ---- the search engine: memory options, pages, facets, freshness, where each hit opens ------------------------------

from hoard_link.hub.search import freshness_view, memory_options, options_from_query  # noqa: E402

from ._search_memory_fake import FakeMemory, memory_schema                           # noqa: E402


def engine(tmp_path, memory=None, *, with_people=True):
    """A hub with the fake memory, Kafka (deep links), People (its own search, no deep link), Links (stopped,
    startable, deep links) and Guest (hosted inside Host)."""
    memory = memory or FakeMemory()
    mopple = FakeApp("mopple", [{"name": "mopple_recall", "inputSchema": memory_schema(), "annotations": RO}],
                     {"mopple_recall": memory.recall})
    kafka, host = FakeApp("kafka"), FakeApp("host")
    fakes = [mopple, kafka, host]
    if with_people:
        fakes.append(FakeApp("people", [{"name": "people_search", "inputSchema": schema(query="string", limit="integer"), "annotations": RO}],
                             {"people_search": lambda a: {"results": [{"title": "Marta (own search)", "id": "p7"}]}}))
    hub = make_hub(tmp_path, fakes, extra_apps=["links", "guest"])
    hub.get("kafka").family["open"] = [{"uri": "hoard://kafka/document/{id}", "locator": "page:{page}", "path": "/documents/{id}?page={page}"},
                                       {"uri": "hoard://kafka/document/{id}", "path": "/documents/{id}"}]
    hub.get("links").family["open"] = [{"uri": "hoard://links/document/article-{id}", "path": "/#/read/{id}"}]
    hub.get("links").launchable = True
    hub.get("guest").family["absorbed_by"] = {"id": "host", "module": "guest"}
    return hub, memory, fakes


def stop_all(hub, fakes):
    hub.close()
    for f in fakes:
        f.stop()


def test_memory_options_are_checked_like_the_memory_checks_them():
    assert memory_options(None) == {} and memory_options({}) == {}
    ok = memory_options({"match": "all", "prefix": True, "order": "recent", "order_by": "valid_from", "offset": 20,
                         "kinds": "document", "scope": "work", "meta": {"year": 2026}, "locator_prefix": ["page:"],
                         "freshness": False, "per_document": 3, "with_title": None})
    assert ok == {"match": "all", "prefix": True, "order": "recent", "order_by": "valid_from", "offset": 20, "kinds": ["document"],
                  "scope": {"sphere": "work"}, "meta": {"year": 2026}, "locator_prefix": ["page:"], "freshness": False, "per_document": 3}
    assert memory_options({"scope": '{"sphere": "work", "project": "p1"}'})["scope"] == {"sphere": "work", "project": "p1"}
    for bad, words in [({"match": "fuzzy"}, "match"), ({"prefix": True}, "prefix applies"), ({"match": "any", "prefix": True}, "prefix"),
                       ({"with_title": True, "match": "text"}, "with_title"), ({"order_by": "valid_from"}, "order_by"),
                       ({"offset": -1}, "offset"), ({"per_document": 50}, "per_document"), ({"kinds": ["a b/c"]}, "kinds"),
                       ({"scope": {"planet": "x"}}, "scope"), ({"meta": {}}, "meta"), ({"colour": "red"}, "unknown option"),
                       ({"locator_prefix": "page:"}, "locator_prefix")]:
        with pytest.raises(ValueError, match=words):
            memory_options(bad)
    q = {"match": "phrase", "prefix": "1", "offset": "40", "kinds": "note,person", "meta": '{"a": 1}', "locator_prefix": '["p:1"]', "scope": "work"}
    assert options_from_query(q.get) == {"match": "phrase", "prefix": True, "offset": 40, "kinds": ["note", "person"], "meta": {"a": 1},
                                         "locator_prefix": ["p:1"], "scope": "work"}
    with pytest.raises(ValueError):
        options_from_query({"offset": "many"}.get)
    with pytest.raises(ValueError):
        options_from_query({"prefix": "maybe"}.get)


def test_freshness_view_marks_late_and_failing_apps():
    now = 1_796_810_000.0          # 2026-12-09 around 09:53 UTC
    view = freshness_view({
        "kafka": {"last_recorded": "2026-12-06T09:00:00+00:00", "imports": [{"importer": "kafka", "last_ok": "2026-12-05T09:00:00+00:00", "ok": True}]},
        "people": {"last_recorded": "x", "imports": [{"importer": "people", "last_ok": "2026-12-09T08:00:00Z", "ok": True, "error": "secret"}]},
        "links": {"imports": [{"importer": "links", "last_ok": "2026-12-09T08:00:00Z", "ok": False}]},
        "notes": {"last_recorded": "2026-12-01T00:00:00Z", "imports": []},
        "junk": "nope"}, now=now)
    assert view["kafka"]["stale"] and view["kafka"]["lag_s"] > 3 * 86400 and view["kafka"]["last_ok"].startswith("2026-12-05T09:00")
    assert not view["people"]["stale"] and "error" not in view["people"]["imports"][0]
    assert view["links"]["stale"] and view["links"]["failing"] == ["links"]
    assert view["notes"]["stale"] is False and "lag_s" not in view["notes"] and "junk" not in view
    assert freshness_view(None) == {}


def test_options_reach_the_memory_and_the_answer_is_paged_and_resolved(tmp_path):
    hub, memory, fakes = engine(tmp_path)
    try:
        search = hub.facet("search")
        res = search.search("factura agua", limit=5, options={"match": "all", "order": "recent"})
        args = memory.calls[-1]
        assert args == {"query": "factura agua", "limit": 5, "match": "all", "order": "recent"}
        assert res["ok"] and res["memory"] == "up" and res["total"] == 30 and res["has_more"] is True and res["offset"] == 0
        assert res["terms"] == {"used": ["factura", "agua"], "dropped": [], "too_short": []}
        assert res["options"] == {"match": "all", "order": "recent"}
        hits = res["groups"][0]["results"]
        assert len(hits) == 5 and hits[0]["title"] == "Factura del agua n.º 1"                       # newest first
        assert hits[0]["date"].startswith("2026-") and hits[0]["open"]["exact"] is True
        assert hits[0]["open"]["url"] == hub.get("kafka").url.rstrip("/") + "/documents/bill-1"
        assert res["freshness"]["kafka"]["stale"] is True                                            # its importer is days behind
        # the next page: memory only, same list, no overlap
        res2 = search.search("factura agua", limit=5, options={"match": "all", "order": "recent", "offset": 5})
        assert res2["sources"] == "memory" and [g["app"] for g in res2["groups"]] == ["mopple"]
        assert res2["groups"][0]["results"][0]["title"] == "Factura del agua n.º 6" and res2["offset"] == 5
        # passages: the locator decides the exact place
        res = search.search("gotera", options={"match": "any"}, passages=True)
        roof = res["groups"][0]["results"][0]
        assert roof["locator"] == "page:1" and roof["open"]["url"].endswith("/documents/roof?page=1") and roof["open"]["locator_used"]
        # a stopped app that can start, an app without deep links, a hosted app
        res = search.search("guia cartas", options={"match": "all"})
        guide = res["groups"][0]["results"][0]
        assert guide["open"]["action"] == "start" and guide["open"]["exact"] and guide["open"]["url"].endswith("/#/read/9")
        res = search.search("marta", options={"match": "any"})
        marta = next(h for h in res["groups"][0]["results"] if h["app"] == "people")
        assert marta["open"]["exact"] is False and marta["open"]["reason"] == "no_pattern" and marta["open"]["action"] == "open"
        assert any(g["app"] == "people" for g in res["groups"][1:])                                 # the app's own search too
        res = search.search("puerto faro", options={"match": "all"})
        note = res["groups"][0]["results"][0]
        assert note["open"]["hosted_in"] == "host" and note["open"]["url"].startswith(hub.get("host").url.rstrip("/") + "/guest")
        # without options nothing new is sent (the classic answer)
        search.search("tejado")
        assert memory.calls[-1] == {"query": "tejado", "limit": 8}
    finally:
        stop_all(hub, fakes)


def test_memory_only_filters_and_the_count_alone(tmp_path):
    hub, memory, fakes = engine(tmp_path)
    people = fakes[-1]
    try:
        search = hub.facet("search")
        calls = len(people.calls)
        res = search.search("marta seguro", options={"kinds": ["person"], "scope": "work", "match": "any"})
        assert memory.calls[-1]["kinds"] == ["person"] and memory.calls[-1]["scope"] == {"sphere": "work"}
        assert res["sources"] == "memory" and len(people.calls) == calls and [g["app"] for g in res["groups"]] == ["mopple"]
        assert {h["kind"] for h in res["groups"][0]["results"]} == {"person"}
        res = search.search("factura", limit=0)
        assert memory.calls[-1] == {"query": "factura", "limit": 0, "offset": 0}
        assert res["count_only"] and res["total"] == 31 and res["groups"][0]["results"] == [] and len(people.calls) == calls
        # limits: above 100 only paged, never above 500, never negative
        assert search.search("factura", limit=200)["status"] == 400
        assert search.search("factura", limit=200, options={"match": "any"})["ok"]
        assert memory.calls[-1]["limit"] == 200
        assert search.search("factura", limit=501, options={"match": "any"})["status"] == 400
        assert search.search("factura", limit=-1)["status"] == 400
        assert search.search("factura", options={"order_by": "valid_from"})["status"] == 400
    finally:
        stop_all(hub, fakes)


def test_facets_are_the_memorys_own_exact_counts(tmp_path):
    hub, memory, fakes = engine(tmp_path)
    try:
        search = hub.facet("search")
        search.facet_timeout_s = 10.0                                   # a busy machine must not turn a count into "partial"
        before = len(memory.calls)
        res = search.search("seguro tejado", options={"match": "any"}, facets=True)
        fa = res["facets"]
        assert fa["ok"] and fa["exact"] and fa["complete"] and fa["total"] == res["total"] == 3
        assert "window" not in fa and "partial" not in fa
        assert {x["app"]: (x["count"], x["exact"]) for x in fa["apps"]} == {"kafka": (1, True), "people": (1, True), "links": (1, True)}
        assert {x["kind"]: x["count"] for x in fa["kinds"]} == {"document": 2, "person": 1}
        assert fa["apps"][0]["name"] == "Kafka's Hoard"
        assert len(memory.calls) == before + 1                          # counted in the page's own call: no window
        assert memory.calls[-1]["facets"] == ["origin_app", "kind"] and memory.calls[-1]["limit"] == 8
        # many more hits than a page: still exact, still one call
        before = len(memory.calls)
        res = search.search("factura", options={"match": "any"}, facets=True, limit=5)
        fa = res["facets"]
        assert {x["app"]: (x["count"], x["exact"]) for x in fa["apps"]} == {"kafka": (31, True)} and fa["total"] == 31
        assert {x["kind"]: x["count"] for x in fa["kinds"]} == {"document": 31} and len(memory.calls) == before + 1
        # a type filter: the apps keep it; the types are counted once more without it, so the other chips keep theirs
        before = len(memory.calls)
        res = search.search("seguro tejado", options={"match": "any", "kinds": ["person"]}, facets=True)
        fa = res["facets"]
        assert {x["app"]: x["count"] for x in fa["apps"]} == {"people": 1}
        assert {x["kind"]: x["count"] for x in fa["kinds"]} == {"document": 2, "person": 1} and all(x["exact"] for x in fa["kinds"])
        beside = [c for c in memory.calls[before:] if c["limit"] == 0]
        assert len(memory.calls) == before + 2 and len(beside) == 1
        assert beside[0]["facets"] == ["kind"] and "kinds" not in beside[0] and beside[0]["freshness"] is False
        # a selected filter without hits still shows, at zero
        res = search.search("seguro tejado", options={"match": "any", "kinds": ["recipe"]}, facets=True)
        assert {x["kind"]: x["count"] for x in res["facets"]["kinds"]} == {"document": 2, "person": 1, "recipe": 0}
        assert res["facets"]["apps"] == [] and res["total"] == 0
        # the next page asks for no counts
        before = len(memory.calls)
        res = search.search("factura", options={"match": "any", "offset": 3}, facets=True)
        assert "facets" not in res and len(memory.calls) == before + 1 and "facets" not in memory.calls[-1]
    finally:
        stop_all(hub, fakes)


def test_several_origin_apps_keep_an_exact_total_and_their_counts(tmp_path):
    hub, memory, fakes = engine(tmp_path)
    try:
        search = hub.facet("search")
        search.facet_timeout_s = 10.0
        before = len(memory.calls)
        res = search.search("seguro tejado", apps=["kafka", "people"], options={"match": "any"}, facets=True)
        page = next(c for c in memory.calls[before:] if c["limit"] == 8)
        assert page["source_app"] == ["kafka", "people"]                 # the memory filters: nothing is cut afterwards
        assert res["total"] == 2 and {h["app"] for h in res["groups"][0]["results"]} == {"kafka", "people"}
        fa = res["facets"]
        assert {x["app"]: x["count"] for x in fa["apps"]} == {"kafka": 1, "links": 1, "people": 1}   # without the app filter
        assert {x["kind"]: x["count"] for x in fa["kinds"]} == {"document": 1, "person": 1}          # with it
        wide = next(c for c in memory.calls[before:] if c["limit"] == 0)
        assert wide["facets"] == ["origin_app"] and "source_app" not in wide
        assert set(res["freshness"]) == {"kafka", "people"}
        # the count beside the page not coming back leaves the filtered counts and says so
        search._facet_count = lambda *a, **k: None
        res = search.search("seguro tejado", apps=["kafka", "people"], options={"match": "any"}, facets=True)
        assert res["facets"]["ok"] and res["facets"]["partial"] == ["apps"]
        assert {x["app"]: x["count"] for x in res["facets"]["apps"]} == {"kafka": 1, "people": 1}
    finally:
        stop_all(hub, fakes)


def test_dates_and_matched_words_reach_each_hit(tmp_path):
    hub, memory, fakes = engine(tmp_path)
    try:
        search = hub.facet("search")
        res = search.search("facturas gotera", options={"match": "any", "dates": True, "matched_terms": True})
        assert memory.calls[-1]["dates"] is True and memory.calls[-1]["matched_terms"] is True
        roof = next(h for h in res["groups"][0]["results"] if h["id"] == "hoard://kafka/document/roof")
        assert roof["matched_terms"] == ["gotera"] and roof["matched_words"] == ["gotera"]
        assert roof["dates"]["valid_from"].startswith("2026-12-06") and roof["dates"]["recorded_from"] and roof["date"] == roof["dates"]["valid_from"]
        res = search.search("factur", options={"match": "all", "prefix": True, "matched_terms": True}, limit=3)
        hit = res["groups"][0]["results"][0]
        assert hit["matched_terms"] == ["factur"] and hit["matched_words"] == ["factura"]             # the word of the text
        assert search.search("x", options={"dates": "yes"})["status"] == 400
        # the tool and GET take them like the other flags
        res = tools.call(hub, "hub_search", {"q": "gotera", "dates": "true", "matched_terms": True})
        assert res["groups"][0]["results"][0]["matched_words"] == ["gotera"] and "dates" in res["groups"][0]["results"][0]
    finally:
        stop_all(hub, fakes)


def test_an_older_memory_without_counts_or_dates_still_answers(tmp_path):
    def older(a):
        extra = [name for name in ("dates", "facets", "matched_terms") if name in a]
        if extra:
            raise ValueError("; ".join(f"{name}: Extra inputs are not permitted" for name in extra))
        return {"ok": True, "hits": [{"uri": "hoard://kafka/document/roof", "kind": "document", "title": "Carta", "by_app": "kafka"}],
                "total": 1, "has_more": False, "offset": 0}

    calls = []
    mopple = FakeApp("mopple", [{"name": "mopple_recall", "inputSchema": memory_schema(), "annotations": RO}],
                     {"mopple_recall": lambda a: (calls.append(dict(a)), older(a))[1]})
    hub = make_hub(tmp_path, [mopple])
    try:
        res = hub.facet("search").search("carta", options={"match": "any", "dates": True, "matched_terms": True}, facets=True)
        assert res["memory"] == "up" and [h["title"] for h in res["groups"][0]["results"]] == ["Carta"]
        assert len(calls) == 2 and calls[1] == {"query": "carta", "limit": 8, "match": "any"}        # once more, without them
        assert res["providers"]["mopple"]["unsupported"] == ["facets", "dates", "matched_terms"] and "update" in res["providers"]["mopple"]["hint"]
        assert res["facets"] == {"ok": False, "ms": res["facets"]["ms"], "error": "unsupported"}
        # the count alone keeps its paged answer when the counts are refused
        calls.clear()
        res = hub.facet("search").search("carta", limit=0, facets=True)
        assert calls[1] == {"query": "carta", "limit": 0, "offset": 0} and res["count_only"] and res["total"] == 1
    finally:
        hub.close()
        mopple.stop()


def test_a_hit_without_an_exact_place_offers_the_memorys_page(tmp_path):
    hub, memory, fakes = engine(tmp_path)
    try:
        res = hub.facet("search").search("marta gotera", options={"match": "any"}, passages=True)
        hits = {h["id"]: h for h in res["groups"][0]["results"]}
        marta = hits["hoard://people/person/7"]["open"]                    # People declares no pattern
        base = hub.get("mopple").url.rstrip("/")
        assert marta["exact"] is False and marta["memory_page"] == {
            "url": base + "/item?uri=hoard%3A%2F%2Fpeople%2Fperson%2F7", "app": "mopple", "app_name": "Mopple's Hoard", "state": "running"}
        assert "memory_page" not in hits["hoard://kafka/document/roof"]["open"]           # exact: nothing else is offered
    finally:
        stop_all(hub, fakes)


def test_substring_index_building_is_recognised(tmp_path):
    hub, memory, fakes = engine(tmp_path, FakeMemory(building=1, retry_after_s=3))   # one call: the page with its counts
    try:
        search = hub.facet("search")
        res = search.search("agente", options={"match": "substring"}, facets=True)
        assert res["ok"] and res["memory"] == "building" and res["retry_after_s"] == 3 and "facets" not in res
        assert res["providers"]["mopple"]["reason"] == "substring_index_building"
        assert not any(s["app"] == "mopple" for s in res["skipped"])
        res = search.search("agente", options={"match": "substring"})
        assert res["memory"] == "up" and {h["title"] for h in res["groups"][0]["results"]} == {"Andrés, el del taller multiagente", "Diseño multiagente"}
    finally:
        stop_all(hub, fakes)


def test_a_slow_memory_is_not_a_failed_one(tmp_path):
    def slow(args):
        time.sleep(1.2)
        return {"ok": True, "hits": []}
    memory = FakeApp("mopple", [{"name": "mopple_recall", "inputSchema": memory_schema(), "annotations": RO}], {"mopple_recall": slow})
    hub = make_hub(tmp_path, [memory])
    try:
        search = hub.facet("search")
        search.mopple_timeout_s = 0.4
        res = search.search("tejado", options={"match": "any"})
        assert res["ok"] and res["memory"] == "slow" and res["providers"]["mopple"]["retry_after_s"] >= 1
        search.mopple_timeout_s = 5.0
        assert search.search("tejado", options={"match": "any"})["memory"] == "up"
    finally:
        hub.close()
        memory.stop()


def test_at_most_four_searches_run_at_once_and_one_more_is_told_to_wait(tmp_path, monkeypatch):
    hub = make_hub(tmp_path, [])
    try:
        search = hub.facet("search")
        inside, most, go = [], [], threading.Event()

        def work(q, *a, **k):
            inside.append(q)
            most.append(len(inside))
            go.wait(10)
            inside.remove(q)
            return {"ok": True, "q": q}
        monkeypatch.setattr(search, "_search", work)
        done = []
        runs = [threading.Thread(target=lambda n=n: done.append(search.search(f"word {n}"))) for n in range(7)]
        for run in runs:
            run.start()
        deadline = time.monotonic() + 5
        while len(inside) < 4 and time.monotonic() < deadline:
            time.sleep(0.01)
        search.search_wait_s = 0.05
        refused = search.search("one more")
        assert (refused["ok"], refused["status"], refused["code"]) == (False, 503, "busy")
        go.set()
        for run in runs:
            run.join(10)
        assert max(most) == 4 and len(done) == 7 and all(r["ok"] for r in done)
        assert search.search("free again")["ok"] is True
    finally:
        hub.close()


def test_memory_down_and_older_memory_states(tmp_path):
    hub, memory, fakes = engine(tmp_path)
    try:
        fakes[0].stop()                                          # the memory goes away
        search = hub.facet("search")
        search.__dict__.pop("_running_cache", None)
        res = search.search("tejado", options={"match": "any"})
        assert res["ok"] and res["memory"] in ("down", "error") and not any(g.get("knowledge") for g in res["groups"])
    finally:
        hub.close()
        for f in fakes[1:]:
            f.stop()
    older = FakeApp("mopple", [{"name": "mopple_recall", "inputSchema": memory_schema(), "annotations": RO}],
                    {"mopple_recall": lambda a: (_ for _ in ()).throw(ValueError("match: Extra inputs are not permitted"))})
    hub = make_hub(tmp_path / "older", [older])
    try:
        res = hub.facet("search").search("tejado", options={"match": "all"})
        assert res["memory"] == "error" and res["providers"]["mopple"]["unsupported"] == ["match"]
        assert "update" in res["providers"]["mopple"]["hint"]
    finally:
        hub.close()
        older.stop()


def test_options_over_http_post_and_the_tool(tmp_path):
    hub, memory, fakes = engine(tmp_path)
    server = serve(hub)
    try:
        status, body = http(hub.config.url + "/api/search?q=factura%20agua&match=all&order=recent&limit=3&facets=1&kinds=document", headers=_auth(hub))
        assert status == 200 and body["total"] == 30 and len(body["groups"][0]["results"]) == 3 and body["facets"]["ok"]
        assert any(c.get("kinds") == ["document"] and c["limit"] == 3 for c in memory.calls)
        status, body = http(hub.config.url + "/api/search?q=factura&match=fuzzy", headers=_auth(hub))
        assert status == 400 and "match" in body["error"]
        status, body = http(hub.config.url + "/api/search", {"q": "factura agua", "match": "all", "prefix": True, "limit": 4,
                                                             "offset": 4, "scope": {"sphere": "personal"}}, _auth(hub))
        assert status == 200 and body["offset"] == 4 and body["sources"] == "memory"
        assert memory.calls[-1]["prefix"] is True and memory.calls[-1]["scope"] == {"sphere": "personal"}
        assert body["terms"]["prefixed"] == ["factura", "agua"]
        status, body = http(hub.config.url + "/api/search", {"q": "x", "limit": 900, "match": "any"}, _auth(hub))
        assert status == 400
        tool = next(t for t in SearchFacet.tools() if t["name"] == "hub_search")
        props = tool["inputSchema"]["properties"]
        assert {"match", "prefix", "with_title", "order", "order_by", "offset", "per_document", "kinds", "meta",
                "locator_prefix", "locator_prefix_not", "scope", "freshness", "facets"} <= set(props)
        assert props["match"]["enum"] == ["any", "all", "text", "phrase", "substring"] and props["limit"]["maximum"] == 500
        res = tools.call(hub, "hub_search", {"q": "gotera", "match": "phrase", "passages": True, "kinds": "document", "limit": 2})
        assert res["ok"] and res["groups"][0]["results"][0]["open"]["exact"] and memory.calls[-1]["granularity"] == "passage"
        assert tools.call(hub, "hub_search", {"q": "gotera", "order_by": "valid_from"})["ok"] is False
    finally:
        server.shutdown()
        stop_all(hub, fakes)


def test_search_phases_do_not_wait_for_other_apps(tmp_path, monkeypatch):
    import time

    hub, memory, fakes = engine(tmp_path)
    try:
        search = hub.facet("search")
        monkeypatch.setattr(hub, "snapshot", lambda: pytest.fail("a search phase must not refresh app health"))
        catalogue = hub.app_tools

        def delayed(app):
            time.sleep(1)
            return catalogue(app)

        monkeypatch.setattr(hub, "app_tools", delayed)
        search.call_timeout_s = 0.1
        first = tools.call(hub, "hub_search", {"q": "factura", "sources": "memory", "match": "text", "facets": True})
        assert first["total"] == 31 and first["facets"]["apps"][0]["count"] == 31
        assert first["took_ms"] < 700 and first["groups"][0]["knowledge"]
        assert "people" in {source["app"] for source in first["other_sources"]}
        assert len(memory.calls) == 1
        second = tools.call(hub, "hub_search", {"q": "factura", "sources": "apps", "apps": ["people"]})
        assert second["sources"] == "apps" and second["memory"] == "skipped"
        assert second["skipped"] == [{"app": "people", "reason": "catalogue timeout"}]
        assert second["took_ms"] < 700 and len(memory.calls) == 1
    finally:
        stop_all(hub, fakes)


def test_scope_modes_and_catalogue_over_http_and_mcp(tmp_path):
    import os
    import subprocess
    import sys

    catalog = [{"sphere": "personal", "count": 2}, {"sphere": "work", "project": "sample", "count": 1}]
    project_hit = {"uri": "hoard://notes/note/sample", "title": "Balsa de pruebas", "scope": catalog[1]}

    def recall(args):
        hits = [project_hit] if args.get("scope_mode") == "all" or args.get("scope") == {"sphere": "work", "project": "sample"} else []
        return {"hits": hits, "total": len(hits), "offset": 0, "has_more": False}

    fake = FakeApp("mopple", handlers={"mopple_scopes": lambda _: {"scopes": catalog}, "mopple_recall": recall})
    hub = make_hub(tmp_path, [fake])
    server = serve(hub)
    try:
        base = hub.config.url + "/api/search"
        status, response = http(base + "/scopes", headers=_auth(hub))
        assert status == 200 and response["scopes"] == catalog
        calls = [
            {"method": "initialize"},
            {"method": "tools/call", "params": {"name": "hub_search_scopes", "arguments": {}}},
            {"method": "tools/call", "params": {"name": "hub_search", "arguments": {"q": "balsa", "scope_mode": "all", "sources": "memory"}}},
        ]
        stdio = subprocess.run(
            [sys.executable, "-B", "-m", "hoard_link.hub.mcp"],
            env={**os.environ, "HOARD_HUB_URL": hub.config.url, "HOARD_HUB_AUTOSTART": "0",
                 "HOARD_HUB_TOKEN_FILE": os.path.join(hub.config.data_dir, "mcp-token")},
            input="\n".join(json.dumps({"jsonrpc": "2.0", "id": i, **call}) for i, call in enumerate(calls)),
            capture_output=True, encoding="utf-8", check=True, timeout=20,
        )
        initialization, mcp_catalog, mcp_search = [json.loads(line)["result"] for line in stdio.stdout.splitlines()]
        assert "tools" in initialization["capabilities"]
        assert json.loads(mcp_catalog["content"][0]["text"])["scopes"] == catalog
        assert json.loads(mcp_search["content"][0]["text"])["total"] == 1
        status, response = http(base, {"q": "balsa", "scope_mode": "all", "sources": "memory"}, _auth(hub))
        assert status == 200 and response["total"] == 1
        assert response["groups"][0]["results"][0]["scope"]["project"] == "sample"
        first = tools.call(hub, "hub_search", {"q": "balsa", "scope_mode": "project", "scope": {"sphere": "work", "project": "sample"}})
        assert first["total"] == 1 and fake.calls[-1]["arguments"]["scope_mode"] == "project"
        last = tools.call(hub, "hub_search", {"q": "balsa", "scope_mode": "sphere", "scope": "personal"})
        assert last["total"] == 0 and fake.calls[-1]["arguments"]["scope"] == {"sphere": "personal"}
        assert not tools.call(hub, "hub_search", {"q": "balsa", "scope_mode": "project", "scope": "personal"})["ok"]
    finally:
        server.shutdown()
        server.server_close()
        stop_all(hub, [fake])


def test_search_marks_old_memory_scope_fallback(tmp_path):
    def recall(args):
        if "scope_mode" in args:
            return 400, {"error": "extra field: scope_mode"}
        return {"hits": [{"uri": "hoard://notes/note/sample", "title": "Balsa"}], "total": 1}

    fake = FakeApp("mopple", handlers={"mopple_recall": recall})
    hub = make_hub(tmp_path, [fake])
    try:
        page = tools.call(hub, "hub_search", {"q": "balsa", "scope_mode": "all", "sources": "memory", "match": "text"})
        assert page["memory"] == "up" and page["total"] == 1
        assert page["providers"]["mopple"]["unsupported"] == ["scope_mode"]
        assert ["scope_mode" in call["arguments"] for call in fake.calls] == [True, False]
    finally:
        stop_all(hub, [fake])
