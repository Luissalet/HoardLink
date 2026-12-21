"""The Hub's own spaces own their addresses: an Ágora thread opens at its thread, an agents' note at the memory's page,
and a copied link to a memory item filed in a work project opens the same page as from a search result."""
from types import SimpleNamespace

from hoard_link.hub.open_uri import OpenUriFacet, resolve, space_entries

HUB = "http://127.0.0.1:8810"
MEMORY = {"id": "mopple", "name": "Mopple's Hoard", "url": "http://127.0.0.1:5260", "state": "running", "family": {}}


def _apps(*extra):
    return [MEMORY, *extra, *space_entries(HUB, [MEMORY["id"], *(a["id"] for a in extra)])]


def test_an_agora_thread_decision_opens_its_thread_in_the_hub():
    res = resolve("hoard://agora/decision/thread-3846", None, _apps())
    assert res["ok"] and res["exact"] and res["app"] == "agora" and res["action"] == "open"
    assert res["url"] == HUB + "/#agora-3846" and res["app_name"] == "Ágora"
    assert resolve("hoard://agora/thread/12", None, _apps())["url"] == HUB + "/#agora-12"


def test_a_production_decision_opens_the_memory_page_and_the_agora_without_memory():
    res = resolve("hoard://agora/decision/production-47", None, _apps())
    assert res["ok"] and res["exact"] and res["reason"] == "memory_page" and res["space"] == "agora"
    assert res["url"] == MEMORY["url"] + "/item?uri=hoard%3A%2F%2Fagora%2Fdecision%2Fproduction-47"
    down = resolve("hoard://agora/decision/production-47", None, [{**MEMORY, "state": "down"}, *space_entries(HUB)])
    assert down["ok"] and not down["exact"] and down["reason"] == "no_match" and down["url"] == HUB + "/#hub/agora"


def test_an_agents_note_opens_the_memory_page_and_the_agora_without_memory():
    uri = "hoard://agents/note/" + "c3" * 32
    res = resolve(uri, None, _apps())
    assert res["ok"] and res["exact"] and res["reason"] == "memory_page" and res["app"] == "mopple"
    assert res["url"].startswith(MEMORY["url"] + "/item?uri=hoard%3A%2F%2Fagents%2Fnote%2F") and res["space"] == "agents"
    down = resolve(uri, None, [{**MEMORY, "state": "down"}, *space_entries(HUB)])
    assert down["ok"] and down["app"] == "agents" and down["url"] == HUB + "/#hub/agora" and not down["exact"]


def test_a_real_app_with_the_name_keeps_its_addresses():
    app = {"id": "agora", "name": "Agora app", "url": "http://127.0.0.1:6000", "state": "running", "family": {}}
    assert [a["id"] for a in space_entries(HUB, ["agora"])] == ["agents"]
    assert resolve("hoard://agora/decision/thread-1", None, _apps(app))["url"] == "http://127.0.0.1:6000/"
    assert space_entries("") == []


class _Hub:
    """A Hub whose central memory files the item under a work project: found only when every scope is asked."""

    def __init__(self):
        self.calls = []
        self.apps = []
        self.config = SimpleNamespace(url=HUB)

    def snapshot(self):
        return {"apps": [MEMORY]}

    def get(self, app_id):
        return None

    def call_app(self, app, tool, args, caller=None, timeout=None):
        self.calls.append((tool, dict(args)))
        uri = args["uris"][0]
        found = args.get("scope_mode") == "all"
        items = [{"uri": uri, "title": "A decision", "kind": "decision"}] if found else []
        return {"ok": True, "result": {"ok": True, "items": items, "missing": [] if found else [uri]}}


def test_a_copied_link_to_a_scoped_memory_item_opens_like_a_search_result():
    hub = _Hub()
    facet = OpenUriFacet(hub)
    uri = "hoard://writers/note/77"                                   # no app, no space: only the memory knows it
    res = facet.resolve(uri)
    assert res["ok"] and res["exact"] and res["reason"] == "memory_page" and res["app"] == "mopple"
    assert hub.calls[0] == ("mopple_get", {"uris": [uri], "scope_mode": "all"})
    assert facet.describe(uri)["known"] is True and facet.describe(uri)["title"] == "A decision"
    # the same item from a result (memory_hit) opens the same page
    assert resolve(uri, None, facet._apps(), memory_hit=True)["url"] == res["url"]
    # an address nobody has is still unknown
    assert OpenUriFacet(_HubEmpty()).resolve("hoard://nobody/x/1")["code"] == "unknown_app"


class _HubSilent(_Hub):
    def call_app(self, app, tool, args, caller=None, timeout=None):
        return {"ok": False, "error": "timed out"}


def test_a_note_nobody_has_says_so_and_a_slow_memory_does_not():
    gone = "hoard://agents/note/" + "0" * 64
    res = OpenUriFacet(_HubEmpty()).resolve(gone)
    assert (res["ok"], res["status"], res["code"], res["uri_app"]) == (False, 404, "not_found", "agents")
    assert res["note"]["es"] == "No existe nada con esa dirección." and "url" not in res
    assert OpenUriFacet(_HubEmpty()).open(gone)["code"] == "not_found"        # and nothing opens in its place
    assert OpenUriFacet(_HubSilent()).resolve(gone)["reason"] == "memory_page"


def test_threads_and_tasks_open_in_their_own_space_and_missing_ones_say_so(tmp_path):
    from hoard_link.hub.agora import Agora
    agora = Agora(tmp_path / "agora.db")
    try:
        hub = _HubEmpty()
        hub._facets_by_id = {"agora": SimpleNamespace(agora=agora)}
        facet = OpenUriFacet(hub)
        space = agora.space_create({"agent": "builder", "title": "Second"})["space"]["id"]
        here = agora.task_add({"agent": "builder", "title": "One"})["task"]
        there = agora.task_add({"agent": "builder", "title": "Two", "space_id": space})["task"]
        for uri in (f"hoard://agora/task/{here['id']}", f"hoard://agora/thread/{here['thread_id']}",
                    f"hoard://agora/thread-{here['thread_id']}", f"hoard://agora/decision/thread-{here['thread_id']}"):
            res = facet.resolve(uri)
            assert res["exact"] and res["uri"] == uri and res["url"] == f"{HUB}/#agora-{here['thread_id']}", uri
        assert facet.resolve(f"hoard://agora/task/{there['id']}")["url"] == f"{HUB}/?space_id={space}#agora-{there['thread_id']}"
        assert facet.resolve(f"hoard://agora/thread/{there['thread_id']}")["url"] == f"{HUB}/?space_id={space}#agora-{there['thread_id']}"
        for uri in ("hoard://agora/task/99999", "hoard://agora/thread/99999", "hoard://agora/decision/thread-99999",
                    "hoard://agora/lesson/never-written"):
            assert facet.resolve(uri)["code"] == "not_found", uri
    finally:
        agora.close()


class _HubEmpty(_Hub):
    def call_app(self, app, tool, args, caller=None, timeout=None):
        return {"ok": True, "result": {"ok": True, "items": [], "missing": args["uris"]}}


def test_the_facet_adds_both_spaces_after_the_apps():
    facet = OpenUriFacet(_Hub())
    assert [a["id"] for a in facet._apps()] == ["mopple", "agora", "agents"]
    assert facet.resolve("hoard://agora/decision/thread-5")["url"] == HUB + "/#agora-5"
