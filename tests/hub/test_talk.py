"""The microphone's side of the Hub: a spoken turn, the plan on the screen, doing it and taking it back."""
from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from hoard_link.hub import contract, talk as talk_module
from hoard_link.hub.agenda_store import AgendaStore as Book
from hoard_link.hub.facets import Facet, Reply, Request
from hoard_link.hub.talk import TalkFacet, day_name, listed, names_in, two

NOW = datetime(2026, 12, 22, 10, 0)      # a Tuesday
CHAPTER = {"uri": "hoard://writer/chapter/7", "title": "La casa del puerto", "type": "text", "app": "writer", "app_name": "Writer"}
CASE = {"uri": "hoard://vulcan/model/2", "title": "Carcasa del sensor", "type": "mesh", "app": "vulcan", "app_name": "Vulcan"}
LID = {"uri": "hoard://vulcan/model/3", "title": "Tapa del sensor", "type": "mesh", "app": "vulcan", "app_name": "Vulcan"}


def step(do, thing=None, path=None, body=None, **more):
    return {"do": do, "does": two(f"{do} es", f"{do} en"), "sure": 1, **({"with": thing} if thing else {}), **({"start": {"path": path, "body": body or {}}} if path else {}), **more}


KEEP = step("keep", CHAPTER, "/api/proposals/writer/p1/decide", {"keep": "all"})
DROP = step("discard", CASE, "/api/night/deliveries/p_000000000001/decide", {"decision": "discard", "reason": "es gruesa"}, reason="es gruesa", others=[LID])


class House(Facet):
    """The rest of the Hub: it answers the routes a plan calls and writes down what it was asked."""

    id = "house"

    def __init__(self, hub):
        super().__init__(hub)
        self.asked, self.answers = [], {}

    def post(self, req):
        if req.path.startswith("/api/talk"):
            return None
        self.asked.append((req.path, req.body))
        return self.answers.get(req.path, {"ok": True, "kept": ["p1-1"]})


@pytest.fixture
def house(tmp_path):
    parts = {}
    hub = SimpleNamespace(config=SimpleNamespace(data_dir=str(tmp_path), url="http://127.0.0.1:1/"), events=SimpleNamespace(emit=lambda *_, **__: None), apps=[SimpleNamespace(id="kafka", name="Kafka's Hoard")], facet=parts.get, facets=[],
                          get=lambda app: SimpleNamespace(id="boltagon", name="Boltagon", url="http://127.0.0.1:1", token_file="") if app == "boltagon" else None,
                          _listening=lambda app: True, reachable=lambda app: app)
    hub.parts = parts
    house = House(hub)
    talk = TalkFacet(hub, now=lambda: NOW)
    parts["talk"] = talk
    hub.facets = [talk, house]
    house.talk = talk
    house.understands = lambda *steps: parts.update(can=SimpleNamespace(say=lambda text, selected=(), rows=(): {"ok": True, "steps": [dict(s) for s in steps]}, rank=lambda text, options: [float(text.split()[-1] in o["title"]["es"].lower()) for o in options]))
    return house


def agenda(house, *items):
    house.hub.parts["today"] = SimpleNamespace(agenda=lambda a, b: {"items": [i for i in items if a.isoformat() <= i["start"][:10] <= b.isoformat()]})


def ask(house, path, body=None, caller="ui"):
    return house.talk.post(Request("POST", "/api/talk/" + path, {}, body or {}, lambda: caller, lambda: False, {}))


