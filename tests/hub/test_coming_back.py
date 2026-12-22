"""Matters, places and what happened while away, over two invented months and three absences (``_invented_person``)."""

from __future__ import annotations

import re
import time

import pytest

from hoard_link.hub import matter_groups as mg
from hoard_link.hub.since_left import SinceLeft, faithful, parse_since

from ._hub_fakes import http, serve, ui_headers
from ._invented_person import APPS, AWAY, BOOK, DAY, EXAM, HOME, NOVEL, QUESTIONS, STATION, TRIP, Life


@pytest.fixture(scope="module", params=list(AWAY))
def life(request, tmp_path_factory):
    one = Life(tmp_path_factory.mktemp(request.param), request.param)
    one.found = one.come_back()
    yield one
    one.close()


@pytest.fixture
def weekend(tmp_path):
    one = Life(tmp_path, "weekend")
    one.found = one.come_back()
    yield one
    one.close()


def lines(found):
    return {i["id"]: i for m in found["matters"] for i in m["items"]}


# ---- matters --------------------------------------------------------------------------------------------------------------

def test_the_matters_come_out_of_what_is_used_together(life):
    matters = life.hub.facet("coming_back").matters(8)["matters"]
    assert 4 <= len(matters[:5]) <= 5
    of = {}
    for m in matters:
        inside = [life.truth.get(u, "") for u in m["uris"]]
        best = max(set(inside), key=inside.count)
        if best:
            assert inside.count(best) / len(inside) >= .75, (m["name"], m["uris"])
            of.setdefault(best, m)
    assert {NOVEL, HOME, TRIP, STATION} <= set(of)
    for matter, m in of.items():
        whole = [u for u, t in life.truth.items() if t == matter]
        assert len(set(whole) & set(m["uris"])) / len(whole) >= .75, (matter, m["uris"])
    assert of[NOVEL]["name"] == BOOK and "Olmo" in of[HOME]["name"] and "Lisboa" in of[TRIP]["name"] and "meteorológica" in of[STATION]["name"].lower()
    assert len(of[NOVEL]["apps"]) >= 3


def test_correcting_by_hand_wins_and_can_be_undone(weekend):
    facet = weekend.hub.facet("coming_back")
    home = next(m for m in facet.matters()["matters"] if "Olmo" in m["name"])
    gas = "hoard://kafka/document/n1"
    done = facet.edit({"id": home["id"], "name": "La mudanza", "add": [gas], "remove": ["hoard://vulcan/model/v3"]})
    assert done["ok"]
    for _ in range(2):
        facet.regroup()
        m = facet.matter("la mudanza")["matter"]
        assert m["id"] == home["id"] and gas in m["uris"] and "hoard://vulcan/model/v3" not in m["uris"]
        assert next(t for t in m["all"] if t["uri"] == gas)["why"]["es"] == "lo pusiste tú"
    trip = next(m for m in facet.matters()["matters"] if "Lisboa" in m["name"])
    joined = facet.edit({"id": home["id"], "merge": trip["id"]})
    facet.regroup()
    both = facet.matter(home["id"])["matter"]
    assert set(trip["uris"]) - set(both["uris"]) == set() and not any("Lisboa" in m["name"] for m in facet.matters()["matters"])
    assert facet.undo({"undo": joined["undo"]})["ok"]
    facet.regroup()
    assert any("Lisboa" in m["name"] for m in facet.matters()["matters"])
    facet.edit({"id": home["id"], "close": True})
    facet.regroup()
    now = facet.matters()
    assert "La mudanza" not in [m["name"] for m in now["matters"]] and now["closed"][0]["name"] == "La mudanza"
    assert facet.edit({"id": home["id"], "close": False})["ok"] and "La mudanza" in [m["name"] for m in facet.matters()["matters"]]


def test_a_project_of_the_desk_names_its_matter(weekend):
    desk = weekend.hub.facet("desk")
    if desk is None:
        pytest.skip("the desk is not in this copy")
    facet = weekend.hub.facet("coming_back")
    desk.project({"title": "Piso nuevo", "uris": [u for u, m in weekend.truth.items() if m == HOME]})
    facet._rows = (0.0, {})
    facet.regroup()
    assert "Piso nuevo" in [m["name"] for m in facet.matters()["matters"]]


