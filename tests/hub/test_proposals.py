"""The Hub joins the proposals of every app, also of stopped ones, decides through the app and relays «as a proposal»."""

from __future__ import annotations

import time
import urllib.request
from pathlib import Path

import pytest

from hoard_link import fam_proposals as fp

from ._hub_fakes import FakeApp, http, make_hub, serve, ui_headers, wait_for


def store(hub, app_id, docs, **more):
    """The real store of an app, in its data folder."""
    p = fp.Proposals(hub.get(app_id).data_dir, app=app_id, emit=lambda t, d: None, **more)
    p.kind("note", load=lambda _c, i: docs.get(i), apply=lambda _c, ref, v: docs[ref.id].update({ref.path: v}))
    return p


@pytest.fixture
def family(tmp_path):
    docs = {"1": {"title": "Lista", "text": "Uno"}}
    live = FakeApp("notes", tools=[{"name": n, "annotations": {"readOnlyHint": n.endswith("get")}} for n in ("proposal_open", "proposal_list", "note_set", "note_get")])
    old = FakeApp("old", tools=[{"name": "note_set", "annotations": {}}, {"name": "note_get", "annotations": {"readOnlyHint": True}}],
                  handlers={"note_set": lambda a: {"done": a}, "note_get": lambda a: {"seen": a}})
    hub = make_hub(tmp_path, [live, old], extra_apps=["asleep"])
    p = store(hub, "notes", docs)
    live.handlers.update({name: (lambda a, n=name: p.call_tool(n, a)) for name in fp.COMMON_TOOLS})
    live.handlers.update({"note_set": lambda a: {"got": a}, "note_get": lambda a: {"got": a}})
    asleep = store(hub, "asleep", {"9": {"title": "Dormida"}})
    server = serve(hub)
    yield hub, docs, p, asleep, live
    server.shutdown()
    hub.close()
    p.close()
    asleep.close()
    live.stop()
    old.stop()


def test_every_app_in_one_list_and_a_decision_from_the_page(family):
    hub, docs, p, asleep, _live = family
    one = p.open("hoard://notes/note/1", "Mejora la lista", agent="faustus", changes=[{"path": "title", "after": "Compra"}, {"path": "text", "after": "Dos"}])["id"]
    two = asleep.open("hoard://asleep/note/9", "Otra", changes=[{"path": "title", "after": "Despierta"}])["id"]
    assert hub.facet("proposals").list({})["proposals"] == []                       # still being written
    p.ready(one, "Cambio el título")
    time.sleep(0.01)
    asleep.ready(two)
    asleep.close()
    url, page = hub.config.url, ui_headers(hub)
    assert http(url + "/api/proposals")[0] == 401
    status, got = http(url + "/api/proposals", headers=page)
    assert status == 200 and got["counts"] == {"proposals": 2, "pending": 3}
    assert [(r["app"], r["app_state"], r["counts"]["pending"]) for r in got["proposals"]] == [("asleep", "stopped", 1), ("notes", "running", 2)]
    assert got["proposals"][1]["open"] == f"hoard://notes/note/1#proposal:{one}" and got["proposals"][1]["app_name"] == "Notes"
    assert http(url + "/api/proposals/count", headers=page)[1] == {"ok": True, "proposals": 2, "pending": 3, "by_app": {"asleep": 1, "notes": 1}}
    left = http(url + f"/api/proposals/asleep/{two}", headers=page)[1]
    assert left["checked"] is False and left["changes"][0]["after"] == "Despierta"
    docs["1"]["text"] = "Editada"
    seen = http(url + f"/api/proposals/notes/{one}", headers=page)[1]
    assert [c["status"] for c in seen["changes"]] == ["pending", "stale"]                # its app checked it
    status, out = http(url + f"/api/proposals/notes/{one}/decide", {"keep": [1], "discard": [2]}, page)
    assert status == 200 and out["kept"] == [f"{one}-1"] and docs["1"]["title"] == "Compra"
    assert _live.calls[-1]["agent"] == "person"
    assert http(url + "/api/proposals/count", headers=page)[1]["proposals"] == 1
    http(url + f"/api/proposals/notes/{one}/undo", {}, page)
    assert docs["1"]["title"] == "Lista"
    assert http(url + "/api/proposals/notes/zz", headers=page)[0] == 404
    own = http(url + "/api/proposals/notes?uri=hoard://notes/note/1", headers=page)[1]      # what <hoard-proposal> asks
    assert own["proposals"][0]["id"] == one


def test_only_some_of_a_change_and_the_files_proposed(family):
    hub, docs, p, asleep, _live = family
    docs["1"]["meta"] = {"a": 1, "b": 1}
    pid = p.open("hoard://notes/note/1", "Dos datos", changes=[{"path": "meta", "after": {"a": 2, "b": 2}, "split": False}])["id"]
    p.ready(pid)
    url, page = hub.config.url + "/api/proposals/notes", ui_headers(hub)
    status, made = http(f"{url}/{pid}/changes", {"changes": [{"path": "meta", "after": {"a": 2, "b": 1}, "split": False}]}, page)      # what was chosen inside it
    assert status == 200 and made["proposal"]["counts"]["total"] == 1                                    # in the place of the first one
    assert http(f"{url}/{pid}/decide", {"keep": [made["changes"][0]["id"]]}, page)[0] == 200 and docs["1"]["meta"] == {"a": 2, "b": 1}
    file = asleep.add_blob(b"\x89PNG", name="p.png", mime="image/png")
    got = urllib.request.urlopen(urllib.request.Request(hub.config.url + f"/api/proposals/asleep/blob/{file['$blob']}?mime=image/png", headers=page))
    assert got.read() == b"\x89PNG" and got.headers["Content-Type"] == "image/png"                        # its app is stopped
    for wrong in (f"/api/proposals/asleep/blob/{'0' * 64}", "/api/proposals/asleep/blob/..%2Fproposals.db", f"/api/proposals/nadie/blob/{file['$blob']}"):
        assert http(hub.config.url + wrong, headers=page)[0] == 404
    assert http(hub.config.url + f"/api/proposals/asleep/blob/{file['$blob']}")[0] == 401