def test_a_plan_waits_for_a_yes_and_goes_back_in_one(house):
    house.understands(KEEP, DROP)
    plan = ask(house, "read", {"text": "conserva lo del capítulo y descarta la carcasa"})["plan"]
    assert plan["confirm"] and plan["ready"] and house.asked == []
    assert [s["title"]["es"] for s in plan["steps"]] == ["keep es", "discard es"] and plan["steps"][1]["detail"]["es"] == "Vulcan, porque es gruesa"
    assert plan["say"].endswith("¿Lo hago?")
    done = ask(house, "do", {"plan": plan["id"]})
    assert done["ok"] and done["undo"] and done["said"]["es"] == "Conservado: La casa del puerto. Descartado: Carcasa del sensor"
    assert house.asked == [("/api/proposals/writer/p1/decide", {"keep": "all"}), ("/api/night/deliveries/p_000000000001/decide", {"decision": "discard", "reason": "es gruesa"})]
    assert ask(house, "do", {"plan": plan["id"]}) == done and len(house.asked) == 2          # the same yes twice, after a lost answer
    assert ask(house, "undo")["undone"] == 2
    assert house.asked[2:] == [("/api/night/deliveries/p_000000000001/decide", {"decision": "undo"}), ("/api/proposals/writer/p1/undo", {})]
    assert ask(house, "undo")["code"] == "nothing"


def test_part_of_a_plan_and_another_of_the_things_it_could_be(house):
    house.understands(KEEP, step("tray", CASE, "/api/tray/add", {"items": [{"uri": CASE["uri"]}]}, others=[LID]))
    plan = ask(house, "read", {"text": "…"})["plan"]
    done = ask(house, "do", {"plan": plan["id"], "steps": [2], "choose": {"2": 0}})
    assert house.asked == [("/api/tray/add", {"items": [{"uri": LID["uri"]}]})] and done["said"]["es"] == "En la bandeja: Tapa del sensor"
    ask(house, "undo", {"plan": plan["id"]})
    assert house.asked[-1] == ("/api/tray/remove", {"uri": LID["uri"]})


def test_what_fails_is_said_and_the_rest_is_done(house):
    house.understands(KEEP, step("mode", None, "/api/modes/set", {"id": "escribir"}))
    house.answers["/api/proposals/writer/p1/decide"] = {"ok": True, "kept": [], "stale": ["p1-1"]}
    house.answers["/api/modes/set"] = {"ok": True, "changed": True, "from": "taller"}
    plan = ask(house, "read", {"text": "…"})["plan"]
    done = ask(house, "do", {"plan": plan["id"]})
    assert not done["ok"] and done["said"]["es"] == "mode es. No se pudo: keep es (lo de debajo ha cambiado)"
    ask(house, "undo")
    assert house.asked[-1] == ("/api/modes/set", {"id": "taller"})


def test_looking_and_asking_wait_for_nobody(house):
    house.understands(step("open", CHAPTER), step("ask", text="¿Qué le falta?"))
    plan = ask(house, "read", {"text": "…"})["plan"]
    assert not plan["confirm"] and plan["steps"][1]["detail"]["es"] == "¿Qué le falta?"
    assert [r.get("page") for r in ask(house, "do", {"plan": plan["id"]})["results"]] == [True, True] and house.asked == []


def test_nobody_understands_sentences_yet_and_faustus_gets_them(house):
    plan = ask(house, "read", {"text": "  haz algo   raro "})["plan"]
    assert plan["steps"][0]["do"] == "ask" and plan["steps"][0]["detail"]["es"] == "haz algo raro"
    silence = ask(house, "read", {"text": " "})["plan"]
    assert silence["steps"][0]["title"]["es"] == "No he oído nada" and not silence["ready"] and not silence["confirm"]
    house.understands({"do": "missing", "name": "la bisagra"})
    assert "la bisagra" in ask(house, "read", {"text": "conserva la bisagra"})["plan"]["say"]


