"""hub_handoff_actions: the receivers a selection can go to, from the apps' x-family.handoffs."""
from hoard_link.hub.open_uri import OpenUriFacet, handoff_actions


def _app(app_id, handoffs, state="running", **family):
    return {"id": app_id, "name": app_id.title(), "url": "http://127.0.0.1:1", "state": state,
            "family": {"handoffs": handoffs, **family}}


APPS = [
    _app("gamerhoard", [{"v": 1, "tool": "agenda_apply_change", "accepts": ["people/reminder"], "result_kind": "gamerhoard/plan"},
                        {"v": 1, "tool": "attach_game_replay", "accepts": ["silver/battle"], "result_kind": "gamerhoard/session"}]),
    _app("hermes", [{"v": 1, "tool": "agenda_apply_change", "accepts": ["reminder"], "result_kind": "hermes/shipment"}], state="down"),
    _app("homehoard", [{"v": 1, "tool": "reserve_inventory", "accepts": ["dantzig/plan"], "result_kind": "homehoard/collection"}]),
    _app("kafka", None),
]


def test_receivers_by_app_and_kind_and_by_bare_kind():
    res = handoff_actions(["hoard://people/reminder/7", {"uri": "hoard://silver/battle/3#turn:2"}], APPS)
    assert res["ok"] and res["selection"] == ["hoard://people/reminder/7", "hoard://silver/battle/3"]
    got = [(a["app"], a["tool"], a["items"]) for a in res["actions"]]
    assert got == [("gamerhoard", "agenda_apply_change", ["hoard://people/reminder/7"]),
                   ("gamerhoard", "attach_game_replay", ["hoard://silver/battle/3"]),
                   ("hermes", "agenda_apply_change", ["hoard://people/reminder/7"])]   # stopped receivers last
    assert res["actions"][0]["result_kind"] == "gamerhoard/plan" and res["actions"][-1]["state"] == "down"


def test_nothing_accepts_and_bad_selections():
    assert handoff_actions(["hoard://kafka/document/1"], APPS) == {"ok": True, "selection": ["hoard://kafka/document/1"],
                                                                   "actions": []}
    assert handoff_actions(["not a uri"], APPS)["code"] == "bad_selection"


def test_check_reads_the_live_catalogue():
    class Hub:
        apps = []
        def snapshot(self):
            return {"apps": APPS}
        def app_tools(self, app_id):
            return {"ok": True, "tools": [{"name": "attach_game_replay", "inputSchema": {"type": "object"}}]}
    facet = OpenUriFacet.__new__(OpenUriFacet)
    facet.hub = Hub()
    res = facet.handoffs(["hoard://silver/battle/3", "hoard://people/reminder/7"], check=True)
    by_tool = {(a["app"], a["tool"]): a for a in res["actions"]}
    assert by_tool[("gamerhoard", "attach_game_replay")]["available"] is True
    assert by_tool[("gamerhoard", "attach_game_replay")]["input_schema"] == {"type": "object"}
    assert by_tool[("gamerhoard", "agenda_apply_change")]["available"] is False
    assert by_tool[("hermes", "agenda_apply_change")]["available"] is None     # not running: not asked