def test_an_import_is_not_the_person():
    pairs = mg.pairs_of_sittings([[f"u{i}" for i in range(40)], ["a", "b"], ["a", "b"], ["a", "c"]])
    assert not any(k[0].startswith("u") for k in pairs) and pairs[("a", "b")] > pairs[("a", "c")]


# ---- while away ----------------------------------------------------------------------------------------------------------------

def test_what_waits_comes_first_and_the_machine_is_left_out(life):
    found, items = life.found, lines(life.found)
    assert found["away"]["seconds"] == pytest.approx(AWAY[life.away], abs=5)
    first = [items[i] for i in found["first"]]
    assert [i["expires"] for i in first] == sorted(i["expires"] for i in first)
    assert "Renovar el seguro del piso" in [i["title"] for i in first]
    text = SinceLeft.text(found)
    assert not re.search(r"copia|Refresco|ledger.*parad|timeout|caíd", text, re.I)
    assert "Factura del gas" in text and "47,85" in text
    novel = next(m for m in found["matters"] if m["name"] == BOOK)
    assert any(i["what"] == "decide" and "2 cambios" in i["text"]["es"] and "barro" in i["text"]["es"] for i in novel["items"])
    station = next(i for i in items.values() if i["what"] == "fixed")
    assert station["title"].startswith("Carcasa") and "soporte" in station["text"]["es"] and "salió" in station["text"]["es"]


def test_somebody_waiting_for_an_answer_waits_for_the_person(weekend):
    asked = next(i for i in lines(weekend.found).values() if i["title"].startswith("Rosa Prieto"))
    assert asked["what"] == "decide" and asked["actions"][:2] == ["done", "snooze"]


def test_how_long_changes_how_much(life):
    assert life.found["read_s"] <= {"lunch": 90, "weekend": 150, "two_weeks": 300}[life.away], SinceLeft.text(life.found)
    assert life.found["took_ms"] < 6000


@pytest.mark.parametrize("lang", ["es", "en"])
def test_the_text_has_no_holes(life, lang):
    text = SinceLeft.text(life.found, lang)
    assert "None" not in text and "  " not in text and "{" not in text and ": (" not in text


def test_two_weeks_answer_ten_questions(tmp_path):
    life = Life(tmp_path, "two_weeks")
    try:
        text = SinceLeft.text(life.come_back())
        missing = [q for q, answer in QUESTIONS["two_weeks"] if not all(a.lower() in text.lower() for a in answer)]
        assert missing == [], text
        assert len(text.split()) < 700
    finally:
        life.close()


def test_settling_goes_to_the_owner_and_back(weekend):
    facet, found = weekend.hub.facet("coming_back"), weekend.found
    items = lines(found)
    proposal = next(i for i in items.values() if i["ref"]["kind"] == "proposal")
    assert facet.since.settle({"ids": [proposal["id"]], "action": "keep"})["ok"]
    assert "barro fresco" in weekend.apps["writer"].docs["c3"]["text"] and proposal["id"] not in lines(facet.since.view())
    assert facet.since.settle({"ids": [proposal["id"]], "action": "undo"})["ok"]
    assert "barro fresco" not in weekend.apps["writer"].docs["c3"]["text"] and proposal["id"] in lines(facet.since.view(fresh=True))
    due = next(i for i in items.values() if i["title"] == "Renovar el seguro del piso")
    assert "done" in due["actions"] and facet.since.settle({"ids": [due["id"]], "action": "done"})["ok"]
    assert ("/api/agent/call", "deadline_update") in [(p, b.get("name")) for p, b in weekend.apps["kafka"].calls]
    wrote = next(i for i in items.values() if i["ref"]["kind"] == "write")
    assert facet.since.settle({"ids": [wrote["id"]], "action": "discard"})["ok"]
    assert ("/api/agent/undo", "dossier") in [(p, b.get("session")) for p, b in weekend.apps["cicero"].calls]
    left = lines(facet.since.view(fresh=True))
    assert due["id"] not in left and wrote["id"] not in left
    rosa = next(i for i in left.values() if "Rosa" in i["title"])
    assert facet.since.settle({"ids": [rosa["id"]], "action": "snooze", "until": "tomorrow"})["ok"] and rosa["id"] not in lines(facet.since.view(fresh=True))