def test_short_answers(house):
    agenda(house, {"title": "Pasar la ITV", "start": "2026-12-23", "kind": "deadline", "url": "hoard://kafka/deadline/1", "app": "kafka"},
           {"title": "Dentista", "start": "2026-12-23T17:00:00", "kind": "other", "app": "people"}, {"title": "Póliza del coche", "start": "2027-01-03", "kind": "renewal", "app": "kafka"},
           {"title": "Filamento gris", "start": "2026-12-24", "kind": "delivery", "app": "hermes"})

    def said(about, when=None, **more):
        house.understands({"do": "answer", "about": about, "when": when, **more})
        plan = ask(house, "read", {"text": "?"})["plan"]
        assert not plan["confirm"]
        return plan["steps"][0]["title"]["es"], plan["steps"][0]["lines"]

    week = {"from": "2026-12-22", "to": "2026-12-27", "name": "week"}
    text, lines = said("due", week)
    assert text == "Caduca 1 cosa: Pasar la ITV, mañana." and lines[0]["uri"] == "hoard://kafka/deadline/1"
    assert said("agenda", {"from": "2026-12-23", "to": "2026-12-23", "name": "tomorrow"})[0] == "Mañana tienes 2 cosas: Pasar la ITV; Dentista, a las 17:00."
    assert said("agenda", {"from": "2026-12-23", "to": "2026-12-23", "name": "tomorrow", "part": "afternoon"})[0] == "Mañana tienes 1 cosa: Dentista, a las 17:00."
    assert said("agenda", {"from": "2026-12-25", "to": "2026-12-25", "name": "day"})[0] == "No tienes nada el viernes."
    assert said("parcels", week)[0] == "Llega 1 paquete: Filamento gris, el jueves."
    assert said("when", subject="póliza coche")[0] == "Póliza del coche: el 3 de enero de 2027."
    assert said("when", subject="vuelo")[0].startswith("No encuentro la fecha")
    assert said("pending")[0] == "No hay nada por decidir."
    assert said("working")[0] == "No hay nada en marcha."
    assert "Conserva lo del capítulo" in said("help")[0]


def test_what_waits_for_a_decision_and_its_changes(house):
    house.hub.parts["proposals"] = SimpleNamespace(
        list=lambda args: {"proposals": [{"id": "p1", "app": "writer", "app_name": "Writer", "title": "La casa del puerto", "uri": CHAPTER["uri"], "counts": {"pending": 2}},
                                         {"id": "p2", "app": "cicero", "title": "Ya decidida", "counts": {"pending": 0}}]},
        one=lambda app, id_: {"ok": True, "changes": [{"n": 1, "status": "pending", "label": "Párrafo 3", "reason": "La lluvia ya estaba"}, {"n": 2, "status": "kept"}]})
    house.hub.parts["night"] = SimpleNamespace(deliveries=lambda: {"ok": True, "pieces": [{"id": "p_1", "state": "ready", "title": "Memoria", "thing": {"app": "faustus", "app_name": "Faustus"}}, {"id": "p_2", "state": "kept"}]})
    house.understands({"do": "answer", "about": "pending"})
    assert ask(house, "read", {"text": "?"})["plan"]["steps"][0]["title"]["es"] == "Hay 2 cosas por decidir: La casa del puerto y Memoria."
    house.understands({"do": "answer", "about": "changes", "with": CHAPTER})
    answer = ask(house, "read", {"text": "?"})["plan"]["steps"][0]
    assert answer["title"]["es"] == "1 cambio en «La casa del puerto»: La lluvia ya estaba." and answer["lines"][0]["title"] == "1. Párrafo 3"
    names = house.talk.names({"selected": []})
    assert names[:2] == ["Memoria", "Conserva"] and "Kafka" in names and "caduca" in names


def test_what_is_not_found_shows_what_looks_like_it(house):
    lost = {"do": "missing", "why": "nowhere", "name": "contrato de la marca", "changes_data": False, "with": None, "others": []}
    house.understands(lost)
    assert ask(house, "read", {"text": "?"})["plan"]["steps"][0]["title"]["es"] == "No encuentro «contrato de la marca»"
    house.hub.parts["find"] = SimpleNamespace(find=lambda q, limit: {"things": [{"title": "Contrato de la Barca", "uri": "hoard://kafka/document/1", "app": "kafka", "app_name": "Kafka", "score": 0.6}, {"title": "Otra", "uri": "hoard://kafka/document/2", "score": 0.1}]})
    step_ = ask(house, "read", {"text": "?"})["plan"]["steps"][0]
    assert step_["do"] == "answer" and step_["title"]["es"] == "No encuentro «contrato de la marca». Se parecen:" and [x["title"] for x in step_["lines"]] == ["Contrato de la Barca"]


