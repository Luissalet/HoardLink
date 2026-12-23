"""The living map: what an event says about who asked whom, the picture of the family now and at any moment, why something has not
come out, and the walls and windows the page draws with it."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from hoard_link.hub import tools
from hoard_link.hub.events import EventLog
from hoard_link.hub.live_map_moves import HOUSE, Dedupe, Past, fold, moves_of

from ._hub_fakes import FakeApp, http, make_hub, serve, ui_headers, wait_for
from .test_materials import READER, _slides, family  # noqa: F401 - the fixture
from .test_orders import house as order_house  # noqa: F401

UI = Path(__file__).resolve().parents[2] / "hoard_link" / "hub" / "ui"
INSIDE = {"tantalus": "hermes"}


def home(app_id):
    return ("", "") if app_id in ("nobody", "") else (INSIDE[app_id], app_id) if app_id in INSIDE else (app_id, "")


def moves(kind, data=None, source="hub", ts=1000.0):
    return moves_of({"type": kind, "source": source, "ts": ts, "data": data or {}}, home)


# ---- what an event says ---------------------------------------------------------------------------------------------------

def test_a_call_a_page_and_a_turn_say_who_and_for_whom():
    one, = moves("hub.call", {"caller": "kafka", "app": "ledger", "tool": "tx_find", "ok": False, "ms": 250, "error": "closed"})
    assert (one["k"], one["a"], one["b"], one["w"], one["ok"], one["d"], one["e"]) == ("call", "kafka", "ledger", "tx_find", 0, .25, "closed")
    page, = moves("web.fetch", {"caller": "tantalus", "host": "example.org", "ok": True})
    assert (page["k"], page["a"], page["b"], page["via"]) == ("web", "hermes", "web", "tantalus")
    turn, = moves("faustus.turn.completed", {"session_id": "s1", "model": "big", "input_tokens": 900, "output_tokens": 100, "origin": {"kind": "app", "name": "hermes", "label": "Mirar"}})
    assert (turn["k"], turn["a"], turn["b"], turn["tok"], turn["x"]) == ("turn", "hermes", "faustus", 1000, "Mirar")
    whose = [moves("faustus.turn.completed", {"origin": o})[0]["a"] for o in ({"kind": "person"}, {"kind": "agent", "name": "nobody"}, {"kind": "night", "name": "nobody"}, {})]
    assert whose == ["you", "agora", "faustus", "faustus"]
    assert [moves("hub.call", {"caller": who, "app": "ledger"})[0]["a"] for who in ("nobody", "", "ui", "hub")] == ["agora", "hub", "you", "hub"]          # a name nobody knows is an agent


def test_a_conversion_goes_from_one_window_to_the_other_and_keeps_its_name():
    made, = moves("materials.converted", {"from": "hoard://writer/chapter/1", "app": "cicero", "title": "La lámpara → deck", "result": "hoard://cicero/deck/4"})
    assert (made["k"], made["a"], made["b"], made["x"], made["u"]) == ("made", "writer", "cicero", "La lámpara", "hoard://cicero/deck/4")
    stuck, = moves("materials.failed", {"state": "needs_input", "title": "Una cosa"})
    assert (stuck["k"], stuck["b"], stuck["ok"]) == ("wait", "you", 1)
    assert moves("vulcan.job.progress", {"job_id": "1"}, "vulcan") == [] and moves("vulcan.job.failed", {"title": "Render"}, "vulcan")[0]["ok"] == 0


def test_the_three_records_of_one_call_count_once():
    same = Dedupe()
    first = moves("hub.call", {"caller": "kafka", "app": "ledger", "tool": "tx_find"})[0]
    assert same.fresh(first) and not same.fresh({**first, "t": 1000.4, "span": 1}) and same.fresh({**first, "t": 1100.0, "span": 1})
    folded = fold([{**first, "t": 1.0}, {**first, "t": 2.0}, {**first, "b": "mopple"}])
    assert [(m["b"], m["n"]) for m in folded] == [("ledger", 2), ("mopple", 1)]


# ---- the past ------------------------------------------------------------------------------------------------------------------

def test_the_past_is_read_from_the_bus_and_from_what_changed(tmp_path):
    clock = [1_800_000_030.0]
    log = EventLog(str(tmp_path / "events.db"), now=lambda: clock[0])
    log.emit("hub.app.started", {"app": "ledger", "by": "ui"}, source="hub")
    clock[0] += 60
    for ok in (True, False):
        log.emit("hub.call", {"caller": "kafka", "app": "ledger", "tool": "tx_find", "ok": ok, "ms": 500}, source="hub")
    log.emit("materials.converted", {"from": "hoard://writer/chapter/1", "app": "cicero", "title": "Una → deck", "result": "hoard://cicero/deck/4"}, source="hub")
    clock[0] += 120
    log.emit("hub.app.stopped", {"app": "ledger", "by": "ui"}, source="hub")
    changed = [{"ts": clock[0], "uri": "hoard://writer/chapter/1", "app": "writer", "type": "text", "title": "La lámpara", "gone": False, "new": True}]
    past = Past(log, home, lambda since, until: changed, now=lambda: clock[0])
    day = past.day(clock[0] - 600, clock[0] + 1)
    row = next(r for r in day["rows"] if day["kinds"][r[1]] == "call")
    assert (day["places"][row[2]], day["places"][row[3]], row[4], row[5], row[6]) == ("kafka", "ledger", 2, 1.0, 1)
    assert [(m["k"], m["b"], m["x"]) for m in day["marks"] if m["k"] in ("made", "thing")] == [("made", "cicero", "Una"), ("thing", "writer", "La lámpara")]
    assert day["open"]["ledger"] == "off" and [(c["app"], c["state"]) for c in day["changes"]] == [("ledger", "on"), ("ledger", "off")]
    assert past.totals(clock[0] - 600, clock[0] + 1, kind="call")[0]["bad"] == 1


# ---- the picture ------------------------------------------------------------------------------------------------------------------

@pytest.fixture
def house(tmp_path):
    gate = threading.Event()
    slow = FakeApp("links", [{"name": "search"}], {"search": lambda a: gate.wait(10) and {"ok": True} or {"ok": True}})
    closed = FakeApp("ledger", [{"name": "tx_find"}], {"tx_find": lambda a: (_ for _ in ()).throw(ValueError("no"))})
    unplanned = FakeApp("weaver")
    hub = make_hub(tmp_path, [slow, closed, unplanned], ["kafka", "neveropened"])
    yield hub, gate
    gate.set()
    hub.close()
    for app in (slow, closed, unplanned):
        app.stop()


def test_a_call_that_takes_a_while_lights_its_window_and_who_waits(house):
    hub, gate = house
    facet = hub.facet("live_map")
    asked = threading.Thread(target=lambda: hub.call_app("links", "search", {}, caller="kafka"), daemon=True)
    asked.start()
    shot = wait_for(lambda: next((s for s in [facet.build(wait=1)] if s["places"]["links"]["work"]), None), 8, .1)
    work = shot["places"]["links"]["work"][0]
    assert (work["k"], work["for"], work["tool"]) == ("call", "kafka", "search") and work["text"]["es"]
    assert any(f["a"] == "kafka" and f["b"] == "links" for f in shot["flows"]) and "Links" in shot["say"]["es"]
    gate.set()
    asked.join(8)
    assert wait_for(lambda: not facet.build()["places"]["links"]["work"], 5, .1)


def test_an_app_nobody_planned_gets_a_window_that_stays(house):
    hub, _gate = house
    facet = hub.facet("live_map")

    def wing(app):
        return [w["id"] for f in facet.build(wait=1)["floors"] for w in f if app in w["apps"]]
    assert wait_for(lambda: wing("weaver"), 8, .1) == ["code"] and wing("neveropened") == []          # a manifest nobody has opened takes no room
    assert json.loads((Path(hub.config.data_dir) / "map.json").read_text(encoding="utf-8"))["placed"] == {"weaver": "code"}
    planned = [a for floor in HOUSE for wing in floor for a in wing[-1]]
    assert len(planned) == len(set(planned))


def test_what_fails_again_and_again_is_said_with_who_asks(house):
    hub, _gate = house
    facet = hub.facet("live_map")
    for _ in range(4):
        hub.call_app("ledger", "tx_find", {}, caller="kafka")
    wrong = wait_for(lambda: next((t for t in facet.build(wait=1)["trouble"] if t["app"] == "ledger"), None), 8, .1)
    assert wrong["callers"] == ["kafka"] and wrong["n"] >= 3 and "Kafka" in wrong["text"]["es"] and "Kafka" in wrong["text"]["en"]
    why = http_free(hub, "/api/map/why", app="ledger")
    assert why["ok"] and why["trouble"][0]["app"] == "ledger" and "Kafka" in why["text"]["es"]


def http_free(hub, path, **query):
    from hoard_link.hub.facets import Request, dispatch
    return dispatch(hub.facets, Request(method="GET", path=path, query={k: [str(v)] for k, v in query.items()}, body={}, caller=lambda: "ui", agent=lambda: True, headers={}))


def test_who_faustus_is_with_and_what_holds_the_gpu_in_words(house):
    hub, _gate = house
    facet = hub.facet("live_map")
    said = [facet._works_for(who, "es") for who in (["you"], ["kafka"], ["kafka", "you"], ["hub"])]
    assert said == ["te atiende", "atiende a Kafka", "os atiende a ti y a Kafka", "atiende al Hub"] and facet._works_for(["you", "kafka"], "en") == "working for you and Kafka"
    talking = {"running": ["s1", "s2"], "details": {"s1": {"label": "Kafka · Una factura · 22-12 04:32"}, "s2": {"label": "Cena · ideas"}}}
    assert {t["id"]: t["who"] for t in facet._turns([], talking)} == {"s1": "kafka", "s2": "you"}
    shot = {"turns": [], "agents": [], "trouble": [], "waiting": [], "way": [], "places": {a: {"name": a.title(), "work": [{"k": "gpu", "x": "resident model"}]} for a in ("kafka", "ledger")}}
    assert facet.say(shot)["es"] == "Kafka y Ledger tienen la gráfica ocupada."


def test_who_uses_the_model_and_a_turn_that_goes_on(house):
    hub, _gate = house
    facet = hub.facet("live_map")
    hub.events.emit("faustus.turn.completed", {"session_id": "a", "model": "big", "input_tokens": 900, "output_tokens": 100, "origin": {"kind": "app", "name": "kafka"}}, source="faustus")
    hub.events.emit("faustus.turn.completed", {"session_id": "b", "model": "big", "input_tokens": 2900, "output_tokens": 100, "origin": {"kind": "person"}}, source="faustus")
    hub.events.emit("faustus.turn.started", {"session_id": "c", "model": "big", "origin": {"kind": "app", "name": "kafka", "label": "Leer un papel"}}, source="faustus")
    shot = wait_for(lambda: next((s for s in [facet.build(wait=1)] if s["turns"] and s["model"]["use"]["hour"]), None), 8, .1)
    assert [(u["who"], u["tok"]) for u in shot["model"]["use"]["hour"]] == [("you", 3000), ("kafka", 1000)]
    assert [(t["who"], t["x"]) for t in shot["turns"]] == [("kafka", "Leer un papel")] and shot["say"]["es"].startswith("Faustus atiende a Kafka")
    hub.events.emit("faustus.turn.ended", {"id": "c:1", "session_id": "c", "status": "error"}, source="faustus")          # it left no reply, and it is over all the same
    assert wait_for(lambda: not facet.build()["turns"], 5, .1)
    hub.events.emit("faustus.turn.ended", {"id": "d:1", "session_id": "d", "status": "ok"}, source="faustus")
    hub.events.emit("faustus.turn.started", {"id": "d:1", "session_id": "d", "model": "big"}, source="faustus")
    time.sleep(.8)
    assert not facet.build()["turns"]


def test_an_agent_at_work_in_the_agora_is_named_with_its_task(house):
    hub, _gate = house
    facet, agora = hub.facet("live_map"), hub.facet("agora").agora
    task = agora.task_add({"agent": "smith", "title": "Repasar los plazos", "kind": "bug", "repo": "links"})["task"]["id"]
    assert not facet.build(wait=1)["agents"]          # written down, and nobody on it
    agora.task_claim({"agent": "smith", "task_id": task})
    shot = wait_for(lambda: next((s for s in [facet.build(wait=1)] if s["agents"]), None), 8, .1)
    assert shot["say"]["es"].startswith("Smith está con «Repasar los plazos» en Links") and shot["places"]["links"]["work"][0]["who"] == "smith"
    agora.task_claim({"agent": "mason", "task_id": agora.task_add({"agent": "mason", "title": "Otra", "kind": "bug", "repo": "kafka"})["task"]["id"]})
    assert wait_for(lambda: "2 agentes en el Ágora" in facet.build(wait=1)["say"]["es"], 8, .1)
    agora.task_release({"agent": "smith", "task_id": task, "drop": True, "reason": "x"})
    assert wait_for(lambda: [a["id"] for a in facet.build(wait=1)["agents"]] == ["mason"], 8, .1)


def test_the_day_is_never_under_its_last_hour(house):
    hub, _gate = house
    facet = hub.facet("live_map")
    said = lambda n: hub.events.emit("faustus.turn.completed", {"session_id": f"s{n}", "model": "big", "input_tokens": 900, "output_tokens": 100, "origin": {"kind": "person"}}, source="faustus")          # noqa: E731
    use = lambda span: {u["who"]: u["tok"] for u in facet.build(wait=1)["model"]["use"][span]}          # noqa: E731
    said(1)
    assert wait_for(lambda: use("day") == {"you": 1000}, 8, .1)
    said(2)
    assert wait_for(lambda: use("hour") == {"you": 2000}, 8, .1) and use("day") == {"you": 2000}


def test_an_order_is_one_line_with_what_is_left_and_who_makes_it(order_house):  # noqa: F811
    hub, gate = order_house["hub"], threading.Event()
    draw = order_house["studio"].handlers["actor_draw"]
    order_house["studio"].handlers["actor_draw"] = lambda a: gate.wait(20) and draw(a)
    facet, orders = hub.facet("live_map"), hub.facet("orders")
    key = orders.begin({"words": "el modelo 3D y un render de Odila Brenn"})["order"]["id"]
    row = wait_for(lambda: next((w for w in facet.build(wait=1)["way"] if w["k"] == "order" and w["app"] == "studio"), None), 15, .1)
    assert (row["id"], row["state"], row["open"]) == (key, "running", f"/#orders/{key}") and row["path"][0] == "you" and "forge" in row["path"] and "0 de " in row["why"]["es"], row
    assert [w["k"] for w in facet.build(wait=1)["way"]] == ["order"]          # its conversions are not told again
    assert facet.build(wait=1)["places"]["studio"]["work"]
    errands, facet._errands = facet._errands, lambda: []          # the order has been read and its conversion not yet: who makes it is lit all the same
    facet.sources.stale("errands")
    assert wait_for(lambda: not (facet.build(wait=1), facet.sources._held["errands"][1])[1], 8, .1)
    lit = facet.build(wait=1)["places"]["studio"]["work"]
    assert [w["id"] for w in lit] == [key] and lit[0]["text"]["es"]
    facet._errands = errands
    facet.sources.stale("errands")
    other = {"id": "x1", "by": "orders", "state": "running", "steps": [{"app": "studio", "state": "running", "does": {"es": "Otra cosa", "en": "Something else"}}]}
    assert "Otra cosa" not in str(facet._on_the_way([other], facet._orders(), [], {}, {}, [], {}, set()))          # nor is what another order is doing said of this one
    shot = facet.build(wait=1)
    assert facet.say({**shot, "places": {}, "turns": []})["es"].startswith("En marcha la orden «Odila Brenn")          # between two pieces it is not at rest
    orders.pause({"id": key})
    assert wait_for(lambda: next((w for w in facet.build(wait=1)["way"] if w["state"] == "paused" and w["why"]["en"].startswith("Paused")), None), 8, .1)
    orders.pause({"id": key, "paused": False})
    gate.set()
    shot = wait_for(lambda: next((s for s in [facet.build(wait=1)] if not s["way"] and s["waiting"]), None), 30, .2)
    assert shot and any(w["open"] == f"/#orders/{key}" for w in shot["waiting"]), facet.build(wait=1)["way"]          # what is out waits for the person
    said = [m["w"] for e in reversed(hub.events.query(type="order.*", limit=50)) for m in moves_of(e, home)]
    assert said[0] == "order.started" and said[-1] == "order.done"


def test_the_list_of_faustus_says_who_queues_what_ended_quietly_and_stops_a_turn(house, monkeypatch):
    hub, _gate = house
    facet, asked = hub.facet("live_map"), []
    monkeypatch.setattr(facet, "_apps", lambda: {"faustus": {"id": "faustus", "reachable": True}})
    monkeypatch.setattr(facet, "_now", lambda: time.time() + 60)
    talking = {"running": ["b", "c"], "runs": {"c": "r7"}, "queued": {"c": 1}, "details": {"b": {"started_at": 15.0, "label": "Una carta"}, "c": {"started_at": 9.0, "label": "Otra"}}}

    def faustus(method, path, body=None, *, run=""):
        asked.append((method, path, run))
        return (200, talking) if path == "/api/chat/activity" else (200, {"stopped": True})
    monkeypatch.setattr(facet, "_faustus", faustus)
    for session, origin in (("a", {"kind": "person"}), ("c", {"kind": "app", "name": "kafka", "label": "Leer un papel"})):
        facet._run_said("faustus.turn.started", {"ts": time.time(), "data": {"id": session + ":1", "session_id": session, "origin": origin}})
    turns = wait_for(lambda: next((s["turns"] for s in [facet.build(wait=1)] if [t["id"] for t in s["turns"]] == ["b", "c"]), None), 8, .1) or []
    assert [(t["id"], t["who"], t["x"], t["state"], t.get("position")) for t in turns] == [("b", "you", "Una carta", "running", None), ("c", "kafka", "Leer un papel", "queued", 1)]
    queue = [{"id": str(i), "who": "kafka", "x": "Leer un papel", "since": 5.0 + i, "state": "queued", "position": i} for i in (3, 1, 2)] + [{"id": "9", "who": "you", "x": "", "since": 9.0, "state": "queued", "position": 4}]
    rows = facet._on_the_way([], [], [], {}, {}, queue, {}, set())
    assert [(r["id"], r["why"]["es"], r["do"]) for r in rows] == [("1", "3 en cola para Kafka: 1 por delante", []), ("9", "En cola: 4 por delante", ["stop"])]          # the same three times is one line
    assert facet.stop_run("c")["stopped"] and asked[-1] == ("POST", "/api/chat/stop/c", "r7") and not facet.stop_run("../x")["ok"]
    assert [t["id"] for t in facet.build()["turns"]] == ["b"]          # the list Faustus gave a moment ago still had it
    shot = facet.build()
    assert facet.say({**shot, "turns": [{**turns[1]}]})["es"].startswith("1 conversación espera a Faustus")          # waiting is not being at rest


def test_a_conversion_shows_on_its_way_and_where_it_came_from(family):  # noqa: F811
    add, new_hub = family
    reader = add("reader", READER)
    reader.put("article", "1", "Café", "# Uno")
    _slides(add)
    hub = new_hub()
    hub.facet("materials").refresh_all()
    made = tools.call(hub, "hub_convert", {"uri": "hoard://reader/article/1", "to": "deck"})
    assert made["ok"], made
    facet = hub.facet("live_map")
    row = wait_for(lambda: next((w for w in facet.build(wait=1)["way"] if w["state"] == "done"), None), 10, .1)
    assert row["path"] == ["reader", "slides"] and "→" not in row["x"] and row["why"]["es"].startswith("Hecho en")
    assert any(m["k"] == "made" and (m["a"], m["b"]) == ("reader", "slides") for m in facet.past.moves(time.time() - 600, time.time() + 1))
    assert http_free(hub, "/api/map/why", uri=row["u"])["way"] and tools.call(hub, "hub_map", {"about": "cafe"})["way"][0]["id"] == row["id"]


def test_what_waits_is_the_one_list_of_the_hub_with_its_answers(house, monkeypatch):
    from hoard_link.hub import waiting as w
    hub, _gate = house
    rows = [w.row("proposal:links/1", "proposal", {"es": "Cambios en una nota", "en": "Changes to a note"}, app="links", uri="hoard://links/note/1", at=time.time(), expires=time.time() + 3600, text={"es": "2 cambios", "en": "2 changes"},
                  actions=[w.action("keep", w.KEEP, "/api/x/decide", {"d": "keep"}), w.action("answer", {"es": "Contestar", "en": "Answer"}, "/api/x/decide", ask={"arg": "text", "label": {"es": "Qué", "en": "What"}})])]
    monkeypatch.setattr(hub.facet("night"), "waiting", lambda: rows, raising=False)
    facet = hub.facet("live_map")
    shot = wait_for(lambda: next((s for s in [facet.build(wait=1)] if s["waiting"]), None), 10, .1)
    mine = shot["waiting"][0]
    assert (mine["app"], mine["x"], mine["xl"]["en"], mine["kind"]["es"], mine["sub"]["en"]) == ("links", "Cambios en una nota", "Changes to a note", "Propuesta", "2 changes")
    assert [a["id"] for a in mine["do"]] == ["keep", "answer"] and mine["do"][1]["ask"]["arg"] == "text" and mine["until"]
    assert shot["places"]["links"]["waits"] == 1 and "1 cosa te espera" in shot["say"]["es"] and facet.now()["waits"] == 1
    assert http_free(hub, "/api/map/why", app="links")["text"]["es"] == "Cambios en una nota: 2 cambios"


def test_the_tool_answers_now_one_app_and_an_earlier_moment(house):
    hub, _gate = house
    hub.events.emit("hub.app.started", {"app": "kafka", "by": "ui"}, source="hub")
    now = tools.call(hub, "hub_map", {})
    assert now["ok"] and now["say"]["es"] and "floors" not in now
    assert tools.call(hub, "hub_map", {"about": "ledger"})["ok"]
    then = tools.call(hub, "hub_map", {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "minutes": 30})
    assert then["ok"] and [m["b"] for m in then["marks"]] == ["kafka"]
    assert tools.call(hub, "hub_map", {"about": "no-such-thing-at-all"})["text"]["en"].startswith("Nothing of it")


# ---- the page ---------------------------------------------------------------------------------------------------------------------

def test_the_page_its_stream_and_the_day_over_http(house):
    import urllib.request
    hub, _gate = house
    server = serve(hub)
    try:
        base, headers = hub.config.url, ui_headers(hub)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(base + "/map", timeout=10) as page:
            assert b"/ui/map.js" in page.read()
        assert http(base + "/api/map", headers=headers)[1]["ok"] and http(base + "/api/map/day?step=300", headers=headers)[1]["step"] == 300
        with opener.open(urllib.request.Request(base + "/api/map/stream", headers=headers), timeout=10) as stream:
            assert stream.readline() == b"event: all\n"
            first = json.loads(stream.readline().removeprefix(b"data: "))
            assert first["places"]["links"]["name"] and stream.readline() == b"\n"
            hub.call_app("ledger", "tx_find", {}, caller="kafka")
            seen = b""
            while b"event: moves" not in seen:
                seen = stream.readline()
            assert any(m["a"] == "kafka" and m["b"] == "ledger" for m in json.loads(stream.readline().removeprefix(b"data: ")))
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_windows_keep_their_place_and_light_goes_along_the_walls(tmp_path):
    (tmp_path / "house.mjs").write_text((UI / "map_house.js").read_text(encoding="utf-8"), encoding="utf-8")
    plan = [[{"id": w[0], "name": {}, "apps": list(w[-1])} for w in floor] for floor in HOUSE]
    (tmp_path / "check.mjs").write_text("""
