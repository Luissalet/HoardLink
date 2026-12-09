"""Global search: tool selection, result normalisation over many shapes, the parallel fan-out against fake
apps, the hub's own stores, ordering, timeouts and the HTTP/tool surface."""

from __future__ import annotations

import json

import pytest

from hoard_link.hub import tools
from hoard_link.hub.search import SearchFacet, drop_known, find_list, mopple_hits, normalise, normalise_item, pick_search_tools

from ._hub_fakes import FakeApp, RecordingNotify, http, make_hub, serve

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
    assert len(g["hypatia"]["results"]) == 2                       # capped to the limit even when the app ignores it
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
        status, body = http(hub.config.url + "/api/search?q=gift&apps=notes,links&limit=1")
        assert status == 200 and body["ok"] and {g["app"] for g in body["groups"]} == {"notes", "links"}
        assert len(next(g for g in body["groups"] if g["app"] == "notes")["results"]) == 1
        status, body = http(hub.config.url + "/api/search")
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
    assert {p["name"] for p in pick_search_tools(tools)} == {"find_people", "shipments_list", "doc_search"}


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
        res = search.search("shop", apps=["notes", "links"])                              # several: filtered on the way back
        assert "source_app" not in mopple.calls[-1]["arguments"]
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
    groups = [{"app": "a", "results": [{"ref": "hoard://a/x/1"}, {"ref": "hoard://a/x/2"}, {"id": "1"}]},
              {"app": "mail", "own": True, "results": [{"ref": "hoard://a/x/1"}]}]
    assert drop_known(groups, known) == 1 and len(groups[0]["results"]) == 2 and len(groups[1]["results"]) == 1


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
        assert set(groups_by_app(res)["mopple"]["results"][0]) == {"title", "snippet", "id", "url", "app", "kind", "ref"}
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
        status, body = http(hub.config.url + "/api/search?q=shop&passages=1")
        assert status == 200 and body["passages"] is True
        assert body["groups"][0]["results"][0]["locator"] == "p2"
        assert mopple.calls[-1]["arguments"]["granularity"] == "passage"
        status, body = http(hub.config.url + "/api/search?q=shop&passages=0")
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