def test_a_notice_is_not_something_to_decide(house):
    base = {"text": "", "app_name": "Hub", "uri": "", "n": 1, "ref": {}, "at": 0, "expires": None, "app": "hub"}
    house.hub.parts["waiting"] = SimpleNamespace(rows=lambda: [{**base, "id": "n1", "kind": "notice", "title": "Te lo recuerdo mañana, 10:00"}, {**base, "id": "p1", "kind": "proposal", "title": "Contrato de la Barca"}])
    house.understands({"do": "answer", "about": "pending"})
    assert ask(house, "read", {"text": "?"})["plan"]["steps"][0]["title"]["es"] == "Hay 1 cosa por decidir: Contrato de la Barca."


def test_after_a_question_the_answers_come_first(house, monkeypatch):
    sent = []
    monkeypatch.setattr(contract, "app_request", lambda app, method, path, body=None, *, timeout=5.0: sent.append(body) or (201, {"turn_id": "b" * 32, "encoding": "adpcm", "max_seconds": 180}))
    ask(house, "turn", {"encoding": "adpcm", "answer": True})
    ask(house, "turn", {"encoding": "adpcm"})
    first, second = ([w for w in body["vocabulary"]] for body in sent if body and "vocabulary" in body)
    assert first[:3] == ["Sí", "No", "Vale"] and "Kafka" in first and "Vale" not in second


def test_the_recogniser_is_given_names_and_not_sentences():
    given = {"Falta comprar filamento brillante": [], "Clara Montes": ["Clara Montes"], "El faro de Nereida": ["Nereida"], "Memoria": ["Memoria"],
             "Factura de la luz de Valdehierro, marzo": ["Valdehierro"], "Reunión con Clara de la Montaña el viernes": ["Clara de la Montaña"],
             "Carcasa del sensor X1C": ["X1C"], "Marta Olmedo y su casa": ["Marta Olmedo"], "": [""]}
    assert {title: names_in(title) for title in given} == given


@pytest.fixture
def calendar(house, tmp_path):
    book = Book(str(tmp_path), clock=lambda: NOW.timestamp())
    told = []
    house.hub.parts["agenda"] = SimpleNamespace(book=book, today=SimpleNamespace(lang=lambda: "es"))
    house.hub.parts["notify"] = SimpleNamespace(send=lambda title, body, **more: told.append((title, body, more["topic"])) or {"ok": True})
    yield book, told
    book.close()


def test_a_reminder_is_in_the_calendar_is_told_once_and_can_be_taken_back(house, calendar):
    book, told = calendar
    remind = step("remind", None, "/api/talk/remind", {"text": "llamar al gestor", "at": "2026-12-22T12:30"}, text="llamar al gestor", at="2026-12-22T12:30")
    house.hub.facets = [house.talk, house]
    house.understands(remind)
    plan = ask(house, "read", {"text": "…"})["plan"]
    assert plan["steps"][0]["detail"]["es"] == "hoy, 12:30"
    assert ask(house, "do", {"plan": plan["id"]})["undo"]
    event, = book.events_between(NOW.date(), NOW.date())
    assert event["title"] == "Llamar al gestor" and event["kind"] == "task" and event["start"][11:16] == "12:30" and not event["busy"]
    assert house.talk.tick() == 0 and house.talk._next > 0
    later = TalkFacet(house.hub, now=lambda: datetime(2026, 12, 22, 13, 0))        # the Hub was off at half past twelve
    assert later.tick() == 1 and later.tick() == 0 and told == [("Llamar al gestor", "Era para las 12:30", "reminder")]
    ask(house, "undo")
    path, body = house.asked[-1]
    assert path == "/api/agenda/undo" and book.undo_steps(body["undo"]) == [{"do": "drop", "id": event["id"].split(":")[2]}]
    house.understands({"do": "remind", "text": "pagar la póliza"})
    plan = ask(house, "read", {"text": "…"})["plan"]
    assert not plan["ready"] and plan["steps"][0]["detail"]["es"] == "Falta cuándo"