import assert from 'node:assert';
import {layout, length, next, stretch, way} from './house.mjs';
const floors = %s, cellar = ['model', 'pc', 'spark1', 'spark2'], ids = floors.flatMap(f => f.flatMap(w => w.apps)).concat(cellar, ['faustus', 'hub', 'agora']);
for (const [W, H] of [[1100, 720], [1600, 900], [900, 560], [3300, 1700]]) for (const [focus, z] of [[null, 0], ['vulcan', 1], ['writer', .4], ['faustus', 1], ['model', 1], ['pc', .5]]) {
  const L = layout({floors, cellar, W, H, focus, z}), rects = ids.map(id => [id, L.rects[id]]);
  for (const [id, r] of rects) { assert(r, id); assert(r.w > 10 && r.h > 8, `${id} ${focus} ${W}x${H}: ${r.w}x${r.h}`); assert(r.x >= 0 && r.y >= 0 && r.x + r.w <= W + 1 && r.y + r.h <= H + 1, `${id} out of the house`); }
  for (const [a, p] of rects) for (const [b, q] of rects) if (a < b) assert(p.x + p.w <= q.x + .5 || q.x + q.w <= p.x + .5 || p.y + p.h <= q.y + .5 || q.y + q.h <= p.y + .5, `${a} over ${b} with ${focus} at ${z}`);
  if (focus && z === 1) { const o = L.rects[focus]; for (const [id, r] of rects) assert(id === focus || r.w * r.h < o.w * o.h, `${id} larger than the open one`); }
  for (const [a, b] of [['writer', 'cicero'], ['kafka', 'ledger'], ['hermes', 'web'], ['faustus', 'model'], ['vulcan', 'pc'], ['hyde', 'you'], ['links', 'talos']]) {
    const p = way(L, a, b); assert(p.length > 1, `${a} to ${b}`); p.forEach((q, i) => i && assert(Math.abs(q[0] - p[i - 1][0]) < .6 || Math.abs(q[1] - p[i - 1][1]) < .6, `${a} to ${b} cuts a corner`));
    const whole = stretch(p, 0, length(p), 0, 1); assert(Math.abs(whole.reduce((s, q) => s + Math.hypot(q.bx - q.ax, q.by - q.ay), 0) - length(p)) < 1);
  }
}
const calm = layout({floors, cellar, W: 1100, H: 720}); assert.equal(next(calm, 'writer', 'ArrowRight'), 'cicero'); for (const id of ids) for (const key of ['ArrowRight', 'ArrowDown']) { const to = next(calm, id, key); assert(to === null || to !== id); }
""" % json.dumps(plan), encoding="utf-8")
    done = subprocess.run(["node", str(tmp_path / "check.mjs")], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr[-1500:]
    (tmp_path / "light.mjs").write_text((UI / "map_light.js").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "pace.mjs").write_text("""
