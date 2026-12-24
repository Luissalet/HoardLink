"""Everything that waits for the person, from every part of the Hub, in one list that knows how each one is answered."""

from __future__ import annotations

import time

import pytest

from hoard_link.hub import facets, tools
from hoard_link.hub import waiting as w

from ._hub_fakes import http, ui_headers, wait_for
from .test_proposals import family  # noqa: F401 - the fixture

NIGHT = {"ok": True, "ready_at": time.time() - 3600, "pieces": [
    {"id": "p_3f0c1a9b7e21", "state": "ready", "title": "Memoria del proyecto", "summary": "Con el presupuesto escrito", "thing": {"title": "Memoria", "app": "faustus", "uri": None, "url": "/documents/9c"},
     "preview": {"url": "/api/night/deliveries/p_3f0c1a9b7e21/preview", "image": "/api/night/deliveries/p_3f0c1a9b7e21/preview.png"}, "finished": time.time() - 7200, "proposal": None, "actions": ["keep", "discard", "continue"]},
    {"id": "p_000000000001", "state": "kept", "title": "Ya decidida"}],
    "questions": [{"id": "p_00000000000a", "title": "Carta al casero", "question": "¿A quién va dirigida?", "thing": {}}],
    "suggestion": {"id": "o_00000000000b", "state": "open", "text": {"es": "Grabaste la reunión y el viernes presentas.", "en": "You recorded the meeting."}, "action": {"es": "Preparar el borrador", "en": "Prepare the draft"}, "due": time.time() + 4 * 86400}}


@pytest.fixture
def desk(family, monkeypatch):  # noqa: F811
    """A Hub with two proposals; the night and the notices say what each test puts here."""
    hub, docs, p, asleep, live = family
    said = {"night": {"ok": True}, "sections": []}
    monkeypatch.setattr(hub.facet("night"), "deliveries", lambda night="": said["night"])
    monkeypatch.setattr(hub.facet("summaries"), "compose", lambda *a, **k: {"sections": said["sections"]})
    one = p.open("hoard://notes/note/1", "Mejora la lista", agent="faustus", changes=[{"path": "title", "after": "Compra"}, {"path": "text", "after": "Dos"}])["id"]
    p.ready(one, "Cambio el título y el texto")
    two = asleep.open("hoard://asleep/note/9", "Otra", changes=[{"path": "title", "after": "Despierta"}])["id"]
    asleep.ready(two)
    hub.said, hub.docs, hub.pids = said, docs, (one, two)
    return hub


def test_one_list_with_how_each_is_answered(desk):
    hub, now = desk, time.time()
    desk.said["night"] = {**NIGHT, "pieces": [*NIGHT["pieces"], {"id": "p_0000000000ff", "state": "ready", "title": "La misma propuesta", "proposal": {"app": "notes", "id": desk.pids[0]}, "actions": ["keep"]}]}
    desk.said["sections"] = [{"id": "due", "lines": [
        {"id": 7, "ids": [5, 7], "app": "phileas", "title": "Listo para recoger", "detail": "Hasta mañana", "ts": now, "expires": now + 3600, "url": "hoard://phileas/parcel/1", "thing": "hoard://phileas/parcel/1"},
        {"id": 8, "ids": [8], "app": "kafka", "title": "Caducado", "ts": now, "expires": now - 60}]}, {"id": "news", "lines": [{"id": 9, "ids": [9], "title": "No espera nada", "ts": now}]}]
    url, page = hub.config.url, ui_headers(hub)
    assert http(url + "/api/waiting")[0] == 401
    status, got = http(url + "/api/waiting", headers=page)
    rows = got["waiting"]
    assert status == 200 and [r["kind"] for r in rows] == ["notice", "question", "night", "proposal", "proposal", "suggestion"]          # what expires first, and the same changes only once
    assert got["counts"]["total"] == 6 and got["counts"]["expiring"] == 1 and got["counts"]["decisions"] == 7 and got["counts"]["by_app"]["notes"] == 1
    assert set(got["sources"].values()) == {"ok"} and {"agora", "capture", "materials", "night", "orders", "proposals", "shortcuts", "summaries", "world"} <= set(got["sources"])
    assert rows[0]["id"] == "notice:7" and rows[0]["actions"][0] == {"id": "done", "label": {"es": "Hecho", "en": "Done"}, "path": "/api/summary/act", "body": {"ids": [5, 7], "action": "done"},
                                                                  "undo": {"path": "/api/summary/act", "body": {"ids": [5, 7], "action": "undo"}}}
    piece = next(r for r in rows if r["kind"] == "night")
    assert piece["image"].endswith("/preview.png") and [a["id"] for a in piece["actions"]] == ["keep", "discard", "continue"] and piece["app_name"] == "Faustus"
    mine = next(r for r in rows if r["app"] == "notes")
    assert mine["n"] == 2 and mine["text"]["es"] == "2 cambios: Cambio el título y el texto" and mine["uri"] == "hoard://notes/note/1" and mine["kind_name"]["en"] == "Proposal"
    assert http(url + "/api/waiting?kind=proposal&app=asleep", headers=page)[1]["counts"]["total"] == 1
    assert http(url + "/api/waiting/count", headers=page)[1]["by_kind"]["proposal"] == 2