def test_what_was_said_without_a_connection(house, calendar, monkeypatch):
    book, told = calendar
    heard = {"text": "…"}
    monkeypatch.setattr(contract, "app_request", lambda app, method, path, body=None, *, timeout=5.0:
                        (201, {"turn_id": "a" * 32, "encoding": "adpcm", "max_seconds": 180}) if path == "/api/speech/turns" else (200, {"text": heard["text"] if body["final"] else "", "ms": 9.0, "audio_ms": 1000}))
    remind = step("remind", None, "/api/talk/remind", {"text": "llamar al gestor", "at": "2026-12-22T12:30"}, text="llamar al gestor", at="2026-12-22T12:30")

    def later(text, *steps, said="2026-12-22T08:00:00"):
        heard["text"] = text
        house.understands(*steps)
        return ask(house, "later", {"pieces": ["AAAA", "AAAA"], "said_at": said})

    assert TalkFacet._said_at(Request("POST", "/", {}, {"said_at": "2026-12-01T08:00:00Z"}, None, None, None)).astimezone(timezone.utc).hour == 8
    monkeypatch.setattr(TalkFacet, "_said_at", staticmethod(lambda req: datetime.fromisoformat(req.body["said_at"]) if req.body.get("said_at") else None))

    got = later("conserva lo del capítulo y recuérdame llamar al gestor", KEEP, remind)
    assert got["waits"] == 1 and got["done"]["said"]["es"].startswith("Te lo recuerdo") and house.asked == []          # what decides waits for a yes
    assert told == [("Te lo recuerdo hoy, 12:30. Espera tu sí", heard["text"], "reminder")]
    row, = house.talk.waiting()
    assert row["title"] == heard["text"] and [a["id"] for a in row["actions"]] == ["do", "discard"] and row["at"] == datetime(2026, 12, 22, 8).timestamp()
    again = TalkFacet(house.hub, now=lambda: NOW)                                                                       # it survives a restart
    assert again.waiting() == [row] and again.do(row["actions"][0]["body"])["ok"] and again.waiting() == []
    assert house.asked == [("/api/proposals/writer/p1/decide", {"keep": "all"})]
    later("descarta la carcasa", DROP)
    row = house.talk.waiting()[-1]
    assert ask(house, "forget", row["actions"][1]["body"])["ok"] and not ask(house, "forget", {"plan": "s_no"})["ok"]
    later("la bisagra tiene que ser de latón", {"do": "ask", "text": "la bisagra tiene que ser de latón"})
    assert house.asked[-1] == ("/api/capture/add", {"text": "la bisagra tiene que ser de latón", "source": "voice"})
    asked = len(house.asked)
    later("¿qué hay en la bandeja?", {"do": "answer", "about": "tray"})
    assert told[-1][:2] == ("La bandeja está vacía.", "¿qué hay en la bandeja?")
    later("abre el capítulo", step("open", CHAPTER))                                                                    # too late to look at it
    assert len(house.asked) == asked and told[-1][0] == "La bandeja está vacía."
    now = later("conserva lo del capítulo", KEEP, said="2026-12-22T09:59:50")                                            # the connection came back at once
    assert now["plan"]["confirm"] and "late" not in now
    assert ask(house, "later", {"pieces": []})["status"] == 400


def test_yesterdays_tomorrow_is_today(house):
    asked = []
    house.hub.parts["can"] = SimpleNamespace(say=lambda text, selected=(), rows=(), now=None: asked.append(now) or {"steps": []})
    then = datetime(2026, 12, 21, 20, 0)
    house.talk.read("recuérdamelo mañana", {"at": then})
    house.talk.read("recuérdamelo mañana", {})
    assert asked == [then, None]


def test_choosing_another_thing_never_does_it_to_the_first(house):
    lid = {**LID, "start": {"path": "/api/night/deliveries/p_000000000002/decide", "body": {"decision": "discard"}}}
    house.understands(step("discard", CASE, "/api/night/deliveries/p_000000000001/decide", {"decision": "discard"}, others=[lid, CHAPTER], sure=False))
    plan = ask(house, "read", {"text": "descarta la tapa"})["plan"]
    assert ask(house, "do", {"plan": plan["id"], "choose": {"1": 0}})["ok"] and house.asked == [("/api/night/deliveries/p_000000000002/decide", {"decision": "discard"})]
    plan = ask(house, "read", {"text": "descarta la tapa"})["plan"]
    done = ask(house, "do", {"plan": plan["id"], "choose": {"1": 1}})               # nothing says how to do it with this one
    assert not done["ok"] and "no sé hacerlo con esa" in done["said"]["es"] and len(house.asked) == 1


