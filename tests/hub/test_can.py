"""What can I do: from a sentence, from a thing, and started for real between two apps that do not know each other."""

from __future__ import annotations

import json
import time

import pytest

from hoard_link.hub import can_plans as cp
from hoard_link.hub.can_things import rank
from hoard_link.hub.materials_graph import Registry
from hoard_link.ids import new_ulid

from ._hub_fakes import http, serve, ui_headers, wait_for
from .test_materials import family  # noqa: F401 - the running apps of the materials tests


def says(es, en="It does it"):
    return {"es": es, "en": en}


BOOK = {"things": [{"kind": "map", "type": "image", "label": says("Mapa", "Map"), "formats": ["image/png"]},
                   {"kind": "chapter", "type": "text", "label": says("Capítulo", "Chapter"), "formats": ["text/markdown"]}]}
WORKSHOP = {"things": [{"kind": "piece", "type": "mesh", "label": says("Pieza", "Part"), "formats": ["mesh/stl"]}],
            "accepts": [{"type": "image", "tool": "relief", "args": {"path": "$path"}, "gives": {"kind": "piece", "id": "id"}, "does": says("Recorta la imagen y le da grosor para imprimirla", "Gives the picture thickness to print it")},
                        {"type": "image", "into": "piece", "tool": "engrave", "args": {"id": "$into", "path": "$path"}, "does": says("Graba la imagen en la pieza", "Engraves the picture on the part")}],
            "delivers": [{"kind": "piece", "tool": "lighten", "args": {"id": "$id"}, "gives": {"kind": "piece", "id": "id"}, "does": says("Hace una copia más ligera", "Makes a lighter copy")}]}
SLIDES = {"things": [{"kind": "deck", "type": "deck", "label": says("Presentación", "Presentation"), "formats": ["deck/pptx", "document/pdf"]}],
          "accepts": [{"type": "text/markdown", "tool": "deck_from_markdown", "args": {"markdown": "$text"}, "gives": {"kind": "deck", "id": "id"}, "does": says("Crea una presentación con el texto", "Creates a presentation from the text")}]}
WATCH = {"accepts": [{"type": "link/url", "tool": "watch", "args": {"url": "$url"}, "gives": {"type": "text/plain", "text": "t"}, "does": says("Vigila el precio de esa página", "Watches the price of that page"), "needs": ["internet"]}]}
UP = {"running": True, "can_start": True}


def _catalogue(tools=None, more=()):
    reg = Registry([{"id": a, "name": a.title(), "family": {"materials": m}} for a, m in {"book": BOOK, "workshop": WORKSHOP, "slides": SLIDES, "shop": WATCH}.items()])
    return cp.Catalogue(reg, tools or {}, more, {"book": "Write novels and manuscripts"})


def _thing(n, app, kind, type_, title, formats, project=""):
    return {"uri": f"hoard://{app}/{kind}/{n}", "app": app, "kind": kind, "type": type_, "title": title, "summary": "", "updated": f"2026-12-{20 - n:02d}T10:00:00Z", "formats": formats,
            "project": {"uri": "", "title": project} if project else None}


THINGS = [_thing(1, "slides", "deck", "deck", "Presentación de la novela", ["deck/pptx", "document/pdf"]), _thing(2, "book", "chapter", "text", "Capítulo 3. El faro", ["text/markdown"], "La sal"),
          _thing(3, "book", "map", "image", "Costa de Valdehierro", ["image/png"], "La sal"), _thing(4, "workshop", "piece", "mesh", "Soporte de auriculares", ["mesh/stl"])]


def _plans(text, cat=None, things=None, **kw):
    cat, asked = cat or _catalogue(), cp.read(text)
    things = THINGS if things is None else things
    fits = lambda wants, n: [t for t in things if t["type"] in wants or f"{t['app']}/{t['kind']}" in wants][:n]     # noqa: E731
    return cat.plan(asked, rank(cat, asked, things), status=lambda a: UP, latest=fits, **kw)


def test_the_map_of_the_novel_is_the_map_and_not_the_slides_about_it():
    best = _plans("quiero imprimir el mapa de mi novela")[0]
    assert best.ability.key == "workshop:relief" and best.thing["title"] == "Costa de Valdehierro" and not best.guessed
    assert best.route.id == "book/map>image/png>workshop:relief"


@pytest.mark.parametrize("text, key, thing", [
    ("hazme una presentación con el capítulo 3", "slides:deck_from_markdown", "Capítulo 3. El faro"),
    ("make slides from chapter 3", "slides:deck_from_markdown", "Capítulo 3. El faro"),
    ("aligera el soporte de auriculares", "workshop:lighten", "Soporte de auriculares"),
])
def test_said_as_people_talk(text, key, thing):
    best = _plans(text)[0]
    assert (best.ability.key, best.thing["title"]) == (key, thing)


