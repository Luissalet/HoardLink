"""The desk: projects and what goes in each, undo, what is off the page, the past of every thing and bringing one back."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from hoard_link.hub import tools

from ._hub_fakes import http, serve, ui_headers, wait_for
from .test_materials import READER, SLIDES, App, family  # noqa: F401 - the fixture

A, B = "hoard://reader/article/1", "hoard://reader/article/2"


def _desk(family, **more):  # noqa: F811
    add, new_hub = family
    reader = add("reader", READER)
    reader.put("article", "1", "Café", "Uno", **more)
    reader.put("article", "2", "Té", "Dos")
    hub = new_hub()
    hub.facet("materials").refresh("reader")
    desk = hub.facet("desk")
    assert wait_for(lambda: len(desk.at(datetime.now().strftime("%Y-%m-%d"))["things"]) == 2, 8)
    return reader, hub, desk


def test_projects_places_and_undo(family):  # noqa: F811
    _reader, hub, desk = _desk(family)
    made = tools.call(hub, "hub_desk_place", {"uris": [A], "title": "Cocina"})
    key = made["project"]
    assert made["desk"]["placements"] == {A: key} and [p["title"] for p in made["desk"]["projects"]] == ["Cocina"]
    assert tools.call(hub, "hub_desk_place", {"uris": [B], "title": "cocína"})["project"] == key          # the same name, one project
    named = tools.call(hub, "hub_desk_project", {"id": key, "title": "Reforma"})
    assert named["desk"]["projects"][0]["title"] == "Reforma" and named["desk"]["projects"][0]["aliases"] == ["Cocina"]
    gone = tools.call(hub, "hub_desk_project", {"id": key, "remove": True})
    assert gone["desk"]["projects"][0]["archived"] and set(gone["desk"]["placements"].values()) == {None}
    assert tools.call(hub, "hub_desk_undo", {"undo": gone["undo"]})["desk"]["placements"] == {A: key, B: key}
    assert tools.call(hub, "hub_desk_undo", {"undo": named["undo"]})["desk"]["projects"][0]["title"] == "Cocina"
    assert not desk.undo({"undo": named["undo"]})["ok"] and not desk.place({"uris": []})["ok"] and not desk.place({"uris": [A], "project": "no"})["ok"]


def test_order_and_hidden_things(family):  # noqa: F811
    _reader, _hub, desk = _desk(family)
    one, two = desk.project({"title": "Uno"})["project"], desk.project({"title": "Dos"})["project"]
    moved = desk.order({"projects": [two, one]})
    assert [p["id"] for p in moved["desk"]["projects"]] == [two, one]
    desk.undo({"undo": moved["undo"]})
    assert [p["id"] for p in desk.desk()["projects"]] == [one, two]
    off = desk.hide({"uris": [A], "kinds": ["reader/article", "../x"]})
    assert off["desk"]["hidden"] == [A] and off["desk"]["quiet"] == ["reader/article"]
    desk.undo({"undo": off["undo"]})
    assert desk.desk()["hidden"] == [] and desk.desk()["quiet"] == []


def test_the_past_keeps_each_state_and_what_is_gone(family):  # noqa: F811
    old = (datetime.now().astimezone() - timedelta(days=3)).replace(hour=12)
    reader, hub, desk = _desk(family, updated=old.isoformat())
    reader.put("article", "1", "Café con leche", "Uno y más", updated=(old + timedelta(days=2)).isoformat())
    del reader.things[("article", "2")]
    hub.facet("materials").refresh("reader")
    assert wait_for(lambda: len(desk.versions(A)["versions"]) == 2, 8)
    before = {t["uri"]: t for t in tools.call(hub, "hub_desk", {"day": old.strftime("%Y-%m-%d")})["things"]}
    assert before[A]["title"] == "Café" and before[A]["now"] == "changed" and before[A]["copy"] is None
    today = {t["uri"]: t for t in desk.at(datetime.now().strftime("%Y-%m-%d"))["things"]}
    assert today[A]["title"] == "Café con leche" and today[A]["now"] == "same"
    days = {d["day"]: d for d in desk.timeline(5)["days"]}
    assert days[old.strftime("%Y-%m-%d")]["n"] == 1 and days[old.strftime("%Y-%m-%d")]["hours"][12] == 1
    assert not desk.at("ayer")["ok"] and not desk.timeline(5, "x")["ok"]
    assert [v["title"] for v in tools.call(hub, "hub_desk_versions", {"uri": A})["versions"]] == ["Café con leche", "Café"]


def test_a_thing_comes_back_apart_and_never_over_the_present(family, tmp_path, monkeypatch):  # noqa: F811
    old = (datetime.now().astimezone() - timedelta(days=3)).replace(hour=12)
    reader, hub, desk = _desk(family, updated=old.isoformat())
    day = old.strftime("%Y-%m-%d")
    assert "copia" in desk.recover({"uri": A, "day": day})["error"]["es"]                  # no backup of that day
    past = App("reader", tmp_path / "past", READER)
    past.put("article", "1", "Café", "Lo que decía entonces")
    monkeypatch.setattr(desk, "_snapshots", lambda: [{"id": "s1", "ts": old.timestamp() + 3600, "usable_apps": ["reader"]}])
    monkeypatch.setattr("hoard_link.hub.desk.isolated_apps._headless_launcher", lambda app: "hoard")
    opened = []

    def copy(app, kind, snapshot, job):
        opened.append((app.id, snapshot))
        return SimpleNamespace(url=f"http://127.0.0.1:{past.port}", token_file=str(tmp_path / "past" / "data" / "mcp-token"))
    monkeypatch.setattr(desk, "_open_copy", copy)
    try:
        for name in ("Café.md", "Café (2).md"):
            got = tools.call(hub, "hub_desk_recover", {"uri": A, "day": day, "wait_s": 10})
            assert got["state"] == "done", got
            assert got["result"]["name"] == name and Path(got["result"]["path"]).read_text(encoding="utf-8") == "Lo que decía entonces"
        assert opened == [("reader", "s1")] * 2 and reader.things[("article", "1")]["body"] == "Uno" and not reader.calls
        assert not desk.recover({"uri": A, "day": (old - timedelta(days=9)).strftime("%Y-%m-%d")})["ok"]
        proposed = tools.call(hub, "hub_desk_recover", {"uri": A, "day": day, "as": "proposal", "wait_s": 10})
        assert proposed["state"] == "failed" and "proponer" in proposed["error"]["es"]       # this app keeps no proposals
    finally:
        past.down()


def test_the_page_reads_and_writes_through_the_same_routes(family):  # noqa: F811
    _reader, hub, _desk_ = _desk(family)
    server = serve(hub)
    try:
        base, headers = hub.config.url, ui_headers(hub)
        status, made = http(base + "/api/desk/place", {"uris": [A], "title": "Cocina"}, headers)
        assert status == 200 and made["ok"]
        assert http(base + "/api/desk", None, headers)[1]["placements"] == {A: made["project"]}
        assert http(base + "/api/desk/undo", {"undo": made["undo"]}, headers)[1]["desk"]["projects"] == []
        seen = http(base + "/api/desk/versions?uri=" + A, None, headers)[1]
        assert seen["can_title"] is False and seen["versions"][0]["current"]
        status, no = http(base + "/api/desk/title", {"uri": A, "title": "Otro"}, headers)
        assert not no["ok"] and http(base + "/api/desk/recover?id=x", None, headers)[1]["ok"] is False
    finally:
        server.shutdown()
        server.server_close()