def test_the_list_of_what_waits_is_read_and_answered_there(weekend, monkeypatch):
    from hoard_link.hub.waiting import action, row
    hub, asked = weekend.hub, []
    waiting = hub.facet("waiting")
    piece = row("piece:o1/2", "piece", {"es": "Carcasa del sensor", "en": "Sensor case"}, text={"es": "Lista para mirar", "en": "Ready to look at"}, at=weekend.left + 3600, app="vulcan",
                open="/orders?id=o1", actions=[action("keep", "Conservar", "/api/orders/decide"), action("again", "Repetir", "/api/orders/decide", ask={"arg": "why", "label": "Por qué"})])
    offer = row("proposal:writer/zz", "proposal", "Repetida", app="writer", actions=[])
    monkeypatch.setattr(waiting, "sources", lambda: {"another": lambda: [piece, offer]})
    monkeypatch.setattr(waiting, "act", lambda id, wanted, value=None: asked.append((id, wanted)) or {"ok": True})
    since = hub.facet("coming_back").since
    found = lines(since.view(fresh=True))
    line = found["e:piece:o1/2"]
    assert line["what"] == "decide" and line["actions"] == ["keep", "review", "snooze"] and line["url"] == "/orders?id=o1" and line["title"] == "Carcasa del sensor"
    assert not any("zz" in k for k in found)                                 # a proposal is told once, by its own reader
    assert since.settle({"ids": ["e:piece:o1/2"], "action": "keep"})["settled"] == ["e:piece:o1/2"] and asked == [("piece:o1/2", "keep")]
    assert "e:piece:o1/2" not in lines(since.view(fresh=True))
    assert since.settle({"ids": ["e:piece:o1/2"], "action": "undo"})["failed"][0]["error"]["es"].startswith("Se deshace en su sitio")


def test_what_an_agent_did_is_undone_and_put_back_with_the_list_of_changes(weekend, monkeypatch):
    changes, asked = weekend.hub.facet("changes"), []
    monkeypatch.setattr(changes, "undo", lambda args, by="person", agent="", **_: asked.append(args) or {"ok": True, "op": "op1", "state": "done", "undone": [{"id": "x"}], "left": []})
    monkeypatch.setattr(changes, "act", lambda args, by="person", agent="": asked.append(args) or {"ok": True, "op": "op2", "state": "done"})
    since = weekend.hub.facet("coming_back").since
    line = next(i for i in lines(since.view(fresh=True)).values() if i["ref"].get("kind") == "write" and i["ref"].get("session"))
    assert since.settle({"ids": [line["id"]], "action": "discard"})["settled"] == [line["id"]]
    assert asked[0]["app"] == line["ref"]["app"] and asked[0]["session"] == line["ref"]["session"] and line["id"] not in lines(since.view(fresh=True))
    assert since.settle({"ids": [line["id"]], "action": "undo"})["settled"] == [line["id"]] and asked[1] == {"op": "op1", "action": "redo"}
    assert line["id"] in lines(since.view(fresh=True))


def test_it_ends(weekend):
    facet = weekend.hub.facet("coming_back")
    for m in facet.since.view()["matters"]:
        assert facet.since.settle({"matter": m["id"], "action": "seen"})["ok"]
    left = facet.since.view(fresh=True)
    assert left["counts"]["info"] == 0 and left["counts"]["decide"] > 0
    assert facet.since.finish({})["ok"] and facet.since.view()["away"] is None
    facet.present(weekend.now + 60)
    assert facet.since.view()["away"] is None