def test_what_says_more_of_a_name_is_the_one_meant():
    """«El mapa de la costa» is not the case about the costa, nor what the sentence does not name."""
    case = _thing(5, "book", "chapter", "text", "Naufragios de la costa", ["text/markdown"])
    coast = {**THINGS[2], "title": "Mapa de la costa de Valdehierro"}
    deck = [p for p in _plans("una presentación con el mapa de la costa", things=[coast, case, *THINGS[:2]]) if p.ability.key == "slides:deck_from_markdown"]
    assert not any(p.sure for p in deck)
    assert _plans("una presentación con los naufragios de la costa", things=[coast, case, *THINGS[:2]])[0].thing["title"] == "Naufragios de la costa"


def test_the_small_words_of_an_order_say_nothing():
    assert [word for word, _ in cp.read("ponle precio al dragón articulado").terms] == ["precio", "dragon", "articulado"]
    asked = cp.read("cuéntame qué se decidió con la editorial")
    assert asked.asks and "acord" in {root for _, many in asked.terms for root in many}
    assert [word for word, _ in cp.read("apunta que Marta me debe veinte euros").terms] == ["apunta", "marta", "debe"]
    assert "diez" not in [word for word, _ in cp.read("avísame diez días antes de que acabe el contrato").terms]
    assert cp.read("dale vida a la foto del faro").terms[0][0] == "anima" and cp.stem("deshacer") in cp.read("deshaz lo del capítulo").terms[0][1]
    assert "vend" in " ".join(root for _, many in cp.read("sube a la tienda el soporte de auriculares").terms for root in many)


def test_two_things_named_one_goes_into_the_other():
    best = _plans("graba el mapa de Valdehierro en el soporte de auriculares")[0]
    assert best.ability.key == "workshop:engrave@piece" and best.thing["kind"] == "map" and best.into["kind"] == "piece"


def test_what_is_to_be_made_is_not_the_one_there_is():
    best = _plans("hazme una presentación de la novela del faro")[0]
    assert best.ability.tool == "deck_from_markdown" and best.thing["title"] == "Capítulo 3. El faro"


def test_one_thing_goes_into_another_however_it_is_said():
    chart, lamp = _thing(5, "book", "map", "image", "Dibujo de la lámpara", ["image/png"]), _thing(6, "workshop", "piece", "mesh", "Lámpara", ["mesh/stl"])
    for said in ("lleva el dibujo a la lámpara", "guarda el dibujo con la lámpara", "mete el dibujo en la lámpara"):
        plan = _plans(said, things=[*THINGS, chart, lamp])[0]
        assert (plan.ability.tool, plan.thing["title"], plan.into["title"]) == ("engrave", "Dibujo de la lámpara", "Lámpara"), said


def test_the_number_of_a_chapter_is_not_the_number_of_passes():
    four, passes = _thing(0, "book", "chapter", "text", "Capítulo 4. La casa", ["text/markdown"], "La sal"), {"id": "tongue", "name": "Tongue", "family": {"materials": {
        "accepts": [{"type": "text/markdown", "tool": "translate", "args": {"text": "$text"}, "gives": {"type": "text/plain", "text": "t"}, "does": says("Traduce el texto a otra lengua en tres pasadas", "Translates the text in three passes")}]}}}
    cat = cp.Catalogue(Registry([{"id": "book", "name": "Book", "family": {"materials": BOOK}}, passes]), {})
    assert _plans("traduce el capítulo 3 al inglés", cat, [four, THINGS[1]])[0].thing["title"] == "Capítulo 3. El faro"


def test_what_is_for_one_is_not_offered_with_another():
    cast = {"things": [{"kind": "hero", "type": "character", "label": says("Personaje", "Character"), "formats": ["image/png"]}],
            "delivers": [{"kind": "hero", "tool": "draw", "args": {"id": "$id"}, "gives": {"kind": "hero", "id": "id"}, "does": says("Dibuja el retrato del personaje", "Draws the portrait of the character")}]}
    cat = cp.Catalogue(Registry([{"id": "cast", "name": "Cast", "family": {"materials": cast}}, {"id": "book", "name": "Book", "family": {"materials": {
        "things": [{"kind": "person", "type": "character", "label": says("Personaje", "Character"), "formats": ["character/json"]}]}}}]), {})
    ines, keeper = _thing(1, "book", "person", "character", "Inés Quiroga", ["character/json"]), _thing(2, "cast", "hero", "character", "Farera", ["image/png"])
    assert not any(p.sure for p in _plans("dibuja a Inés", cat, [ines, keeper])) and _plans("dibuja el retrato del personaje", cat, [keeper])[0].sure


def test_the_words_an_ability_shares_with_a_name_are_still_its_name():
    wall = _thing(7, "workshop", "piece", "mesh", "Pieza del muro", ["mesh/stl"])
    plan = _plans("usa el mapa de la costa como imagen de la pieza", things=[THINGS[2], wall])[0]      # «Graba la imagen en la pieza» says both
    assert (plan.ability.tool, plan.thing["title"], plan.into["title"]) == ("engrave", "Costa de Valdehierro", "Pieza del muro")