def test_what_could_be_another_thing_is_asked_first(house):
    house.understands(step("open", CASE, "/api/open", {"uri": CASE["uri"]}, others=[LID], sure=False))
    assert ask(house, "read", {"text": "abre lo del sensor"})["plan"]["confirm"]
    house.understands(step("open", CASE, "/api/open", {"uri": CASE["uri"]}, others=[LID]))
    assert not ask(house, "read", {"text": "abre la carcasa del sensor"})["plan"]["confirm"]


def test_a_reminder_counted_from_the_date_of_a_thing(house, calendar):
    agenda(house, {"title": "Póliza del coche", "start": "2027-01-03", "kind": "renewal", "app": "kafka", "url": "hoard://kafka/deadline/9"})
    house.understands(step("remind", {"uri": "hoard://kafka/deadline/9", "title": "Póliza del coche"}, "/api/talk/remind", {"text": "La póliza"}, text="La póliza", before={"days": 2}))
    plan = ask(house, "read", {"text": "recuérdame la póliza dos días antes"})["plan"]
    assert plan["ready"] and plan["steps"][0]["detail"]["es"] == "el 1 de enero de 2027, 09:00"
    ask(house, "do", {"plan": plan["id"]})
    assert calendar[0].events_between(date(2027, 1, 1), date(2027, 1, 1))[0]["start"][:16] == "2027-01-01T09:00"


def test_what_faustus_has_to_do_opens_his_conversation(house):
    house.understands(step("convert", CHAPTER, "/api/can/start", {"id": "tool:x", "uri": CHAPTER["uri"]}), step("convert", CASE, "/api/can/start", {"id": "route:y", "uri": CASE["uri"]}))
    plan = ask(house, "read", {"text": "…"})["plan"]
    house.answers["/api/can/start"] = {"ok": True, "state": "open", "act": "ask", "text": "Traduce el capítulo"}
    assert ask(house, "do", {"plan": plan["id"], "steps": [1]})["results"][0]["ask"] == "Traduce el capítulo"
    plan = ask(house, "read", {"text": "…"})["plan"]
    house.answers["/api/can/start"] = {"ok": True, "id": "c_1", "state": "running"}
    assert ask(house, "do", {"plan": plan["id"], "steps": [2]})["results"][0]["job"] == "c_1"


def test_a_question_from_somebody_who_is_not_looking(house):
    assert ask(house, "ask", {"text": "¿cuánto he gastado en luz?", "selected": [CASE]})["said"]["es"].startswith("Se lo dejo a Faustus")
    assert house.asked == [("/api/night/queue", {"instruction": "¿cuánto he gastado en luz?", "when": "now", "source": "talk", "uri": CASE["uri"], "title": CASE["title"]})]
    house.answers["/api/night/queue"] = {"ok": False, "status": 503, "error": "Faustus está parado / Faustus is stopped"}
    off = ask(house, "ask", {"text": "¿cuánto he gastado en luz?"})
    assert off["status"] == 503 and off["error"]["es"] == "Faustus está parado" and ask(house, "ask", {})["status"] == 400


def test_shopping_goes_to_the_kitchen_and_comes_out(house):
    calls = []
    house.hub.get = lambda app: SimpleNamespace(id="cookhoard", url="x") if app == "cookhoard" else None
    house.hub.call_app = lambda app, tool, args, **_: calls.append((tool, args)) or {"ok": True, "result": {"items": [{"ingredient_id": "leche"}]}}
    house.understands(step("shopping", None, "/api/talk/shopping", {"items": [{"name": "leche", "qty": "2"}, {"name": "huevos"}]}))
    plan = ask(house, "read", {"text": "…"})["plan"]
    assert plan["steps"][0]["detail"] == two("2 leche y huevos", "2 leche and huevos")
    assert ask(house, "do", {"plan": plan["id"]})["said"]["es"] == "Añadido a la compra"
    ask(house, "undo")
    assert calls == [("shopping_add_lines", {"items": [{"name": "leche", "qty": 2}, {"name": "huevos"}]}), ("shopping_remove", {"ingredient_id": "leche"})]