def test_an_absence_left_unfinished_goes_on(weekend):
    facet, start = weekend.hub.facet("coming_back"), weekend.found["away"]["from"]
    facet.clock = lambda: weekend.now + 5 * 3600
    facet.present()
    again = facet.since.view(fresh=True)
    assert again["away"]["from"] == pytest.approx(start, abs=1) and again["away"]["to"] == pytest.approx(weekend.now + 5 * 3600, abs=1)
    assert set(lines(weekend.found)) <= set(lines(again))


def test_since_when_can_be_said():
    now = time.mktime((2026, 12, 22, 10, 30, 0, 0, 0, -1))                       # a Tuesday
    assert time.localtime(parse_since("el viernes", now))[:4] == (2026, 12, 18, 0) and time.localtime(parse_since("Tuesday", now))[2] == 15
    assert now - parse_since("3d", now) == 3 * DAY


def test_a_sentence_of_the_model_only_passes_with_the_facts(weekend):
    facts = "- [decide] Renovar el seguro del piso: Sube a 214 € (mañana)"
    assert faithful("El seguro del piso sube a 214 € y vence mañana.", facts)
    assert not faithful("El seguro del piso sube a 241 €.", facts) and not faithful("Llama a Bernardo por el seguro.", facts)
    facet = weekend.hub.facet("coming_back")
    facet.since.model = lambda _s, _u: "ES: Faustus propone dos cambios en «Inés miente».\nEN: Faustus proposes two changes in “Inés miente”."
    facet.since.view(fresh=True)
    until = time.time() + 5
    while time.time() < until and not facet.since._leads:
        time.sleep(.02)
    assert any(m.get("lead_by") == "model" for m in facet.since.view(fresh=True)["matters"])


# ---- where each thing was left ---------------------------------------------------------------------------------------------------

def test_where_a_thing_was_left(weekend):
    facet, uri, at = weekend.hub.facet("coming_back"), "hoard://writer/chapter/c3", weekend.left - 7200
    facet.left({"uri": "hoard://writer/character/p1", "title": "Inés Vidal", "start": at - 900, "end": at + 600, "spent_s": 400}, "writer")
    facet.left({"uri": "hoard://links/link/l1", "title": "Cómo funciona la lente de un faro", "start": at - 100, "end": at + 500, "spent_s": 100}, "links")
    facet.left({"uri": "hoard://faustus/chat/77", "title": "La mentira de Inés", "start": at, "end": at + 500, "spent_s": 100}, "faustus")
    facet.left({"uri": uri, "title": "Inés miente", "start": at - 1800, "end": at + 900, "spent_s": 1500, "did": {"words": 412, "quote": "La mentira cabía entera en la cocina.", "where": "La cocina"},
                "left": ["Revisar cuándo sube al faro"], "view": {"line": 212}}, "writer")
    card = facet.place(uri)
    assert card["last"]["text"]["es"] == "Escribiste 412 palabras en «La cocina»" and card["last"]["quote"].startswith("La mentira cabía")
    assert [x["kind"] for x in card["left"]] == ["proposal", "own"] and card["place"]["view"] == {"line": 212}
    assert {"hoard://writer/character/p1", "hoard://links/link/l1"} <= {b["uri"] for b in card["beside"]} and len(card["beside"]) <= 3
    assert card["chat"]["id"] == "77" and card["matter"]["name"] == BOOK and card["days"] > 2.5
    facet.left({"uri": uri, "start": weekend.now - 60, "end": weekend.now - 10, "spent_s": 40}, "writer")          # a glance does not hide the last work
    assert facet.place(uri)["last"]["text"]["es"].startswith("Escribiste 412") and facet.recent()["places"][0]["uri"] == uri


def test_what_changed_since_it_was_left(weekend):
    card = weekend.hub.facet("coming_back").place("hoard://cicero/deck/d1")
    assert card["since"][0]["by"] == "Faustus" and "sinopsis" in card["since"][0]["text"]["es"]


# ---- the door ----------------------------------------------------------------------------------------------------------------------