def test_an_answer_goes_to_its_owner_and_the_open_pages_hear_of_it(desk):
    hub, (one, _two) = desk, desk.pids
    waiting = hub.facet("waiting")
    assert len(waiting.rows()) == 2
    waiting._tell()
    before = hub.events.last_id
    out = tools.call(hub, "hub_waiting_act", {"id": f"proposal:notes/{one}", "action": "keep"})
    assert out["ok"] and hub.docs["1"] == {"title": "Compra", "text": "Dos"}
    assert [r["app"] for r in waiting.rows()] == ["asleep"]
    heard = wait_for(lambda: [e for e in hub.events.query(since_id=before, type="waiting.changed")], 5)
    assert heard and heard[-1]["data"]["total"] == 1
    assert waiting.act(f"proposal:notes/{one}", "keep")["reason"] == "gone" and waiting.act(f"proposal:asleep/{_two}", "no")["status"] == 400


def test_a_question_is_answered_with_what_the_person_writes(desk, monkeypatch):
    desk.said["night"], sent = NIGHT, []
    monkeypatch.setattr(desk.facet("night"), "_json", lambda method, path, body=None, timeout=30: sent.append((method, path, body)) or {"ok": True, "mark": {"id": "m_1"}})
    waiting = desk.facet("waiting")
    need = waiting.act("question:p_00000000000a", "answer")
    assert need["reason"] == "missing" and need["asks"]["label"]["es"] == "¿A quién va dirigida?"
    assert waiting.act("question:p_00000000000a", "answer", "A Remedios")["ok"]
    assert sent == [("POST", "/queue", {"answers": "p_00000000000a", "title": "Carta al casero", "instruction": "A Remedios"})]
    waiting.act("suggestion:o_00000000000b", "tonight")
    assert sent[-1][1:] == ("/suggestion/o_00000000000b/decide", {"decision": "order", "when": "tonight"})


def test_a_part_that_is_slow_or_fails_leaves_its_last_word(desk):
    hub, waiting = desk, desk.facet("waiting")

    class Slow(facets.Facet):
        id = "slow"
        wait, broken = 0.0, False

        def waiting(self):
            time.sleep(self.wait)
            if self.broken:
                raise RuntimeError("no")
            return [w.row("slow:1", "question", "Aún espera", app="hub")]

    slow = Slow(hub)
    hub.facets.append(slow)
    assert "slow:1" in [r["id"] for r in waiting.rows()]
    slow.wait, started = 3.0, time.monotonic()
    waiting._last["slow"] = (0.0, *waiting._last["slow"][1:])
    late = waiting.list()
    assert time.monotonic() - started < 2.5 and late["sources"]["slow"] == "late" and "slow:1" in [r["id"] for r in late["waiting"]]
    assert wait_for(lambda: "slow" not in waiting._running, 6)
    slow.wait, slow.broken = 0.0, True
    waiting._last["slow"] = (0.0, *waiting._last["slow"][1:])
    broken = waiting.list()
    assert broken["sources"]["slow"] == "error" and len(broken["waiting"]) == 3