def test_a_spoken_turn_from_the_first_piece_to_the_plan(house, monkeypatch):
    sent = []

    def boltagon(app, method, path, body=None, *, timeout=5.0):
        sent.append((method, path, body))
        if path == "/api/speech/turns":
            return 201, {"turn_id": "a" * 32, "encoding": body["encoding"], "max_seconds": 180}
        return 200, {"text": "abre el capítulo" if body["final"] else "abre el", "final": body["final"], "ms": 9.0, "audio_ms": 1000}

    monkeypatch.setattr(contract, "app_request", boltagon)
    house.understands(step("open", CHAPTER))
    opened = ask(house, "turn", {"encoding": "adpcm", "selected": [CASE], "rows": [{"id": "x", "title": "Marcar pagado", "run": "no"}]}, caller="kafka")
    assert opened == {"ok": True, "turn": "a" * 32, "encoding": "adpcm", "max_seconds": 180} and "Kafka" in sent[0][2]["vocabulary"] and "la bandeja" in sent[0][2]["vocabulary"]
    assert ask(house, f"turn/{'a' * 32}/audio", {"seq": 0, "data_base64": "AAAA"})["text"] == "abre el"
    last = ask(house, f"turn/{'a' * 32}/audio", {"seq": 1, "final": True})
    assert last["text"] == "abre el capítulo" and last["plan"]["steps"][0]["do"] == "open" and last["plan"]["spoken"]
    assert ask(house, f"turn/{'a' * 32}/audio", {"seq": 1, "final": True})["plan"]["id"] == last["plan"]["id"]
    assert ask(house, f"turn/{'b' * 32}/audio", {"seq": 0})["code"] == "gone"
    ask(house, "turn", {"dictate": True})
    assert "plan" not in ask(house, f"turn/{'a' * 32}/audio", {"seq": 0, "final": True})


def test_without_boltagon_it_says_what_to_do(house, monkeypatch):
    monkeypatch.setattr(contract, "app_request", lambda *_, **__: (None, {"error": "refused"}))
    assert ask(house, "turn")["error"]["es"] == "Boltagon está apagado"
    house.hub.get = lambda app: None
    assert ask(house, "turn")["status"] == 503 and house.talk.status()["listen"]["state"] == "no_voice"
    assert ask(house, "turn", caller=None)["status"] == 401


def test_the_answer_as_sound(house, monkeypatch):
    monkeypatch.setattr(contract, "app_request", lambda app, method, path, body=None, *, timeout=5.0: (200, {"lines": [{"clip": "c" * 40}]}))
    house.hub.parts["materials"] = SimpleNamespace(fetch=lambda app, src, timeout: (200, {"content-type": "audio/wav"}, b"RIFF") if "c" * 40 in src else (404, {}, b""))
    got = ask(house, "speech", {"text": "Mañana tienes una cosa."})
    assert isinstance(got, Reply) and got.body == b"RIFF" and got.content_type == "audio/wav"


def test_days_and_lists_as_people_say_them():
    today = date(2026, 12, 22)
    assert [day_name(date(2026, 12, d), today, "es") for d in (21, 22, 23, 24)] == ["ayer", "hoy", "mañana", "el jueves"]
    assert day_name(date(2027, 1, 3), today, "en") == "on 3 January 2027"
    assert listed(["agua", "hielo", "ideas"], "es") == "agua, hielo e ideas" and listed(["pan", "hielo"], "es") == "pan y hielo"
    assert talk_module.TalkFacet.tools()[0]["name"] == "hub_talk"


def test_that_the_button_talks_is_told_once_in_a_lifetime(house):
    house.talk._voice_app = lambda: None
    assert house.talk.status()["told"] is False
    assert house.talk.told() == {"ok": True} and house.talk.status()["told"] is True
    assert TalkFacet(house.hub, now=lambda: NOW).status()["told"] is True                                # also after a restart