def test_routes_and_tools(weekend):
    hub = weekend.hub
    server = serve(hub)
    try:
        url, page = hub.config.url, ui_headers(hub)
        assert http(url + "/api/comeback")[0] == 401
        status, found = http(url + "/api/comeback", headers=page)
        assert status == 200 and found["counts"]["decide"] >= 3
        app = {"Authorization": "Bearer token-writer"}
        assert http(url + "/api/places", {"uri": "hoard://writer/chapter/c1", "title": "El desván", "spent_s": 20, "did": {"words": 3}}, app)[1]["ok"]
        assert http(url + "/api/places?uri=hoard://writer/chapter/c1", headers=page)[1]["last"]["text"]["en"] == "You wrote 3 words"
        assert http(url + "/api/places", {"uri": "nope"}, app)[0] == 400
        assert len(http(url + "/api/matters", headers=page)[1]["matters"]) >= 4
        assert http(url + "/api/matters/of?uri=hoard://magellan/trip/t1", headers=page)[1]["of"]["hoard://magellan/trip/t1"]["name"]
        status, res = http(url + "/api/comeback/settle", {"ids": ["nope"], "action": "seen"}, page)
        assert status == 409 and res["failed"]
        run = hub.facet("coming_back").handlers()
        assert "Por decidir" in run["hub_comeback"]({"format": "text"})["text"] and run["hub_resume"]({})["ok"] and run["hub_matters"]({"uris": ["hoard://magellan/trip/t1"]})["ok"]
        assert {t["name"] for t in hub.facet("coming_back").tools()} == set(run)
    finally:
        server.shutdown()
        server.server_close()


def test_every_app_is_a_name():
    assert all(name.endswith("Hoard") for name in APPS.values()) and EXAM


def test_a_thing_only_looked_at_says_so(weekend):
    facet = weekend.hub.facet("coming_back")
    uri = "hoard://links/link/visto"
    facet.left({"uri": uri, "title": "Visto", "start": weekend.now - 100, "end": weekend.now - 40, "spent_s": 20}, "links")
    assert facet.place(uri)["last"]["idle"] is True
    facet.left({"uri": uri, "title": "Visto", "start": weekend.now - 30, "end": weekend.now, "spent_s": 20, "did": {"words": 12}}, "links")
    assert "idle" not in facet.place(uri)["last"]


def test_an_app_that_goes_down_half_way_leaves_the_rest(weekend):
    since = weekend.hub.facet("coming_back").since
    before = lines(weekend.found)
    dated = next(i for i in before.values() if i["ref"].get("kind") == "agenda" and "done" in i["actions"])
    weekend.apps[dated["app"]].stop()
    after = lines(since.view(fresh=True))
    assert {k for k, i in before.items() if i["app"] != dated["app"]} <= set(after)              # its last word stays, and everybody else's
    failed = since.settle({"ids": [dated["id"]], "action": "done"})
    assert failed["settled"] == [] and failed["failed"][0]["error"]["es"] and dated["id"] in lines(since.view(fresh=True))
    seen = next(i for i in after.values() if i["what"] == "arrived" and i["app"] != dated["app"])
    assert since.settle({"ids": [seen["id"]], "action": "seen"})["settled"] == [seen["id"]]


def test_opening_a_thing_does_not_read_all_of_them(weekend, monkeypatch):
    facet = weekend.hub.facet("coming_back")
    whole = facet.place("hoard://writer/chapter/c3")
    facet._rows = (0.0, {})
    monkeypatch.setattr(facet, "things", lambda: pytest.fail("every kept thing was read"))
    alone = facet.place("hoard://writer/chapter/c3")
    assert (alone["title"], alone["last"], alone["left"], alone["beside"]) == (whole["title"], whole["last"], whole["left"], whole["beside"])
    assert facet.recent(5)["places"]


def test_dates_are_read_as_they_are_kept():
    from hoard_link.hub.coming_back import fm_seconds
    assert fm_seconds("2026-12-22T01:00:00Z") == fm_seconds("2026-12-22T02:00:00+01:00") == fm_seconds("2026-12-22T01:00:00.000Z") == 1797901200.0
    assert fm_seconds("") == fm_seconds(None) == fm_seconds("nada") == 0.0 and fm_seconds(1797901200) == 1797901200.0
