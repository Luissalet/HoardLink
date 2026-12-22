"""What a sentence said out loud asks for: several orders at once, names as they are heard, questions, and nothing done."""

from __future__ import annotations

from datetime import datetime

import pytest

from hoard_link import fam_materials as fm
from hoard_link.hub import can_plans as cp
from hoard_link.hub.can_say import Around, Waits, understand, when_of
from hoard_link.hub.can_things import rank
from hoard_link.hub.say_words import Item, Names

from ._hub_fakes import http, ui_headers
from .test_can import THINGS, UP, _catalogue, house  # noqa: F401 - the running apps
from .test_materials import family  # noqa: F401

NOW = datetime(2026, 12, 22, 9, 0)                                             # a Tuesday
CAT = _catalogue()
SELECTED = THINGS[1]


def _proposal(id_, app, title, label, changes, name=""):
    path = f"/api/proposals/{app}/{id_}/decide"
    return Waits(id_, "proposal", title, app, name or app.title(), f"hoard://{app}/x/{id_}", "", label, changes, ways={"keep": (path, {"keep": "all"}), "discard": (path, {"discard": "all"})})


def _piece(id_, title, label):
    return Waits(id_, "night", title, "faustus", "Faustus", "", "", label, ways={d: (f"/api/night/deliveries/{id_}/decide", {"decision": d}) for d in ("keep", "discard", "continue")})


WAITS = [_proposal("chapter", "book", "Capítulo 7. La casa del puerto", "Capítulo", 5), _proposal("cover", "slides", "Portada de la web", "Presentación", 3, "Vitruvius"),
         _piece("case", "Carcasa del sensor", "Pieza"), _piece("memo", "Memoria del proyecto", "Documento"), _piece("letter", "Carta al casero", "Carta Letter")]
APPS = [{"id": "book", "name": "Kafka's Hoard", "also": ["Scheherazade"]}, {"id": "workshop", "name": "Phidias's Hoard"}, {"id": "slides", "name": "Vitruvius's Hoard"}]
MODES = [{"id": "escribir", "names": ("Escribir", "Write")}, {"id": "jugar", "names": ("Jugar", "Play")}, {"id": "todo", "names": ("Todo", "Everything")}]


def _plans(text, uri):
    asked = cp.read(text, NOW.date())
    things = [t for t in THINGS if t["uri"] == uri] if uri else rank(CAT, asked, THINGS)
    found = CAT.plan(asked, things, status=lambda a: UP, latest=lambda wants, n: [t for t in THINGS if t["type"] in wants][:n], fixed=bool(uri))
    return [{"id": "route:" + p.route.id if p.route else p.ability.key, "act": "convert" if p.route else "ask", "does": p.ability.does, "with": p.thing, "into": p.into, "others": p.others, "guessed": p.guessed,
             "gives": p.ability.extra.get("gives"), "asks": [], "sure": p.sure, "missed": list(p.missed), "score": p.score} for p in found]


def _around(**more):
    names = Names([Item(key=t["uri"], uri=t["uri"], title=t["title"], group="thing", app=t["app"], type=t["type"], kind=t["kind"], also=tuple(fm.label_of(t["type"]).values())) for t in THINGS])
    return Around(NOW, **{"waits": WAITS, "selected": [SELECTED], "apps": APPS, "modes": MODES, "names": names, "plans": _plans, **more})


def _short(step):
    do, card = step["do"], step.get("with") or {}
    if do in ("keep", "discard", "continue"):
        return f"{do}:{card['id']}" + (":" + ",".join(map(str, step["changes"])) if step.get("changes") else ":rest" if step.get("rest") else "")
    if do in ("convert", "night"):
        return f"{do}:{card['title']}" + (f">{fm.split_type(step['to'])[0]}" if step.get("to") else "")
    return {"open": f"open:{card.get('title')}", "look": f"look:{card.get('title')}", "tray": f"tray:{card.get('title')}", "mode": f"mode:{step.get('mode')}",
            "answer": f"answer:{step.get('about')}" + (f":{step['when']['name']}" if step.get("when") else "")}.get(do, do)