def test_a_question_is_answered_by_a_tool_that_reads_and_not_by_making_something():
    tools = {"workshop": [{"name": "spool_list", "description": "Spools left. Filamento que queda. Sinónimos: cuánto queda de filamento, rollos", "annotations": {"readOnlyHint": True}},
                          {"name": "spool_add", "description": "Add a spool. Añadir filamento."}]}
    plans = _plans("¿cuánto me queda de filamento?", _catalogue(tools))
    assert plans[0].ability.tool == "spool_list" and cp.read("¿qué me falta por imprimir?").asks and not cp.read("que me lea el capítulo").asks


def test_one_word_looks_for_a_thing_and_orders_nothing():
    cat = _catalogue({"book": [{"name": "lighthouse_find", "description": "Lighthouses of the story. Buscar faros. Sinónimos: faro, faros de la novela", "annotations": {"readOnlyHint": True}}]})
    assert not any(p.sure for p in _plans("faro", cat)) and _plans("busca los faros de la novela", cat)[0].sure


def test_what_means_the_same_without_sharing_a_word_is_a_hint():
    said = "algo bonito para la estantería de Valdehierro"
    alone, hinted = ([p for p in _plans(said, **kw) if p.ability.key == "workshop:relief"] for kw in ({}, {"near": {"workshop:relief": 1.0}}))
    assert hinted and (not alone or hinted[0].score > alone[0].score + 0.2)