import assert from 'node:assert';
import {Pace} from './light.mjs';
const run = (cost, n = 800) => { const p = new Pace(); for (let i = 0; i < n; i++) p.add(cost(p.res)); return p.res; };
assert.equal(run(() => 16.7), 1);                                     // on time: every pixel
assert.equal(run(() => 33.4), 1);                                     // a screen of thirty pictures a second: fewer pixels do not help, so it gets them back
const weak = run(r => Math.max(16.7, 40 * r * r)); assert(weak >= .5 && weak < .8, String(weak));          // a weak GPU: as few as it needs
assert.equal(run(r => 90 * r * r), .5);                                // and never less than half
""", encoding="utf-8")
    done = subprocess.run(["node", str(tmp_path / "pace.mjs")], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr[-1500:]
    for name in ("map.js", "map_inside.js", "map_time.js", "map_light.js"):
        assert subprocess.run(["node", "--check", "--input-type=module"], input=(UI / name).read_text(encoding="utf-8"), capture_output=True, text=True, timeout=30).returncode == 0, name


def test_a_machine_that_stops_answering_is_said_first_with_what_lives_there(house, monkeypatch):
    hub, _gate = house
    facet, healthy = hub.facet("live_map"), {"ok": True}
    away = {"kafka", "faustus"}
    monkeypatch.setattr(hub.placement, "_refresh_urls_later", lambda: None)
    monkeypatch.setattr(hub.placement, "state", lambda: {"location": "sparks", "node": {"name": "Spark3", "ssh": "x"}, "job": {"running": False}})
    monkeypatch.setattr(hub.placement, "remote_health", lambda since=0: {"checked": time.time(), "ok": healthy["ok"], "apps": {a: {"service": "active", "http": "200", "healthy": True} for a in away}, "error": "" if healthy["ok"] else "timed out"})
    monkeypatch.setattr(hub.placement, "remote_app", lambda a: {"state": "running" if healthy["ok"] else "down", "where": "Spark3", "url": "", "detail": "", "checked": 1} if a in away else None)

    def shot():
        facet.sources.stale("apps")
        hub.invalidate_snapshot()
        return facet.build(wait=2)
    before = wait_for(lambda: next((s for s in [shot()] if s["places"]["kafka"]["where"] == "Spark3"), None), 10, .1)
    assert not any(t["k"] == "machine" for t in before["trouble"]) and next(m for m in before["machines"] if m["id"] == "spark3")["on"]
    healthy["ok"] = False
    after = wait_for(lambda: next((s for s in [shot()] if any(t["k"] == "machine" for t in s["trouble"])), None), 10, .1)
    lost = after["trouble"][0]
    assert lost["at"] == "Spark 3" and lost["apps"] == ["faustus", "kafka"] and abs(lost["since"] - time.time()) < 60
    assert after["say"]["es"].startswith("Spark 3 no responde desde las ") and "Faustus y Kafka" in after["say"]["es"]
    assert after["places"]["kafka"]["bad"]["short"]["en"] == "Not answering" and after["places"]["faustus"]["bad"]["at"] == "Spark 3"
    machine = next(m for m in after["machines"] if m["id"] == "spark3")
    assert machine["on"] is False and machine["lost"]["since"] == lost["since"]