@pytest.mark.parametrize("text, steps", [
    ("Conserva lo del capítulo y descarta la carcasa.", "keep:chapter discard:case"),
    ("La carta sí, la carcasa no.", "keep:letter discard:case"),
    ("la carta si la carcasa no", "keep:letter discard:case"),
    ("Conserva todo menos la cacasa.", "keep:chapter keep:cover keep:memo keep:letter"),
    ("Conserva todo lo de esta noche", "keep:case keep:memo keep:letter"),
    ("Descarta el tercer cambio del capítulo y conserva los demás.", "discard:chapter:3 keep:chapter:rest"),
    ("Conserva los dos primeros cambios de la portada", "keep:cover:1,2"),
    ("Me quedo con la memoria y con la carta", "keep:memo keep:letter"),
    ("Descarta los cambios de Bitrubius", "discard:cover"),
    ("Sigue tú con la memoria del proyecto", "continue:memo"),
    ("keep the letter and discard the case", "keep:letter missing"),
    ("Descarta la bisagra", "missing"),
    ("Desaz lo último", "undo"),
    ("Mándalo a la bandeja y conviértelo en presentación.", "tray:Capítulo 3. El faro convert:Capítulo 3. El faro>deck"),
    ("Hazme una presentación con el capítulo 3 para esta noche", "convert:Capítulo 3. El faro>deck"),
    ("Hazme una presentación con el capítulo 3 esta noche", "night:Capítulo 3. El faro>deck"),
    ("Que lo haga esta noche", "night:Capítulo 3. El faro"),
    ("Abre Fidias", "open:Phidias"), ("Abre Scheherazade", "open:Kafka"), ("Abre el capítulo 3", "open:Capítulo 3. El faro"),
    ("Aprueba la memoria y enséñame la carcasa", "keep:memo look:Carcasa del sensor"),
    ("Pon el modo escribir", "mode:escribir"), ("Voy a jugar", "mode:jugar"), ("Quita el modo", "mode:todo"), ("Vacía la bandeja", "tray_clear"),
    ("¿Qué me caduca esta semana?", "answer:due:week"), ("Que tengo mañana", "answer:agenda:tomorrow"), ("¿Qué ha preparado Faustus esta noche?", "answer:night"),
    ("¿Tengo algo el jueves por la tarde?", "answer:agenda:day"), ("¿Cuándo vence el soporte?", "answer:when"), ("¿Qué hay en la bandeja?", "answer:tray"), ("¿Qué espera mi decisión?", "answer:pending"), ("What do I have tomorrow?", "answer:agenda:tomorrow"),
    ("¿Cuánto he gastado en luz este año?", "ask"), ("Escribe un correo a Marta para mover la cita al jueves", "ask"), ("¿Qué opinas del soporte?", "ask"),
    ("Apunta que la bisagra necesita dos milímetros más y otra arandela", "note"), ("Recuérdame llamar al gestor el lunes a las diez", "remind"), ("Añade leche y seis huevos a la lista de la compra", "shopping"),
])
def test_a_sentence_is_its_steps(text, steps):
    got = []
    for step in understand(text, _around()):
        got.append(_short(step))
    assert " ".join(got) == steps


def test_each_step_carries_what_does_it():
    def one(text):
        return understand(text, _around())[0]
    assert one("Descarta la carcasa porque es demasiado gruesa")["start"] == {"path": "/api/night/deliveries/case/decide", "body": {"decision": "discard", "reason": "es demasiado gruesa"}}
    assert one("Conserva los dos primeros cambios del capítulo")["start"]["body"] == {"keep": [1, 2]}
    assert one("Apunta que la bisagra necesita dos milímetros más")["start"] == {"path": "/api/capture/add", "body": {"text": "La bisagra necesita dos milímetros más", "source": "voice"}}
    assert one("Recuérdame llamar al gestor el lunes a las diez")["start"]["body"] == {"text": "Llamar al gestor", "at": "2026-12-28T10:00:00"}
    assert one("Añade leche y seis huevos a la compra")["start"]["body"] == {"items": [{"name": "leche"}, {"name": "huevos", "qty": "6"}]}
    late = one("Recuérdame el soporte dos días antes")
    assert late["before"] == {"days": 2} and late["with"]["title"] == "Soporte de auriculares" and "at" not in late["start"]["body"]
    assert one("Pon el modo escribir")["start"] == {"path": "/api/modes/set", "body": {"id": "escribir"}}
    assert one("Hazme una presentación con el capítulo 3 esta noche")["start"]["body"]["convert"]["to"] == "deck"
    assert [s["changes_data"] for s in understand("abre Phidias", _around()) + understand("descarta la carta", _around())] == [False, True]