def test_the_meaning_of_every_ability_is_kept_and_asked(tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    import sqlite3
    import threading
    from hoard_link.hub import can_meaning
    db = sqlite3.connect(tmp_path / "can.db")
    monkeypatch.setattr(can_meaning.encoder, "installed", lambda which=None: True)
    monkeypatch.setattr(can_meaning.encoder, "status", lambda which=None: {"loaded": True})
    asked = []

    def embed(texts, kind):
        asked.append((kind, len(texts)))
        return {"ok": True, "model": can_meaning.encoder.DEFAULT, "vectors": [[1.0, 0.0] if "imprimir" in t or kind == "query" else [0.0, 1.0] for t in texts]}
    meaning = can_meaning.Meaning(lambda sql, args=(): db.execute(sql, args).fetchall(), lambda sql, args=(): db.execute(sql, args), threading.Event(), embed)
    order = _catalogue().order
    assert meaning.near("sacar algo en papel") == {} and meaning.fill(order) == len(order) and meaning.fill(order) == 0
    near = meaning.near("sacar algo en papel")
    assert set(near) == {a.key for a in order if "imprimir" in can_meaning.sentence(a)} and asked[-1] == ("query", 1)
    assert can_meaning.Meaning(lambda sql, args=(): db.execute(sql, args).fetchall(), lambda sql, args=(): db.execute(sql, args), threading.Event(), embed).fill(order) == 0       # kept
    assert np is not None


def test_what_is_got_is_told_by_the_whole_sentence():
    goals = {"Contrasta lo que afirma con fuentes públicas": "write", "Abre un encargo con el texto como punto de partida": "write", "Prepara una publicación con el texto": "sell",
             "Hace un vídeo editable con lo que contiene y avisa cuando cambia": "show", "Apunta el plazo y avisa antes de que venza": "dates", "Deja la cosa enlazada en la ficha del juego": "play"}
    assert {s: cp.goal_of(s, {"dates": "task", "show": "video"}.get(g, "text")) for s, g in goals.items()} == goals


def test_the_picture_of_a_thing_is_not_the_thing():
    piece = _thing(9, "workshop", "piece", "mesh", "Engranaje", ["mesh/stl", "image/png"])
    routes = {k: cp.through_a_picture(r) for r in _catalogue().reach(_catalogue().holder(piece), lambda a: UP).values() for k in [r.id]}
    assert all(v == (">image/" in k) for k, v in routes.items())


def test_an_address_in_the_sentence_is_what_it_works_on():
    best = _plans("vigila el precio de https://tienda.example/lampara, por favor")[0]
    assert best.ability.key == "shop:watch" and best.loose == {"url": "https://tienda.example/lampara"}


def test_with_nothing_named_it_offers_the_last_that_fits_and_says_so():
    best = _plans("quiero una presentación", things=THINGS[1:])[0]
    assert best.ability.key == "slides:deck_from_markdown" and best.guessed and best.thing["kind"] == "chapter"


def test_a_tool_is_found_by_its_synonyms_when_nothing_ready_does_it():
    tools = {"book": [{"name": "timeline_check", "description": "Check the dates of the story. Comprobar la cronología. Sinónimos: fechas que no cuadran, edades de los personajes"}]}
    best = _plans("no me cuadran las edades de los personajes", _catalogue(tools))[0]
    assert best.ability.source == "tool" and best.ability.does["es"] == "Comprobar la cronología"


def _noted(*notes):
    from hoard_link.hub.can_news import as_abilities, read_notes
    return as_abilities(read_notes(list(notes)), ["book", "workshop"])


def test_what_a_page_is_for_is_also_an_answer():
    places = _noted({"app": "book", "id": "walk", "says": says("Pasea por dentro de tu novela", "Walk inside your novel"), "words": "jugar", "goal": "play", "does": says("Pasea por tu novela", "Walks your novel"), "try": {"open": "hoard://book/map/$id#walk", "with": "book/map"}},
                    {"app": "workshop", "id": "colours", "says": says("Elige los colores de tus pinturas", "Choose the colours of your paints"), "try": {"open": "/#/colours"}},
                    {"app": "workshop", "id": "done", "says": says("Recorta un mapa", "Cuts out a map"), "try": {"tool": "relief"}},
                    {"app": "gone", "id": "x", "says": says("Pasea por la novela", "Walk"), "try": {"open": "/"}})
    assert [a.key for a in places] == ["place:book:walk", "place:workshop:colours"]
    assert places[0].goal == "play" and places[0].does["es"] == "Pasea por tu novela" and places[1].does["es"] == "Elige los colores de tus pinturas"
    cat = _catalogue(more=places)
    best = _plans("quiero jugar mi novela", cat)[0]
    assert best.ability.key == "place:book:walk" and best.thing["title"] == "Costa de Valdehierro" and best.sure
    assert _plans("elige los colores de las pinturas", cat)[0].thing is None
    asked = _noted({"app": "book", "id": "part", "says": says("Haz una presentación con tu capítulo"), "try": {"ask": says("Haz una presentación del último capítulo")}})      # what Faustus has to do comes after what is done by itself
    assert _plans("hazme una presentación con el capítulo 3", _catalogue(more=asked))[0].ability.tool == "deck_from_markdown"
    assert _plans("quiero imprimir el mapa de mi novela", cat)[0].ability.key == "workshop:relief"
    assert "place:book:walk" not in [p.ability.key for p in _plans("quiero jugar mi novela", cat, [t for t in THINGS if t["kind"] != "map"])]      # nothing of his to open it with


def test_where_it_will_be_heard_is_not_what_is_heard():
    words = lambda text: [w for w, _ in cp.read(text).terms]      # noqa: E731
    assert words("quiero oír el cuento en el coche") == words("quiero oír el cuento") and "coche" in words("guarda la foto en el coche")


def test_reading_a_sentence():
    asked = cp.read("pásame a pdf la foto: «el faro por la noche»")
    assert "format:pdf" in asked.into and any(word == "foto" for word, _ in asked.terms)
    assert cp.read("").terms == [] and _plans("") == []
    assert cp.goal_of("Lee el texto en voz alta", "audio/mp3") == "listen" and cp.goal_of("Añade la imagen al álbum", "image", True) == "keep"


# ---- the facet, with apps that answer ------------------------------------------------------------------------------------------

APPS = {}


@pytest.fixture
def house(family):  # noqa: F811
    add, new_hub = family
    made = []

    def relief(args):
        shop.put("piece", "p1", "Costa en relieve", "solid")
        made.append(args)
        return {"id": "p1"}
    book, shop = add("book", BOOK), add("workshop", WORKSHOP, {"relief": relief})
    book.put("map", "m1", "Costa de Valdehierro", "png")
    book.put("chapter", "c1", "Capítulo 3. El faro", "# El faro")
    APPS.update(book=book, workshop=shop)
    hub = new_hub()
    hub.facet("materials").read_ports()
    for app in ("book", "workshop"):
        assert hub.facet("materials").refresh(app)["ok"]
    server = serve(hub)
    yield hub, hub.config.url, made
    server.shutdown()
    server.server_close()


def test_from_the_sentence_to_the_piece(house):
    hub, base, made = house
    ui = ui_headers(hub)
    status, answer = http(base + "/api/can?q=imprimir%20el%20mapa%20de%20Valdehierro", headers=ui)
    plan = answer["plans"][0]
    assert status == 200 and plan["act"] == "convert" and plan["with"]["title"] == "Costa de Valdehierro" and plan["goal"] == "print"
    status, job = http(base + "/api/can/start", {"id": plan["id"], "uri": plan["with"]["uri"]}, headers=ui)
    assert status == 200 and job["id"]
    done = wait_for(lambda: (lambda c: c if c["state"] == "done" and c["result"] else None)(hub.facet("materials").runner.conversion(job["id"])))
    assert done["result"]["title"] == "Costa en relieve" and len(made) == 1
    assert wait_for(lambda: hub.facet("can").plans("imprimir el mapa de Valdehierro")["plans"][0]["used"] == 1)


def test_everything_that_can_be_done_with_a_thing(house):
    hub, base, _ = house
    status, answer = http(base + "/api/can?uri=hoard%3A%2F%2Fbook%2Fmap%2Fm1", headers=ui_headers(hub))
    assert status == 200 and [g["id"] for g in answer["groups"]] == ["print"] and answer["groups"][0]["plans"][0]["used"] == 0
    assert http(base + "/api/can?q=x")[0] == 401 and http(base + "/api/can", headers=ui_headers(hub))[0] == 400


def test_what_a_stopped_app_can_do_is_remembered_and_other_parts_of_the_hub_add_theirs(house):
    hub, _, _ = house
    can = hub.facet("can")
    can.keep_tools("book", [{"name": "timeline_check", "description": "Check the dates. Comprobar la cronología. Sinónimos: edades de los personajes"}])
    found = can.plans("edades de los personajes")["plans"][0]
    assert found["act"] == "ask" and found["tool"] == "timeline_check" and found["text"] == "edades de los personajes"
    notes = hub.facet("tray")
    notes.can_do = lambda: [{"id": "sweep", "does": says("Recoge la bandeja", "Tidies the tray"), "words": "ordenar limpiar"}]
    notes.can_start = lambda id_, args: {"ok": True, "did": id_}
    plan = can.plans("recoge la bandeja")["plans"][0]
    assert plan["act"] == "facet" and can.begin({"id": plan["id"]}) == {"ok": True, "did": "sweep"}
    notes.can_do = lambda: [{"id": "sweep", "does": says("Recoge la bandeja", "Tidies the tray"), "asks": [{"arg": "what", "label": says("Qué", "What"), "required": True}]}]
    notes.can_hear = lambda text: {"sweep": {"what": "mapas"}} if text.startswith("quita los mapas") else {}
    heard = can.plans("quita los mapas de en medio")["plans"]
    assert heard[0]["id"] == "tray:sweep" and heard[0]["sure"] and heard[0]["args"] == {"what": "mapas"} and heard[0]["asks"] == [] and [p["id"] for p in heard].count("tray:sweep") == 1
    writing = can.plans("quiero entrar en el modo escribir")["plans"][0]
    assert writing["act"] == "mode" and writing["mode"] == "escribir"


def test_the_tools_for_agents(house):
    hub, _, _ = house
    from hoard_link.hub import tools
    answer = tools.call(hub, "hub_can", {"q": "imprimir el mapa"})
    body = answer.get("result", answer) if isinstance(answer, dict) else json.loads(answer)
    assert body["plans"][0]["id"].startswith("route:")


# ---- trying it, and what is new ---------------------------------------------------------------------------------------------------

def _done(hub, job):
    return wait_for(lambda: (lambda c: c if c["state"] in ("done", "failed") else None)(hub.facet("materials").runner.conversion(job["id"])))


def test_a_trial_is_discarded_without_a_trace_and_what_was_there_stays(house):
    hub, _, made = house
    can, materials = hub.facet("can"), hub.facet("materials")
    can.keep_tools("workshop", [{"name": "piece_delete", "description": "Delete a part. Borrar pieza.", "required": ["piece", "reason"]}])
    fake = APPS["workshop"]
    deleted = []
    fake.handlers["piece_delete"] = lambda args: (deleted.append(args["piece"]), fake.things.pop(("piece", args["piece"])), {"ok": True})[-1] if args.get("confirm") is True else {"ok": False, "error": "pass confirm=true"}
    hub.app_tools = lambda app: {"ok": True, "tools": [{"name": "piece_delete", "inputSchema": {"properties": {"piece": {}, "reason": {}, "confirm": {}}, "required": ["piece", "reason"]}}]}
    plan = can.plans("imprimir el mapa de Valdehierro")["plans"][0]
    assert plan["trial"] is True
    job = can.begin({"id": plan["id"], "uri": plan["with"]["uri"], "trial": True})
    assert _done(hub, job)["state"] == "done" and materials.rows("SELECT count(*) AS n FROM made")[0]["n"] == 0
    assert [t["id"] for t in can.trials.waiting()] == [job["id"]]
    answer = can.trials.settle(job["id"], False)
    assert answer["state"] == "discarded" and deleted == ["p1"] and ("piece", "p1") not in fake.things
    assert job["id"] in can.trials.quiet() and materials.runner.conversion(job["id"])["ok"] is False       # nor in the book of errands, nor among what the agents did
    assert can.trials.waiting() == [] and can.plans("imprimir el mapa de Valdehierro")["plans"][0]["used"] == 0
    # The app answers with something it already had: discarding does not touch it.
    fake.put("piece", "p1", "Costa en relieve", "solid")
    materials.refresh("workshop", full=True)
    job = can.begin({"id": plan["id"], "uri": plan["with"]["uri"], "trial": True})
    _done(hub, job)
    assert can.trials.settle(job["id"], False)["state"] == "discarded" and deleted == ["p1"] and ("piece", "p1") in fake.things
    # Kept: from then on it is a result like any other.
    job = can.begin({"id": plan["id"], "uri": plan["with"]["uri"], "trial": True})
    _done(hub, job)
    assert can.trials.settle(job["id"], True)["state"] == "kept" and materials.rows("SELECT count(*) AS n FROM made WHERE whole=1")[0]["n"] == 1


def test_what_an_errand_made_is_taken_back_only_while_it_is_new_and_untouched(house):
    hub = house[0]
    can, fake, deleted = hub.facet("can"), APPS["workshop"], []
    can.keep_tools("workshop", [{"name": "piece_delete", "description": "Delete a part.", "required": ["piece"]}])
    fake.handlers["piece_delete"] = lambda args: (deleted.append(args["piece"]), fake.things.pop(("piece", args["piece"])), {"ok": True})[-1]
    began, uri = time.time() - 1, "hoard://workshop/piece/"
    new, old = new_ulid(), new_ulid(now=began - 3600)
    for id_ in (new, old, "undated"):
        fake.put("piece", id_, "Costa en relieve", "solid")
    hub.facet("materials").refresh("workshop", full=True)
    assert not can.trials.take_away(uri + old, began, "mat-1") and not can.trials.take_away(uri + "undated", began, "mat-1")      # it was there, or nothing says that it was not
    assert not can.trials.take_away(uri + new, began, "mat-1", "the-revision-it-was-left-at") and deleted == []         # touched since
    assert can.trials.take_away(uri + new, began, "mat-1") and deleted == [new]


def test_what_was_chosen_after_a_sentence_goes_first_the_next_time(house):
    can = house[0].facet("can")
    can.keep_tools("book", [{"name": "atlas_open", "description": "Open the atlas. Abrir el atlas de mapas."}, {"name": "map_check", "description": "Check a map. Repasar el mapa."}])
    first = can.plans("repasar el mapa de Valdehierro")["plans"]
    assert first[0]["key"] == "book:map_check"
    status, answer = http(house[1] + "/api/can/chose", {"q": "repasar el mapa de Valdehierro", "key": "book:atlas_open"}, headers=ui_headers(house[0]))
    assert status == 200 and answer["kept"] is True
    again = can.plans("repasar el mapa de Valdehierro")["plans"]
    assert again[0]["key"] == "book:atlas_open" and again[0]["sure"] is True and "book:map_check" in [p["key"] for p in again]
    assert can.plans("imprimir el mapa de Valdehierro")["plans"][0]["act"] == "convert"
    assert can.chose("repasar el mapa", "book:gone")["kept"] is False
    (one,) = can.learned()                                            # it is seen where everything learnt is, and forgotten there
    assert one["cases"] == 1 and one["text"]["es"] == "«repasar el mapa de Valdehierro»: abrir el atlas de mapas"
    assert http(house[1] + one["forget"]["path"], one["forget"]["body"], headers=ui_headers(house[0]))[0] == 200 and can.learned() == []
    assert can.plans("repasar el mapa de Valdehierro")["plans"][0]["key"] == "book:map_check"


def test_a_sentence_may_name_something_else_than_what_is_chosen(house):
    can = house[0].facet("can")
    plans = can.plans("imprimir el mapa de Valdehierro", uri="hoard://book/chapter/c1")["plans"]
    assert plans[0]["with"]["uri"] == "hoard://book/map/m1" and plans[0]["sure"] is True
    assert can.plans("imprimir esto", uri="hoard://book/map/m1")["plans"][0]["with"]["uri"] == "hoard://book/map/m1"


def test_the_notes_that_come_with_the_hub_are_short_and_say_it_twice():
    from hoard_link.hub.can_news import SHIPPED, read_notes
    rows = json.loads(SHIPPED.read_text(encoding="utf-8"))
    notes = read_notes(rows)
    assert len(notes) == len(rows) == len({n["id"] for n in notes})
    for note in notes:
        assert all(20 < len(note["says"][lang]) <= 120 for lang in ("es", "en")) and note["says"]["es"] != note["says"]["en"] and note["try"]


def test_words_that_only_look_alike_are_told_apart():
    from hoard_link.hub.can_plans import read, roots_of
    assert not roots_of("listen aloud") & roots_of("list the pages") and not roots_of("un cuento corto") & roots_of("las cuentas") and not roots_of("payment page") & roots_of("pagar")
    assert [w for w, _ in read("escuchar el capítulo 7 mientras cocino").terms] == ["escuchar", "capitulo", "7"]
    assert not read("que Mateo salga a combatir").asks and read("qué sabemos de Mateo").asks and read("que sabemos de Mateo").asks
    assert read("¿esta frase suena a mí?").asks and not read("¿me haces un resumen?").asks


def test_nobody_is_offered_to_delete_nor_anything_else_when_he_deletes(house):
    can = house[0].facet("can")
    can.keep_tools("book", [{"name": "map_delete", "description": "Delete a map. Borrar mapa."}, {"name": "map_check", "description": "Check a map. Repasar el mapa."}])
    assert "book:map_delete" not in [p["key"] for p in can.plans("el mapa de Valdehierro")["plans"] if p["sure"]]
    assert {p["key"] for p in can.plans("borra el mapa de Valdehierro")["plans"]} == {"book:map_delete"}


def test_the_plumbing_every_app_has_is_not_something_to_do(house):
    can = house[0].facet("can")
    can.keep_tools("book", [{"name": "family_delivery_get", "description": "Get a delivery. Recuperar una entrega."}, {"name": "timeline_check", "description": "Check the dates. Comprobar la entrega del libro."}])
    assert [p.get("tool") for p in can.plans("cuándo es la entrega")["plans"]] == ["timeline_check"]


def test_a_tool_is_told_in_his_words(house):
    from hoard_link.hub.can_plans import tool_says
    assert tool_says({"name": "x", "description": "Get a reading as a file / Obtener una lectura como fichero."})[0]["es"] == "Obtener una lectura como fichero"
    assert tool_says({"name": "x", "description": "Remove a record — borrar descarga, quitar archivo. Removes it."})[0]["es"].startswith("Borrar descarga")
    assert tool_says({"name": "x", "description": "Where a game was left. No cuentes nada que no venga aquí. Dónde dejaste la partida."})[0]["es"] == "Dónde dejaste la partida"
    # Described only for a model: Faustus is asked what he said, once, and not with a sentence that is not for him.
    can = house[0].facet("can")
    can.keep_tools("book", [{"name": "book_export", "description": "Prepare the book in several formats. Sinónimos: exportar libro"}, {"name": "book_send", "description": "Send the book in several formats. Sinónimos: exportar libro"}])
    plans = [p for p in can.plans("exportar el libro entero")["plans"] if p["act"] == "ask"]
    assert len(plans) == 1 and plans[0]["does"]["es"] == "Exportar el libro entero" and plans[0]["text"] == "exportar el libro entero"


def test_what_cannot_be_taken_away_is_not_offered_as_a_trial():
    from hoard_link.hub.can_trial import discard_tool
    assert discard_tool("deck", None, [{"name": "deck_delete", "required": ["deck_id", "reason"]}]) == ("deck_delete", {"deck_id": "$id"})
    assert discard_tool("document", None, [{"name": "doc_delete", "required": ["doc"]}]) == ("doc_delete", {"doc": "$id"})
    assert discard_tool("deck", None, [{"name": "slide_delete", "required": ["deck_id", "slide_id"]}, {"name": "source_remove", "required": ["id"]}]) is None
    assert discard_tool("trainer", {"tool": "trash", "args": {"kind": "trainer", "ids": ["$id"]}}, []) == ("trash", {"kind": "trainer", "ids": ["$id"]})


def test_what_is_new_is_what_was_not_declared_a_day_ago(house, monkeypatch):
    hub, base, _ = house
    can = hub.facet("can")
    old = {"materials": {**WORKSHOP, "accepts": WORKSHOP["accepts"][1:]}}                # yesterday it could not turn a picture into a part
    monkeypatch.setattr(can.news, "_before", lambda app: set(cp.Catalogue(Registry([{"id": app, "name": app, "family": old if app == "workshop" else {}}])).abilities) if app == "workshop" else None)
    monkeypatch.setattr("hoard_link.hub.can_news.SHIPPED", __import__("pathlib").Path("/nowhere"))
    status, answer = http(base + "/api/can/news", headers=ui_headers(hub))
    assert status == 200 and [n["id"] for n in answer["news"]] == ["workshop:relief"]
    news = answer["news"][0]
    assert news["example"]["with"]["title"] == "Costa de Valdehierro" and news["example"]["act"] == "convert" and news["told"] is False
    can.news.add({"app": "workshop", "id": "map", "says": says("El mapa de tu novela ya se imprime en relieve", "The map of your novel can be printed"), "try": {"tool": "relief"}, "words": "maqueta"})
    told = can.news.rows()["news"]
    assert [n["says"]["es"] for n in told] == ["El mapa de tu novela ya se imprime en relieve"] and told[0]["example"]["with"]["kind"] == "map"
    http(base + "/api/can/news/seen", {"ids": [told[0]["id"]]}, headers=ui_headers(hub))
    assert can.news.rows()["news"] == [] and [n["seen"] for n in can.news.rows(q="maqueta")["news"]] == [True]
    assert can.news.add({"says": ""})["ok"] is False
    can.news.add({"app": "book", "id": "walk", "says": says("Pasea por el mapa"), "goal": "play", "try": {"open": "/#/maps/$id", "with": "book/map"}})
    can.news.add({"app": "book", "id": "inside", "says": says("Entra en la leyenda del mapa"), "try": {"open": "$uri#legend", "with": "book/map"}})
    can.news.add({"app": "hub", "id": "undo", "says": says("Deshaz lo que hicieron los agentes"), "try": {"open": "#hub/changes"}})
    can.news.add({"app": "book", "id": "none", "says": says("Una página de algo que no tiene"), "try": {"open": "/#/x/$id", "with": "book/nothing"}})
    told = {n["id"]: n["example"] for n in can.news.rows(limit=9)["news"]}
    assert next(n["goal"] for n in can.news.rows(limit=9)["news"] if n["id"] == "book:walk") == "play"
    walk = next(p for g in can.with_thing(told["book:walk"]["with"]["uri"])["groups"] for p in g["plans"] if p["key"] == "place:book:walk")      # it is one of the things to do with it
    assert (walk["act"], walk["app"], walk["path"]) == ("open", "book", told["book:walk"]["path"]) and can.one("place:book:inside")["plan"]["uri"] == told["book:inside"]["uri"]
    assert can.plans("pasea por el mapa")["plans"][0]["key"] == "place:book:walk" == told["book:walk"]["key"]
    can.news.add({"app": "workshop", "id": "part", "says": says("Pide una pieza y sale dibujada"), "makes": "gancho tapa hook", "try": {"open": "/#/new?ask=$said"}})      # the page gets what he said
    assert next(p for p in can.plans("un gancho de pared para la mochila, 8 kg")["plans"][:1] if p["sure"])["path"] == "/#/new?ask=un%20gancho%20de%20pared%20para%20la%20mochila%2C%208%20kg"
    assert all(p["key"] != "place:workshop:part" for p in can.plans("busca una tapa para la olla de casa")["plans"] if p["sure"])
    assert can.one("place:workshop:part")["plan"]["path"] == "/#/new"
    assert told["book:walk"]["path"] == "/#/maps/m1" and told["book:walk"]["with"]["title"] == "Costa de Valdehierro" and told["hub:undo"]["path"] == "#hub/changes" and told["book:inside"]["uri"] == "hoard://book/map/m1#legend" and "book:none" not in told
    opened = can.begin({"id": "open", "app": "book", "path": "/#/maps/m1"})
    assert opened["ok"] and opened["url"].endswith("/#/maps/m1") and can.begin({"id": "open", "app": "book", "path": "javascript:x"})["ok"] is False


def test_several_pieces_in_a_sentence_are_an_order(house, monkeypatch):
    hub, _, _ = house
    can, orders = hub.facet("can"), hub.facet("orders")
    monkeypatch.setattr(orders, "plan", lambda args: {"ok": True, "time": "minutes", "things": [{"uri": "hoard://book/map/m1", "used": True}], "pieces": [
        {"name": says("Cartel", "Poster"), "type": "image", "app": "book", "does": says("Dibuja el cartel")}, {"name": says("Maqueta", "Scale model"), "type": "mesh", "app": "workshop", "does": says("Recorta la imagen")}]})
    first = can.plans("un cartel del mapa y su modelo 3D")["plans"][0]
    assert first["id"] == "order" and first["does"]["es"] == "Encarga 2 piezas: cartel y maqueta" and first["path"].startswith("#orders/new?words=un+cartel") and first["with"]["title"] == "Costa de Valdehierro"
    assert can.begin({"id": "open", "app": "hub", "path": first["path"]})["url"].endswith(first["path"])
    assert all(p["id"] != "order" for t in ("imprimir el mapa", "un cartel del mapa") for p in can.plans(t)["plans"])


def test_everything_there_is_and_ranking_the_options_of_others(house):
    hub, _, _ = house
    can = hub.facet("can")
    all_ = can.everything()
    assert {r["id"] for r in all_["rows"]} >= {"workshop:relief", "workshop:lighten"} and can.one("workshop:relief")["plan"]["with"]["kind"] == "map"
    assert can.everything(q="ligera")["rows"][0]["id"] == "workshop:lighten"
    notes = can.rank("que lo lea en voz alta", [{"does": says("Lee el texto en voz alta")}, {"does": says("Crea una presentación")}])
    assert notes[0] > 0.8 and notes[1] == 0.0


def test_what_an_app_declared_yesterday_is_read_from_its_history(tmp_path):
    import json
    import os
    import subprocess
    from types import SimpleNamespace

    from hoard_link.hub.can_news import News

    env = {**os.environ, "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.com",
           "GIT_AUTHOR_DATE": "2026-01-02T10:00:00+0000", "GIT_COMMITTER_DATE": "2026-01-02T10:00:00+0000"}
    manifest = tmp_path / "hoard.json"
    manifest.write_text(json.dumps({"id": "workshop", "x-family": {}}), encoding="utf-8")
    for args in (["init", "-q"], ["add", "hoard.json"], ["commit", "-qm", "one"]):
        subprocess.run(["git", *args], cwd=tmp_path, env=env, check=True)
    hub = SimpleNamespace(get=lambda _app: SimpleNamespace(manifest_path=str(manifest)))
    assert News._before(SimpleNamespace(can=SimpleNamespace(hub=hub)), "workshop") == set()
    hub.get = lambda _app: None
    assert News._before(SimpleNamespace(can=SimpleNamespace(hub=hub)), "workshop") is None