def test_parts_that_name_their_answers_in_one_word(desk, monkeypatch):
    hub, waiting = desk, desk.facet("waiting")
    monkeypatch.setattr(hub.facet("shortcuts"), "waiting", lambda: [{"id": "shortcut:r1", "kind": "shortcut", "app": "cicero", "uri": "", "title": "Resumen del viernes", "text": w.both("Sale una presentación"),
                                                                     "at": "2026-12-21T20:00:00Z", "expires": None, "actions": ["keep", "discard"], "ref": "r1", "href": "#hub/shortcuts?run=r1"}])
    orders = hub.facet("orders")
    ref = {"order": "o1", "piece": "a", "title": "Odila", "url": "/#orders/o1"}
    monkeypatch.setattr(orders, "waiting", lambda: [{"id": "order:o1:a", "kind": "piece", "app": "hub", "uri": None, "title": "Retrato", "text": w.both("Retrato, de «Odila»"), "at": 5.0, "expires": None, "type": "image", "actions": ["keep", "change"], "ref": ref},
                                                    {"id": "order:o1:b", "kind": "question", "app": "hub", "uri": None, "title": "Voz", "text": w.both(""), "at": 5.0, "expires": None, "type": "audio", "actions": ["answer"], "ref": {**ref, "piece": "b"}}])
    monkeypatch.setattr(orders, "order", lambda _id: {"pieces": [{"id": "b", "asks": [{"arg": "voice", "label": {"es": "Voz", "en": "Voice"}, "options": ["grave"]}]}]})
    by = {r["id"]: r for r in waiting.rows(fresh=True)}
    assert by["shortcut:r1"]["actions"][0]["body"] == {"run": "r1", "decision": "keep"} and by["shortcut:r1"]["open"] == "#hub/shortcuts?run=r1" and by["shortcut:r1"]["at"] == 1797883200.0
    assert by["order:o1:a"]["actions"][1] == {"id": "change", "label": {"es": "Así no", "en": "Not like this"}, "path": "/api/orders/decide", "body": {"id": "o1", "pieces": ["a"], "decision": "change"},
                                              "ask": {"arg": "note", "label": {"es": "Qué tiene que cambiar", "en": "What has to change"}}}
    sent = []
    monkeypatch.setattr(orders, "answer", lambda args: sent.append(args) or {"ok": True})
    assert waiting.act("order:o1:b", "answer", "grave")["ok"] and sent == [{"id": "o1", "piece": "b", "args": {"voice": "grave"}}]


def test_what_is_at_the_door_and_conversions_that_lack_a_detail(desk, monkeypatch):
    hub, waiting = desk, desk.facet("waiting")
    monkeypatch.setattr(hub.facet("materials").runner, "conversions", lambda limit=20: {"conversions": [
        {"id": "mat-1", "state": "needs_input", "title": "Capítulo 3 → Audio", "to": "audio", "from": {"uri": "hoard://writer/chapter/3"}, "updated": "2026-12-21T20:00:00Z", "asks": [{"arg": "voice", "label": {"es": "Voz", "en": "Voice"}}]},
        {"id": "mat-2", "state": "needs_confirm", "title": "Factura → Tabla", "to": "table", "updated": "2026-12-21T20:00:00Z"}, {"id": "mat-3", "state": "done", "title": "Hecha", "to": "deck"}]})
    entry = hub.facet("capture").add({"text": "Llamar a Remedios por lo del estor", "wait": 5})
    rows = {r["id"]: r for r in waiting.rows(fresh=True)}
    assert rows["conversion:mat-1"]["text"]["es"] == "Falta un dato: Voz" and rows["conversion:mat-1"]["actions"][0]["ask"]["arg"] == "args.voice"
    assert rows["conversion:mat-2"]["actions"][0]["body"] == {"id": "mat-2", "confirm": True} and "conversion:mat-3" not in rows
    door = rows[f"capture:{entry['ids'][0]}"]
    assert door["kind"] == "capture" and door["actions"][-1]["path"] == "/api/capture/discard" and door["open"].startswith("/capture?id=")
    assert waiting.act(door["id"], "discard").get("ok") and door["id"] not in [r["id"] for r in waiting.rows(fresh=True)]