def test_what_is_not_clear_says_so_and_nothing_is_taken_for_granted():
    two = _around(waits=[*WAITS, _piece("other", "Carta al seguro", "Carta")])
    step = understand("descarta la carta", two)[0]
    assert step["do"] == "discard" and step["sure"] is False and step["others"]
    assert [s["do"] for s in understand("conserva todo menos la bisagra", _around())] == ["missing"]        # the one to leave out was not found: nothing is kept
    assert understand("", _around()) == []
    lost = understand("enséñame el paraguas verde", _around())[0]
    assert (lost["do"], lost["why"], lost["does"]["es"]) == ("missing", "nowhere", "No encuentro «paraguas verde»")
    assert understand("conviértelo en un castor", _around())[0]["sure"] is False


def test_the_days_of_a_question():
    today = NOW.date()
    assert when_of("que tengo el fin de semana", today) == {"from": "2026-12-26", "to": "2026-12-27", "name": "weekend"}
    assert when_of("que plazos tengo antes del viernes", today) == {"from": "2026-12-22", "to": "2026-12-25", "name": "until"}
    assert when_of("tengo algo manana por la tarde", today) == {"from": "2026-12-23", "to": "2026-12-23", "name": "tomorrow", "part": "afternoon"}


def test_the_hub_understands_with_what_there_is(house):  # noqa: F811
    hub, base, made = house
    status, answer = http(base + "/api/can/say", {"text": "Imprime el mapa de Valdehierro y apunta comprar filamento gris"}, headers=ui_headers(hub))
    assert status == 200 and [s["do"] for s in answer["steps"]] == ["convert", "note"] and made == []
    step = answer["steps"][0]
    assert step["with"]["title"] == "Costa de Valdehierro" and step["start"]["path"] == "/api/can/start" and step["sure"] is True
    hub.facet("waiting").rows = lambda **_: [{"id": "night:p1", "kind": "night", "app": "faustus", "app_name": "Faustus", "uri": None, "title": "Carta al casero", "at": 1.0, "n": 1,
                                             "actions": [{"id": "keep", "path": "/api/night/deliveries/p1/decide", "body": {"decision": "keep"}}, {"id": "order", "path": "/x", "body": {}}]}]
    answer = hub.facet("can").say("quédate con la carta y ábrelo", [step["with"]["uri"]])
    assert answer["steps"][0]["start"] == {"path": "/api/night/deliveries/p1/decide", "body": {"decision": "keep"}} and answer["steps"][1]["with"]["title"] == "Costa de Valdehierro"
    assert http(base + "/api/can/say", {"text": " "}, headers=ui_headers(hub))[0] == 400


def test_a_page_made_for_it_is_opened_with_what_was_said(house):  # noqa: F811
    can = house[0].facet("can")
    can.news.add({"app": "workshop", "id": "part", "says": {"es": "Pide una pieza y sale dibujada", "en": "Ask for a part and it is drawn"}, "does": {"es": "Dibuja la pieza que pides", "en": "Draws the part you ask for"},
                  "makes": "gancho hook", "try": {"open": "/#/new?ask=$said"}})
    step = can.say("un gancho de pared para la mochila")["steps"][0]
    assert (step["do"], step["sure"], step["start"]["body"]) == ("open", True, {"id": "open", "app": "workshop", "path": "/#/new?ask=un%20gancho%20de%20pared%20para%20la%20mochila"})
    can.news.add({"app": "workshop", "id": "paints", "says": {"es": "Elige los colores de tus pinturas", "en": "Choose the colours of your paints"}, "try": {"open": "/#/paints"}})
    step = can.say("ábreme los colores de las pinturas")["steps"][0]                # no thing is called that, and there is a page for it
    assert (step["do"], step["start"]["body"].get("path")) == ("open", "/#/paints")
