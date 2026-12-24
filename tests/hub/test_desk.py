"""The desk: projects and what goes in each, undo, what is off the page, the past of every thing and bringing one back."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from hoard_link.hub import tools
from hoard_link.hub.desk_ideas import groups

from ._hub_fakes import http, serve, ui_headers, wait_for
from .test_materials import READER, SLIDES, App, family  # noqa: F401 - the fixture

A, B = "hoard://reader/article/1", "hoard://reader/article/2"


def _desk(family, **more):  # noqa: F811
    add, new_hub = family
    reader = add("reader", READER)
    reader.put("article", "1", "Café", "Uno", **more)
    reader.put("article", "2", "Té", "Dos", updated=(datetime.now().astimezone() - timedelta(days=9)).isoformat())      # a day no test looks at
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


def test_a_list_with_other_things_in_it_takes_the_addresses(family):  # noqa: F811
    desk = _desk(family)[2]
    assert desk._uris([1, None, {"a": 1}, "x", "hoard://a/b/c", "hoard://a/b/c"]) == ["hoard://a/b/c"]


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


def test_changes_between_two_moments(family):  # noqa: F811
    old = (datetime.now().astimezone() - timedelta(days=3)).replace(hour=12)
    reader, hub, desk = _desk(family, updated=old.isoformat())
    reader.put("article", "1", "Café con leche", "Uno y más", updated=(old + timedelta(days=2)).isoformat())
    hub.facet("materials").refresh("reader")
    assert wait_for(lambda: len(desk.changes(0, 2e12)["changes"]) == 3, 8)
    first, last = old.timestamp() - 60, (old + timedelta(days=2)).timestamp() + 60
    assert [(c["uri"], c["title"], c["new"]) for c in desk.changes(first, last)["changes"] if c["uri"] == A] == [(A, "Café", True), (A, "Café con leche", False)]
    assert [c["title"] for c in desk.changes(last - 120, last)["changes"]] == ["Café con leche"] and len(desk.changes(0, 2e12, limit=1)["changes"]) == 1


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
        brief = http(base + "/api/apps?brief=1", None, headers)[1]                # the status bar: how many run, and where Faustus is
        assert set(brief) == {"ok", "status_stale", "apps", "faustus", "placement"} and set(brief["placement"]) == {"location", "node", "moving"}
        assert all(set(app) <= {"id", "state", "asleep"} for app in brief["apps"])
        listing = server.directory.list()
        inside = {"id": "inside", "state": "running", "family": {"absorbed_by": {"id": "reader", "module": "inside"}}}
        apart = {"id": "apart", "state": "running", "family": {"absorbed_by": {"id": "reader", "standalone": True}}}
        server.directory.list = lambda: {**listing, "apps": [*listing["apps"], inside, apart]}
        with_hosted = http(base + "/api/apps?brief=1", None, headers)[1]["apps"]          # the bar counts what Applications counts
        assert [a["id"] for a in with_hosted] == [*(a["id"] for a in brief["apps"]), "apart"]
        seen = http(base + "/api/desk/versions?uri=" + A, None, headers)[1]
        assert seen["can_title"] is False and seen["versions"][0]["current"]
        status, no = http(base + "/api/desk/title", {"uri": A, "title": "Otro"}, headers)
        assert not no["ok"] and http(base + "/api/desk/recover?id=x", None, headers)[1]["ok"] is False
    finally:
        server.shutdown()
        server.server_close()


def _row(uri, title, type_="document", day=100, **more):
    app, kind = uri.split("/")[2:4]
    return {"uri": uri, "app": app, "kind": kind, "type": type_, "title": title, "day": day, **more}


def test_loose_things_that_go_together_are_one_idea():
    rows = [_row("hoard://writer/chapter/1", "La lámpara del Faro Mayor", "text"), _row("hoard://daguerre/photo/1", "Faro Mayor al amanecer", "image", 104),
            _row("hoard://links/link/1", "Historia del faro mayor de Santander", "page", 98), _row("hoard://cicero/deck/1", "Presentación", "deck", 105, made_from={"uri": "hoard://writer/chapter/1"}),
            _row("hoard://daguerre/photo/9", "Faro Mayor, hace años", "image", 1),                       # another year: not of these weeks
            _row("hoard://ledger/tx/1", "Faro Mayor, cafetería", "expense"), _row("hoard://links/link/2", "Lista de la compra", "page"),
            _row("hoard://atlas/file/1", "Norte Logística, ventas", "table"), _row("hoard://links/link/3", "Precios de Norte Logística", "page")]
    found = groups(rows, [{"id": "p1", "title": "Norte Logística"}], day_of=lambda r: r["day"])
    more, new = [next(i for i in found if bool(i["project"]) is flag) for flag in (True, False)]
    assert more["project"] == "p1" and set(more["uris"]) == {"hoard://atlas/file/1", "hoard://links/link/3"}
    assert new["title"].startswith("Faro") and {"hoard://writer/chapter/1", "hoard://daguerre/photo/1", "hoard://cicero/deck/1"} <= set(new["uris"])
    assert not {"hoard://daguerre/photo/9", "hoard://ledger/tx/1"} & set(new["uris"])
    assert new["id"] not in [i["id"] for i in groups(rows, refused=[new["id"]], day_of=lambda r: r["day"])]
    assert groups([_row(f"hoard://a/n/{i}", f"Foto {i}", "image") for i in range(30)]) == []


def test_an_idea_is_taken_or_refused_and_undone(family):  # noqa: F811
    add, new_hub = family
    reader = add("reader", READER)
    for i, title in enumerate(["Reforma de la cocina", "Azulejos para la reforma", "Presupuesto de la reforma", "Encimera y reforma"]):
        reader.put("article", str(i), title, "x")
    hub = new_hub()
    hub.facet("materials").refresh("reader")
    desk = hub.facet("desk")
    one = tools.call(hub, "hub_desk_ideas", {})["ideas"][0]
    assert len(one["uris"]) == 4 and one["title"] == "Reforma"
    no = tools.call(hub, "hub_desk_ideas", {"id": one["id"], "accept": False})
    assert desk.ideas()["ideas"] == [] and desk.undo({"undo": no["undo"]})["ok"]
    assert [i["id"] for i in desk.ideas(True)["ideas"]] == [one["id"]]
    yes = tools.call(hub, "hub_desk_ideas", {"id": one["id"], "accept": True, "title": "Cocina"})
    assert set(yes["desk"]["placements"].values()) == {yes["project"]} and yes["desk"]["projects"][0]["title"] == "Cocina"
    assert desk.ideas()["ideas"] == []


def test_a_dated_item_is_settled_in_its_app_or_on_the_desk(family, monkeypatch):  # noqa: F811
    add, new_hub = family
    done = []
    add("homehoard", READER, {"maintenance_done": lambda a: done.append(a) or {"ok": True}, "maintenance_update": lambda a: done.append(a) or {"ok": True},
                              "maintenance_undo": lambda a: done.append(a) or {"ok": True}})
    hub = new_hub()
    desk = hub.facet("desk")
    first = tools.call(hub, "hub_desk_due", {"id": "homehoard:maintenance:7", "action": "done"})
    assert first["in_app"] and first["can_undo"] and done == [{"task": "7"}] and not desk.settled({"id": "homehoard:maintenance:7"})
    desk.due({"id": "homehoard:maintenance:7", "action": "undo", "of": "done"})
    desk.due({"id": "homehoard:maintenance:7", "action": "tomorrow", "start": "2026-12-01"})
    desk.due({"id": "homehoard:maintenance:7", "action": "undo", "of": "tomorrow", "start": "2026-12-01"})
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    assert done[1:] == [{"task": "7"}, {"task": "7", "next_due": tomorrow}, {"task": "7", "next_due": "2026-12-01"}]
    other = desk.due({"id": "people:followup:3:2026", "action": "tomorrow"})                    # nobody takes it: the desk remembers
    assert not other["in_app"] and desk.settled({"id": "people:followup:3:2026"}) and not desk.settled({"id": "people:followup:3:2026"}, tomorrow)
    desk.due({"id": "people:followup:3:2026", "action": "undo"})
    assert not desk.settled({"id": "people:followup:3:2026"}) and not desk.due({"id": "x", "action": "done"})["ok"]
    today = hub.facet("today")
    item = {"id": "people:followup:3:2026", "title": "x", "start": datetime.now().strftime("%Y-%m-%d"), "all_day": True, "kind": "followup"}
    assert len(today._buckets([item])["today"]) == 1
    desk.due({"id": item["id"], "action": "done"})
    assert today._buckets([item])["today"] == []


def test_the_first_page_is_drawn_once_per_revision(family, tmp_path, monkeypatch):  # noqa: F811
    _reader, hub, desk = _desk(family)
    drawn, pdf = [], tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(hub.facet("materials"), "take", lambda uri, wanted: {"ok": wanted == "document/pdf" and uri == A, "path": str(pdf)})

    def draw(path, out, pythons):
        drawn.append(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"\xff\xd8jpg")
        return {"width": 900, "height": 1270, "pages": 3}
    monkeypatch.setattr("hoard_link.hub.desk.first_page.draw", draw)
    got = desk.look(A)
    assert got["ok"] and got["pages"] == 3 and desk.look(A)["image"] == got["image"] and drawn == [str(pdf)]
    assert desk.page(got["image"].split("key=")[1]).body == b"\xff\xd8jpg" and not desk.page("../x")["ok"]
    assert desk.look(B) == {"ok": True, "image": None} and not desk.look("hoard://reader/article/99")["ok"]


def test_one_word_of_a_project_in_one_app_is_a_coincidence():
    rows = [_row(f"hoard://daguerre/photo/{i}", t, "image") for i, t in enumerate(["Cresta norte", "Ladera norte al sol", "Viento del norte"])]
    project = [{"id": "p1", "title": "Norte Logística"}]
    assert not [g for g in groups(rows, project) if g["project"]]
    assert [g["project"] for g in groups([*rows, _row("hoard://links/link/3", "Rutas del norte", "page")], project)] == ["p1"]