def test_an_app_that_keeps_its_record_beside_its_data(family):
    hub, _docs, _p, asleep, _live = family
    app = hub.get("asleep")                                    # Writer: its data are its backups, one folder further in
    app.data_dir, app.family = str(Path(app.data_dir) / "backups"), {**app.family, "record_dir": ".."}
    pid = asleep.open("hoard://asleep/note/9", "Otra", changes=[{"path": "title", "after": "Despierta"}])["id"]
    asleep.ready(pid)
    file = asleep.add_blob(b"\x89PNG", name="p.png", mime="image/png")
    page = ui_headers(hub)
    assert [r["id"] for r in http(hub.config.url + "/api/proposals", headers=page)[1]["proposals"]] == [pid]
    assert http(hub.config.url + f"/api/proposals/asleep/{pid}", headers=page)[1]["changes"][0]["after"] == "Despierta"
    got = urllib.request.urlopen(urllib.request.Request(hub.config.url + f"/api/proposals/asleep/blob/{file['$blob']}?mime=image/png", headers=page))
    assert got.read() == b"\x89PNG"


def test_the_tools(family):
    from hoard_link.hub import facets, tools

    hub, docs, p, _asleep, _live = family
    pid = p.open("hoard://notes/note/1", "x", changes=[{"path": "title", "after": "Compra"}])["id"]
    p.ready(pid)
    names = {t["name"] for t in facets.catalogue()}
    assert {"hub_proposals", "hub_proposal_get", "hub_proposal_decide", "hub_proposal_undo"} <= names
    assert tools.call(hub, "hub_proposals", {"app": "notes"})["counts"]["pending"] == 1
    assert tools.call(hub, "hub_proposal_get", {"proposal": pid})["changes"][0]["after"] == "Compra"
    assert tools.call(hub, "hub_proposal_decide", {"proposal": pid, "keep": "all"})["kept"] == [f"{pid}-1"] and docs["1"]["title"] == "Compra"
    assert tools.call(hub, "hub_proposal_undo", {"proposal": pid})["undone"] == [f"{pid}-1"] and docs["1"]["title"] == "Lista"
    assert tools.call(hub, "hub_proposals", {"app": "nadie"})["proposals"] == []


def test_the_mode_travels_and_an_app_without_proposals_is_not_written(family):
    hub, _docs, _p, _asleep, live = family
    head = {"Authorization": "Bearer " + hub.token, "X-Hoard-Mode": "propose", "X-Hoard-Proposal": "P1"}
    url = hub.config.url
    got = http(url + "/api/apps/notes/call", {"tool": "note_set", "arguments": {"a": 1}}, head)[1]
    assert got["result"]["got"] == {"a": 1, "_mode": "propose", "_proposal": "P1"}
    got = http(url + "/api/agent/call", {"tool": "hub_call_app", "arguments": {"app": "notes", "tool": "note_set", "arguments": {"a": 2}, "mode": "propose", "reason": "Porque sí"}},
               {"Authorization": head["Authorization"]})[1]
    assert got["result"].get("result", got["result"])["got"] == {"a": 2, "_mode": "propose"}
    status, no = http(url + "/api/apps/old/call", {"tool": "note_set", "arguments": {}}, head)
    assert status == 409 and no["code"] == "proposals_unsupported"
    assert http(url + "/api/apps/old/call", {"tool": "note_get", "arguments": {"b": 1}}, head)[1]["result"] == {"seen": {"b": 1}}
    assert http(url + "/api/apps/old/call", {"tool": "note_set", "arguments": {"c": 1}}, {"Authorization": head["Authorization"]})[1]["result"] == {"done": {"c": 1}}


def test_an_app_that_has_no_proposals_is_not_asked_for_them(family, monkeypatch):
    hub, *_ = family
    facet, asked = hub.facet("proposals"), []
    monkeypatch.setattr(facet, "_away", lambda app: app.id == "old")
    monkeypatch.setattr(hub, "call_app", lambda *a, **k: asked.append(a) or {"ok": False, "error": "Unknown tool"})
    facet.list({})
    assert wait_for(lambda: (facet._remote.get("old") or {}).get("asked")) and not facet._asking
    facet.list({})
    assert asked == [] and facet._has_them("notes") and facet._has_them("asleep")              # not knowing it, it is asked


def test_an_app_on_another_machine_is_asked_and_remembered(family, monkeypatch, tmp_path):
    hub, _docs, p, _asleep, _live = family
    pid = p.open("hoard://notes/note/1", "x", changes=[{"path": "title", "after": "Compra"}])["id"]
    p.ready(pid)
    facet = hub.facet("proposals")
    monkeypatch.setattr(facet, "_away", lambda app: app.id == "notes")
    facet.list({})
    assert wait_for(lambda: facet.list({})["proposals"])
    row = facet.list({})["proposals"][0]
    assert row["id"] == pid and row["app_state"] == "remote"
    assert wait_for(Path(facet._kept).is_file)
    again = type(facet)(hub)                                   # a restarted Hub still knows it
    monkeypatch.setattr(again, "_away", lambda app: app.id == "notes")
    monkeypatch.setattr(again, "_ask", lambda app_id: None)
    assert again.list({})["proposals"][0]["id"] == pid and Path(again._kept).is_file()
