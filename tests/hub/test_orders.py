"""Orders: a sentence becomes pieces of several apps, made on their own, checked and decided one by one."""

from __future__ import annotations

import json
import struct
import threading
import time
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

import pytest
from PIL import Image, ImageDraw

from hoard_link import fam_materials as fm
from hoard_link.hub import tools
from hoard_link.hub.order_checks import mesh_colours, share
from hoard_link.hub.materials_graph import Registry
from hoard_link.hub.order_plan import Planner
from hoard_link.hub.order_words import details_in, merge, read

from ._hub_fakes import http, serve, ui_headers, wait_for
from .test_materials import App, _label, family  # noqa: F401 - the fixture


def _does(es, en):
    return {"es": es, "en": en}


NOVEL = {"things": [{"kind": "character", "type": "character", "label": _label("Personaje"), "formats": ["character/json", "text/markdown"]},
                    {"kind": "chapter", "type": "text", "label": _label("Capítulo"), "formats": ["text/markdown"]},
                    {"kind": "note", "type": "text", "label": _label("Nota"), "formats": ["text/markdown"]}],
         "accepts": [{"type": "text", "tool": "note_add", "args": {"text": "$text"}, "gives": {"kind": "note", "id": "id"}, "does": _does("Guarda una nota", "Saves a note")}]}
STUDIO = {"things": [{"kind": "actor", "type": "character", "label": _label("Actor"), "formats": ["character/json"]},
                     {"kind": "picture", "type": "image", "label": _label("Lámina"), "formats": ["image/png"]},
                     {"kind": "cut", "type": "data", "label": _label("Montaje"), "formats": ["data/json"]},
                     {"kind": "film", "type": "video", "label": _label("Película"), "formats": ["video/mp4"]}],
          "accepts": [{"type": "character/json", "tool": "actor_import", "args": {"card": "$json"}, "gives": {"kind": "actor", "id": "id"}, "does": _does("Recibe un personaje", "Receives a character")},
                      {"type": ["image/png"], "tool": "picture_import", "args": {"path": "$path"}, "gives": {"kind": "picture", "id": "id"}, "does": _does("Guarda la imagen", "Saves the picture")},
                      {"type": "text", "tool": "cut_new", "args": {"script": "$text", "title": "$title?"}, "gives": {"kind": "cut", "id": "id"}, "does": _does("Empieza un montaje con el guion", "Starts a cut from the script")},
                      {"type": "text", "tool": "film_quick", "args": {"script": "$text"}, "gives": {"kind": "film", "id": "id"}, "does": _does("Rueda un vídeo corto del texto", "Shoots a short video of the text"),
                       "time": "minutes", "needs": ["gpu"]},
                      {"type": "image", "into": "cut", "tool": "cut_add", "args": {"cut": "$into", "path": "$path"}, "does": _does("Añade la imagen al montaje", "Adds the picture to the cut")}],
          "delivers": [{"kind": "actor", "tool": "actor_draw", "args": {"actor": "$id"}, "gives": {"kind": "picture", "id": "id"}, "does": _does("Dibuja al personaje", "Draws the character"), "time": "minutes",
                        "needs": ["gpu"], "says": "prompt"},
                       {"kind": "cut", "tool": "cut_render", "args": {"cut": "$id"}, "gives": {"kind": "film", "id": "id"}, "does": _does("Monta el vídeo", "Edits the video"), "time": "minutes", "needs": ["gpu"]}]}
FORGE = {"things": [{"kind": "model", "type": "mesh", "label": _label("Modelo"), "formats": ["mesh/stl"]}, {"kind": "statue", "type": "mesh", "label": _label("Estatua"), "formats": ["mesh/3mf"]}],
         "accepts": [{"type": "image", "tool": "sculpt", "args": {"path": "$path"}, "gives": {"kind": "model", "id": "id"}, "does": _does("Esculpe un modelo a partir de la imagen", "Sculpts a model from the picture"),
                      "time": "minutes", "needs": ["gpu"], "quality": "guess"}],
         "delivers": [{"kind": "model", "tool": "render", "args": {"model": "$id"}, "gives": {"type": "image/png", "path": "path"}, "does": _does("Saca un render del modelo", "Renders the model"),
                       "asks": [{"arg": "view", "label": _does("Vista", "View"), "options": [{"value": "front", "label": _does("De frente", "From the front")}, {"value": "back", "label": _does("De espaldas", "From behind")}]}]},
                      {"kind": "model", "tool": "statue_make", "args": {"model": "$id"}, "gives": {"kind": "statue", "id": "id"}, "does": _does("Prepara la figura para imprimir", "Prepares the figure to print"),
                       "asks": [{"arg": "size_mm", "label": _does("Alto en mm", "Height in mm"), "required": True, "default": 80}]}]}

STL = ("solid s\n" + "".join(f"facet normal 0 0 0\nouter loop\n{''.join(f'vertex {x} {y} {z}' + chr(10) for x, y, z in tri)}endloop\nendfacet\n" for tri in (
    ((0, 0, 0), (0, 9, 0), (9, 0, 0)), ((0, 0, 0), (9, 0, 0), (0, 0, 9)), ((0, 0, 0), (0, 0, 9), (0, 9, 0)), ((9, 0, 0), (0, 9, 0), (0, 0, 9)))) + "endsolid s\n")


class Maker(App):
    """An app whose things are files on disk."""

    def make(self, kind, title, path, **more):
        n = str(len(self.things) + 1)
        self.things[(kind, n)] = {"title": title, "body": "", "file": str(path), "updated": fm.iso(time.time()), "revision": f"r{n}", **more}
        return {"id": n}

    def _material(self, ref, type_):
        t = self.things.get((ref.kind, ref.id))
        return fm.file(t["file"]) if t and t.get("file") else super()._material(ref, type_)

    def _preview(self, ref):
        t = self.things.get((ref.kind, ref.id))
        return [fm.image(t["file"])] if t and str(t.get("file")).endswith(".png") else super()._preview(ref)


def _portrait(path, words):
    """A picture that shows what it is told: the dress takes the colour that is asked for."""
    picture = Image.new("RGB", (320, 480), (235, 230, 220))
    draw = ImageDraw.Draw(picture)
    draw.ellipse((120, 40, 200, 130), fill=(210, 170, 140))
    draw.polygon([(160, 130), (80, 430), (240, 430)], fill=(190, 20, 30) if "rojo" in words else (30, 60, 180) if "azul" in words else (120, 120, 118))
    picture.save(path)


@pytest.fixture
def house(family, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr("tests.hub.test_materials.App", Maker)
    add, new_hub = family
    files = tmp_path / "files"
    files.mkdir()
    novel = add("novel", NOVEL)
    novel.put("character", "1", "Odila Brenn", '{"name": "Odila Brenn", "appearance": "capa corta"}')
    studio, forge = add("studio", STUDIO), add("forge", FORGE)
    told = []

    def file(name):
        return files / f"{len(list(files.iterdir()))}-{name}"

    def draw(a):
        told.append(a.get("prompt", ""))
        path = file("p.png")
        _portrait(path, told[-1])
        return studio.make("picture", "Odila", path)

    def shoot(a):
        path = file("v.mp4")
        path.write_bytes(b"not a video")
        return studio.make("film", "Vídeo", path)
    studio.handlers = {"actor_import": lambda a: studio.make("actor", a["card"]["name"], ""), "picture_import": lambda a: studio.make("picture", "x", a["path"]), "actor_draw": draw,
                       "cut_new": lambda a: studio.make("cut", a.get("title") or "", ""), "cut_add": lambda a: {"ok": True}, "cut_render": shoot, "film_quick": shoot}

    def mesh(kind):
        def run(a):
            path = file("m.stl")
            path.write_text(STL)
            return forge.make(kind, "Modelo", path)
        return run

    def render(a):
        path = file("r.png")
        _portrait(path, told[-1] if told else "")
        return {"path": str(path)}
    forge.handlers = {"sculpt": mesh("model"), "statue_make": mesh("statue"), "render": render}
    hub = new_hub()
    hub.facet("materials").refresh_all()
    return {"hub": hub, "new_hub": new_hub, "novel": novel, "studio": studio, "forge": forge, "told": told, "add": add}


def _until(hub, key, *states, seconds=30):
    def seen():
        found = hub.facet("orders").view(key)["order"]
        return found if found["state"] in states else None
    out = wait_for(seen, seconds)
    assert out, [(p["id"], p["title"], p["state"], p["error"]) for p in hub.facet("orders").view(key)["order"]["pieces"]]
    return out


def _piece(order, name):
    return next(p for p in order["pieces"] if p["name"]["es"] == name)


ORDER = "haced el arte de este personaje con el vestido rojo, su modelo 3D, un render y una figura para imprimir a partir de ese modelo"


# ---- reading --------------------------------------------------------------------------------------------------------------------

def test_a_sentence_is_split_into_what_comes_out_and_of_what():
    character = {"type": "character", "title": "Odila"}
    got = read("haced el arte de este personaje, la escena en vídeo, sus modelos 3D, un render y una figura para imprimir a partir de esos modelos", [character])
    assert [w.noun.es for w in got.wants] == ["Arte", "Vídeo", "Modelo 3D", "Render", "Figura"]
    assert [[r.get("want") for r in w.refs if "want" in r] for w in got.wants] == [[], [], [], [2], [2]]
    assert got.wants[4].printable and got.wants[1].refs[0]["soft"] is True
    got = read("Make the art of this character with a red dress, its 3D model, a render and a printable figure from that model", [character])
    assert [w.to for w in got.wants] == ["image", "mesh", "image", "mesh"] and got.lang == "en" and got.details[0]["colour"] == "red" and got.wants[3].refs == [{"want": 1, "strong": True}]
    got = read("saca el acta de esta reunión y una presentación de 8 diapositivas a partir del acta", [{"type": "audio", "title": "Reunión"}])
    assert [w.to for w in got.wants] == ["text", "deck"] and got.wants[1].refs == [{"want": 0, "strong": True}] and got.params == {"slides": 8}


def test_measures_formats_one_for_each_and_what_goes_in_what():
    parts = [{"type": "mesh"}, {"type": "mesh"}]
    got = read("una foto y la ficha de cada una de estas piezas", parts)
    assert all(w.each for w in got.wants) and [w.to for w in got.wants] == ["image", "product"]
    got = read("haz un libro de este viaje en PDF con las fotos del álbum", [{"type": "place"}, {"type": "image"}])
    assert [w.to for w in got.wants] == ["document/pdf"] and len(got.wants[0].refs) == 2
    got = read("una canción para el tráiler y el tráiler de este capítulo", [{"type": "text"}])
    assert [w.noun.es for w in got.wants] == ["Música", "Tráiler"] and {"want": 0, "strong": False} in got.wants[1].refs
    assert read("una maqueta de 15 cm de este mapa", [{"type": "image"}]).params == {"size_mm": 150.0}
    assert read("un informe y unas diapositivas").params == {}
    assert [d["text"] for d in details_in("con el vestido rojo y sin sombrero")] == ["vestido rojo", "sin sombrero"]


def test_what_a_model_understood_is_added():
    base = read("lo de siempre para Odila", [{"type": "character"}])
    assert base.wants == []
    got = merge(base, {"pieces": [{"type": "image", "name": "Retrato"}, {"type": "mesh", "name": "Busto", "from_pieces": [0], "printable": True}, {"type": "spaceship", "name": "x"}], "keep": ["capa corta"]})
    assert [w.to for w in got.wants] == ["image", "mesh"] and got.wants[1].refs == [{"want": 0, "strong": True}] and got.wants[1].printable and got.details == [{"text": "capa corta"}]


# ---- the plan --------------------------------------------------------------------------------------------------------------------------

def test_the_plan_comes_from_what_the_apps_declare(house):
    got = tools.call(house["hub"], "hub_order_plan", {"words": ORDER, "things": ["hoard://novel/character/1"]})
    assert [(p["name"]["es"], [s["tool"] for s in p["steps"]]) for p in got["pieces"]] == [
        ("Arte", ["actor_import", "actor_draw"]), ("Modelo 3D", ["sculpt"]), ("Render", ["render"]), ("Figura", ["statue_make"])]
    art, model, render, figure = got["pieces"]
    assert model["after"] == [art["id"]] and render["after"] == figure["after"] == [model["id"]] and art["says"] and not model["says"]
    assert [q["value"] for q in got["questions"]] == [80] and got["title"] == "Odila Brenn: arte, modelo 3D, render y figura" and got["took_ms"] < 1500
    without = tools.call(house["hub"], "hub_order_plan", {"words": ORDER, "things": ["hoard://novel/character/1"], "drop": [model["id"]]})
    assert [p["name"]["es"] for p in without["pieces"]] == ["Arte"]
    sized = tools.call(house["hub"], "hub_order_plan", {"words": "una figura de 12 cm para imprimir de este personaje", "things": ["hoard://novel/character/1"]})
    assert sized["questions"] == [] and sized["pieces"][-1]["args"] == {"size_mm": 120.0}
    assert [(p["type"], p["implicit"]) for p in sized["pieces"]] == [("image", True), ("mesh", False)]                      # what is worth seeing on the way is a piece too


def test_a_new_app_takes_part_by_itself(house):
    asked = {"words": "haz un tapiz de este personaje", "things": ["hoard://novel/character/1"]}
    assert tools.call(house["hub"], "hub_order_plan", asked)["unclear"] is True
    house["add"]("loom", {"things": [{"kind": "tapestry", "type": "design", "label": {"es": "Tapiz", "en": "Tapestry"}, "formats": ["image/png"]}],
                          "accepts": [{"type": "text", "tool": "weave", "args": {"text": "$text"}, "gives": {"kind": "tapestry", "id": "id"}, "does": _does("Teje un tapiz", "Weaves a tapestry")}]})
    house["hub"].rescan()
    house["hub"].facet("materials").read_ports()
    got = tools.call(house["hub"], "hub_order_plan", asked)
    assert [(p["name"]["es"], p["app"]) for p in got["pieces"]] == [("Tapiz", "loom")]


def test_what_is_missing_is_asked_with_the_likeliest_answer(house):
    house["novel"].put("chapter", "7", "La tormenta", "Llueve.", updated="2026-12-20T10:00:00Z")
    house["novel"].put("chapter", "8", "El mapa", "Sube.", updated="2026-12-21T10:00:00Z")
    house["hub"].facet("materials").refresh("novel", full=True)
    got = tools.call(house["hub"], "hub_order_plan", {"words": "haz el vídeo de este capítulo"})
    assert [q["label"]["es"] for q in got["questions"]] == ["¿Qué capítulo?"] and got["questions"][0]["value"] == "hoard://novel/chapter/8" and len(got["questions"][0]["options"]) >= 2
    other = tools.call(house["hub"], "hub_order_plan", {"words": "haz el vídeo de este capítulo", "answers": {got["questions"][0]["id"]: "hoard://novel/chapter/7"}})
    assert other["things"][0]["title"] == "La tormenta" and other["pieces"][0]["title"] == "Vídeo de La tormenta"
    named = tools.call(house["hub"], "hub_order_plan", {"words": "el retrato de Odila Brenn"})
    assert named["things"][0]["uri"] == "hoard://novel/character/1" and named["pieces"][0]["title"] == "Retrato de Odila Brenn"


def test_what_goes_in_a_piece_is_put_in_it(house):
    house["novel"].put("chapter", "7", "La tormenta", "Llueve.")
    house["hub"].facet("materials").refresh("novel", full=True)
    got = tools.call(house["hub"], "hub_order_plan", {"words": "el arte de este personaje y el vídeo de este capítulo", "things": ["hoard://novel/character/1", "hoard://novel/chapter/7"]})
    film = next(p for p in got["pieces"] if p["name"]["es"] == "Vídeo")
    art = next(p for p in got["pieces"] if p["name"]["es"] == "Arte")
    assert [s["tool"] for s in film["steps"]] == ["cut_new", "cut_add", "cut_render"] and film["adds"][0]["from"] == {"piece": art["id"]} and film["after"] == [art["id"]]


# ---- made on its own ------------------------------------------------------------------------------------------------------------------------

def test_an_order_makes_itself_and_not_like_that_goes_where_it_is_heard(house):
    hub = house["hub"]
    begun = tools.call(hub, "hub_order_start", {"words": ORDER, "things": ["hoard://novel/character/1"]})
    assert begun["ok"] and begun["order"]["state"] == "working"
    order = _until(hub, begun["order"]["id"], "deciding")
    assert [p["state"] for p in order["pieces"]] == ["ready"] * 4 and "vestido rojo" in house["told"][0]
    art, figure = _piece(order, "Arte"), _piece(order, "Figura")
    assert art["checks"]["ok"] is True and any("vestido rojo: está" in n["es"] for n in art["checks"]["notes"])
    assert dict(house["forge"].calls)["statue_make"] == {"model": "1", "size_mm": 80} and figure["hears"]["piece"] == art["id"]
    assert len(hub.facet("orders").waiting()) == 4 and tools.call(hub, "hub_orders", {})["ready"] == 4
    kept = tools.call(hub, "hub_order_decide", {"id": order["id"], "pieces": [_piece(order, "Render")["id"]], "decision": "keep"})
    assert kept["order"]["kept"] == 1

    said = tools.call(hub, "hub_order_decide", {"id": order["id"], "pieces": [figure["id"]], "decision": "change", "note": "más vieja y con el vestido azul"})
    assert said["on"] == [art["id"]] and len(said["also"]) == 3                        # the model, the render and the figure come from it
    order = _until(hub, order["id"], "deciding")
    assert len(house["told"]) == 2 and "más vieja" in house["told"][1] and [d["text"] for d in order["details"]] == ["vestido azul"]
    assert _piece(order, "Arte")["version"] == 2 and _piece(order, "Arte")["versions"][0]["result"]["uri"].startswith("hoard://studio/picture/")
    assert _piece(order, "Arte")["result"]["uri"] != _piece(order, "Arte")["versions"][0]["result"]["uri"]

    back = tools.call(hub, "hub_order_undo", {"undo": said["undo"]})["order"]
    assert _piece(back, "Render")["state"] == "kept" and _piece(back, "Arte")["result"]["uri"] == art["result"]["uri"] and [d["text"] for d in back["details"]] == ["vestido rojo"]
    gone = tools.call(hub, "hub_order_decide", {"id": order["id"], "pieces": [_piece(back, "Modelo 3D")["id"]], "decision": "discard"})
    assert [(p["name"]["es"], p["state"]) for p in gone["order"]["pieces"]] == [("Arte", "ready"), ("Modelo 3D", "discarded"), ("Render", "kept"), ("Figura", "discarded")]


def test_a_decision_said_twice_is_undone_once(house):
    hub = house["hub"]
    order = _until(hub, tools.call(hub, "hub_order_start", {"words": ORDER, "things": ["hoard://novel/character/1"]})["order"]["id"], "deciding")
    piece = _piece(order, "Render")["id"]
    now = lambda: next(p["state"] for p in tools.call(hub, "hub_order", {"id": order["id"]})["order"]["pieces"] if p["id"] == piece)
    for decision, state in (("keep", "kept"), ("discard", "discarded")):
        twice = [tools.call(hub, "hub_order_decide", {"id": order["id"], "pieces": [piece], "decision": decision}) for _ in range(2)]
        assert now() == state and twice[0]["undo"] == twice[1]["undo"]
        tools.call(hub, "hub_order_undo", {"undo": twice[1]["undo"]})
        assert now() == "ready"


def test_a_measure_goes_to_the_step_that_asks_for_it(house):
    hub = house["hub"]
    begun = tools.call(hub, "hub_order_start", {"words": ORDER, "things": ["hoard://novel/character/1"]})
    order = _until(hub, begun["order"]["id"], "deciding")
    figure = _piece(order, "Figura")
    said = tools.call(hub, "hub_order_decide", {"id": order["id"], "pieces": [figure["id"]], "decision": "change", "note": "de 12 cm"})
    assert said["on"] == [figure["id"]] and not said["also"]
    order = _until(hub, order["id"], "deciding")
    assert dict(house["forge"].calls)["statue_make"]["size_mm"] == 120 and len(house["told"]) == 1 and _piece(order, "Arte")["version"] == 1
    assert not any(p["behind"] for p in order["pieces"])                               # the height of the figure is nothing the portrait has missed
    turned = tools.call(hub, "hub_order_decide", {"id": order["id"], "pieces": [_piece(order, "Render")["id"]], "decision": "change", "note": "de espaldas"})
    assert turned["on"] == [_piece(order, "Render")["id"]] and not turned["also"]             # what the step offers to choose is not for the portrait
    order = _until(hub, order["id"], "deciding")
    assert dict(house["forge"].calls)["render"]["view"] == "back"
    tools.call(hub, "hub_order_undo", {"undo": turned["undo"]})
    back = tools.call(hub, "hub_order_undo", {"undo": said["undo"]})["order"]
    assert _piece(back, "Figura")["args"]["size_mm"] == 80 and _piece(back, "Figura")["result"]["uri"] == figure["result"]["uri"]
    both = tools.call(hub, "hub_order_decide", {"id": order["id"], "pieces": [figure["id"]], "decision": "change", "note": "de 10 cm y con el vestido azul"})
    assert both["on"] == [_piece(order, "Arte")["id"]]                                 # the dress is heard by the portrait, the height by the figure
    _until(hub, order["id"], "deciding")
    assert dict(house["forge"].calls)["statue_make"]["size_mm"] == 100 and "azul" in house["told"][-1]


def test_what_a_step_offers_is_chosen_without_words(house):
    hub = house["hub"]
    begun = tools.call(hub, "hub_order_start", {"words": ORDER, "things": ["hoard://novel/character/1"]})
    order = _until(hub, begun["order"]["id"], "deciding")
    render = _piece(order, "Render")
    offer = next(o for o in render["offers"] if o["arg"] == "view")
    assert offer["label"]["es"] == "Vista" and [o["value"] for o in offer["options"]] == ["front", "back"]
    same = tools.call(hub, "hub_order_decide", {"id": order["id"], "pieces": [render["id"]], "decision": "change", "values": {"view": "sideways", "colour": "red"}})
    assert same["ok"] is False and same["error"]["es"] == "Di qué cambia"
    turned = tools.call(hub, "hub_order_decide", {"id": order["id"], "pieces": [render["id"]], "decision": "change", "values": {"view": "back"}})
    assert turned["on"] == [render["id"]] and not turned["also"]
    order = _until(hub, order["id"], "deciding")
    render = _piece(order, "Render")
    assert dict(house["forge"].calls)["render"]["view"] == "back" and render["versions"][0]["note"] == "Vista: De espaldas" and not render["notes"]
    assert next(o for o in render["offers"] if o["arg"] == "view")["value"] == "back"
    was = render["versions"][0]
    again = hub.facet("orders").restore({"id": order["id"], "version": was["id"]})
    held = _piece(again["order"], "Render")
    assert "view" not in held["args"] and held["result"]["preview"] != render["result"]["preview"] and [v["note"] for v in held["versions"]] == ["", "Vista: De espaldas"]
    render = _piece(tools.call(hub, "hub_order_undo", {"undo": again["undo"]})["order"], "Render")
    assert render["args"]["view"] == "back" and [v["note"] for v in render["versions"]] == ["Vista: De espaldas"]     # what is there again is not an earlier one
    both = tools.call(hub, "hub_order_decide", {"id": order["id"], "pieces": [render["id"]], "decision": "change", "note": "con el vestido azul", "values": {"view": "front"}})
    assert both["on"] == [_piece(order, "Arte")["id"]] and render["id"] in both["also"]       # the dress goes to the portrait, the view stays with the render
    _until(hub, order["id"], "deciding")
    assert dict(house["forge"].calls)["render"]["view"] == "front" and "azul" in house["told"][-1]


def _plan(apps, words, *things):
    registry = Registry([{"id": key, "name": key.title(), "family": {"materials": {"v": 1, **family_}}} for key, family_ in apps.items()])
    rows = [{"uri": f"hoard://{app}/{kind}/1", "title": title, "holder": registry.holder(app, kind), "type": registry.holder(app, kind).type} for app, kind, title in things]
    return Planner(registry, read(words, rows), rows, status=lambda app: {"running": True, "can_start": True}).build()


SMITHY = {"things": [{"kind": "part", "type": "mesh", "label": _label("Pieza"), "formats": ["mesh/3mf", "mesh/step"]}, {"kind": "guess", "type": "mesh", "label": _label("Malla generada"), "formats": ["mesh/glb", "mesh/stl"]},
                     {"kind": "model", "type": "mesh", "label": _label("Modelo"), "formats": ["mesh/3mf", "mesh/stl"]}],
          "accepts": [{"type": "text", "tool": "part_design", "args": {"text": "$text"}, "gives": {"kind": "part", "id": "id"}, "does": _does("Diseña la pieza que se pide", "Designs the part that is asked for")},
                      {"type": "image", "tool": "part_copy", "args": {"path": "$path"}, "gives": {"kind": "part", "id": "id"}, "does": _does("Copia la pieza plana de la foto", "Copies the flat part of the photo")},
                      {"type": "image", "tool": "guess", "args": {"path": "$path"}, "gives": {"kind": "guess", "id": "id"}, "does": _does("Genera una figura 3D de la imagen", "Generates a 3D figure"), "time": "minutes", "needs": ["gpu"],
                       "quality": "guess"},
                      {"type": "mesh", "tool": "figure_ready", "args": {"path": "$path"}, "gives": {"kind": "model", "id": "id"}, "does": _does("Prepara la figura para imprimir", "Gets the figure ready to print"), "time": "minutes",
                       "asks": [{"arg": "height_mm", "label": _does("Alto en mm", "Height in mm"), "default": 80}]}]}
EASEL = {"things": [{"kind": "poster", "type": "image", "label": _label("Lámina"), "formats": ["image/png"]}],
         "accepts": [{"type": "text", "tool": "paint", "args": {"text": "$text"}, "gives": {"kind": "poster", "id": "id"}, "does": _does("Pinta la imagen de un texto", "Paints a picture of a text"), "time": "minutes", "needs": ["gpu"],
                      "says": "text"}]}
CLERK = {"things": [{"kind": "sheet", "type": "text", "label": _label("Hoja"), "formats": ["text/markdown"]}],
         "accepts": [{"type": "text", "tool": "sheet_check", "args": {"text": "$text"}, "gives": {"kind": "sheet", "id": "id"}, "does": _does("Revisa el texto", "Checks the text"), "time": "minutes"}]}


def test_a_figure_is_imagined_and_a_hook_is_designed():
    apps, picture = {"smithy": SMITHY, "easel": EASEL, "clerk": CLERK}, ("easel", "poster", "Dragón")
    way = lambda words, *things: [(p["name"]["es"], [s["tool"] for s in p["steps"]], p["from"]) for p in _plan(apps, words, *things)["pieces"]]  # noqa: E731
    got = _plan(apps, "una figura de 12 cm para imprimir de esta imagen", picture)["pieces"]
    assert [[s["tool"] for s in p["steps"]] for p in got] == [["guess"], ["figure_ready"]] and got[1]["args"]["height_mm"] == 120
    assert [w[1] for w in way("una figura de un dragón para imprimir")] == [["paint"], ["guess"], ["figure_ready"]]
    assert way("un gancho para la puerta para imprimir") == [("Pieza", ["part_design"], {"words": "1"})]
    assert [w[1] for w in way("una pieza como la de esta foto para imprimir", picture)] == [["part_copy"]]
    assert way("un retrato de una farera y su modelo 3D")[1][1:] == (["guess"], {"piece": "p1"})
    assert {w[0]: w[1] for w in way("a hook for the door and a poster of a lighthouse")} == {"Pieza": ["part_design"], "Cartel": ["paint"]}
    assert [w[2] for w in way("tres llaveros con mi nombre")] == [{"words": "1"}] * 3
    titles = lambda words, *things: [p["title"] for p in _plan(apps, words, *things)["pieces"]]  # noqa: E731
    assert titles("una figura de un dragón de 12 cm para imprimir")[::2] == ["Imagen de un dragón", "Figura de un dragón"]
    assert titles("un gancho para la puerta para imprimir") == ["Gancho para la puerta"] and titles("tres llaveros con mi nombre")[1] == "Llavero con mi nombre 2"
    alone = _plan(apps, "un cuento de una farera y su portada")
    assert [p["name"]["es"] for p in alone["pieces"]] == ["Portada"] and [m["name"]["es"] for m in alone["missing"]] == ["Capítulo"]     # looking at a sentence does not make a story of it


def test_a_model_of_a_character_is_made_from_the_picture_of_the_same_order():
    """Though the card of the character brings a portrait that would do: what is said of the picture has to reach the model."""
    novel = {**NOVEL, "things": [{**NOVEL["things"][0], "formats": ["character/json", "image/png"]}]}
    plan = _plan({"novel": novel, "studio": STUDIO, "forge": FORGE}, "haz el arte de este personaje y su modelo 3D", ("novel", "character", "Marina"))
    art, model = plan["pieces"]
    assert art["name"]["es"] == "Arte" and model["from"] == {"piece": art["id"]}
    alone = _plan({"novel": novel, "studio": STUDIO, "forge": FORGE}, "haz un modelo 3D de este personaje", ("novel", "character", "Marina"))
    assert [p["from"] for p in alone["pieces"]] == [{"thing": "t0"}]                    # and by itself, from the portrait it has


def test_what_is_already_in_front_is_not_made_again():
    talk = {"things": [{"kind": "minutes", "type": "text", "label": {"es": "Acta", "en": "Minutes"}, "formats": ["text/markdown"]}],
            "delivers": [{"kind": "minutes", "tool": "wants", "args": {"id": "$id"}, "gives": {"type": "text/markdown", "text": "text"}, "does": _does("Saca lo que se pidió", "Takes out what was asked for")}]}
    plan = _plan({"talk": talk}, "saca el acta de esta reunión", ("talk", "minutes", "Acta: reunión del lunes"))
    assert plan["pieces"][0]["steps"] == [] and plan["pieces"][0]["title"] == "Acta: reunión del lunes"


def test_what_opens_or_looks_does_not_make_and_a_clip_kept_as_a_picture_is_a_video():
    kinds = {"things": [{"kind": "asset", "type": "image", "label": _label("Archivo"), "formats": ["image/png", "video/mp4"]}],
             "accepts": [{"type": "text", "tool": "trailer_make", "args": {"text": "$text"}, "gives": {"kind": "asset", "id": "id", "formats": ["video/mp4"]}, "does": _does("Hace el tráiler del texto", "Makes the trailer of the text"),
                          "time": "minutes"}]}
    plan = _plan({"novel": NOVEL, "studio": kinds}, "haz el tráiler de este capítulo", ("novel", "chapter", "3. La lámpara"))
    assert [p["tool"] for p in plan["pieces"][0]["steps"]] == ["trailer_make"]
    looks = {"things": [{"kind": "split", "type": "mesh", "label": _label("Partición"), "formats": ["mesh/3mf"]}],
             "accepts": [{"type": "mesh", "tool": "cut_open", "args": {"path": "$path"}, "gives": {"kind": "split", "id": "id"}, "does": _does("Busca por dónde partir la figura para imprimirla", "Looks for where to split the figure to print it"), "time": "minutes"}]}
    plan = _plan({"looks": looks, "forge": FORGE}, "haz una figura para imprimir de este modelo", ("forge", "model", "Marina"))
    assert plan["pieces"][0]["steps"][-1]["tool"] == "statue_make"


def test_what_shows_its_title_carries_that_of_what_it_is_about(house):
    crew = house["hub"].facet("orders").crew
    things = [{"id": "t0", "title": "La tormenta", "type": "text"}, {"id": "t1", "title": "Marina", "type": "character"}]
    called = lambda kind, thing: crew._called({"things": things, "pieces": []}, {"title": "Pieza de algo", "type": kind, "from": {"thing": thing}})  # noqa: E731
    assert [called(k, "t0") for k in ("deck", "video/mp4", "image/png", "product")] == ["La tormenta"] * 4        # a poster does not say «Poster of…»
    assert called("mesh", "t1") == called("image", "t1") == "Pieza de algo"


def test_minutes_wait_for_a_model_and_nothing_else_passes_for_them(house, monkeypatch):
    from hoard_link.hub import order_run
    monkeypatch.setattr(order_run, "HOLD_S", 0.6)
    model, words = {"up": False}, []

    def minutes(a):
        words.append(a)
        return {"text": "Acta\n\nSe decide el papel.", "title": "Acta"} if model["up"] else {"status": "no_model", "detail": "the registry lists models for 'llm' but none is resident"}
    talk = house["add"]("talk", {"things": [{"kind": "recording", "type": "audio", "label": _label("Grabación"), "formats": ["text/plain"]}],
                                 "delivers": [{"kind": "recording", "tool": "minutes", "args": {"id": "$id"}, "gives": {"type": "text/markdown", "text": "text"}, "does": _does("Escribe el acta de la reunión", "Writes the minutes of the meeting"),
                                               "time": "minutes", "needs": ["model"]},
                                              {"kind": "recording", "tool": "wants", "args": {"id": "$id"}, "gives": {"type": "text/markdown", "text": "text"}, "does": _does("Saca lo que se pidió", "Takes out what was asked for")}]})
    talk.put("recording", "1", "Reunión del lunes", "Hola")
    talk.handlers = {"minutes": minutes, "wants": lambda a: {"text": "Una lista"}}
    hub = house["hub"]
    hub.rescan()
    hub.facet("materials").refresh_all()
    begun = tools.call(hub, "hub_order_start", {"words": "saca el acta de esta reunión", "things": ["hoard://talk/recording/1"]})
    assert begun["ok"] and [s["tool"] for s in begun["order"]["pieces"][0]["steps"]] == ["minutes"]

    def held():
        piece = hub.facet("orders").view(begun["order"]["id"])["order"]["pieces"][0]
        return piece if piece["held"] else None
    piece = wait_for(held, 20)
    assert piece["held"]["es"].startswith("Espera a que haya un modelo") and piece["state"] == "waiting" and not any(name == "wants" for name, _ in talk.calls)
    model["up"] = True
    order = _until(hub, begun["order"]["id"], "deciding", seconds=40)
    assert order["pieces"][0]["held"] is None and len(words) >= 2


def test_what_an_app_says_when_nobody_can_think():
    from hoard_link.hub.order_run import Crew
    steps = {"steps": [{"needs": []}]}
    assert Crew._no_model(steps, {"detail": "HTTP 400: No language model answered (Unavailable: llm unavailable)"}) is True
    assert Crew._no_model(steps, {"detail": "the model is not available: download it first"}) is False         # one that draws, not one that writes
    assert Crew._plain("Para leer esto hace falta otra cosa / Reading this takes something else", "Vulcan's Hoard") == {
        "es": "Vulcan: Para leer esto hace falta otra cosa", "en": "Vulcan: Reading this takes something else"}


def test_from_the_minutes_reaches_only_what_it_was_said_of():
    wants = read("saca el acta de esta reunión y una presentación a partir del acta", []).wants
    assert [w.noun.es for w in wants] == ["Acta", "Presentación"]
    assert not any("want" in r for r in wants[0].refs) and any(r.get("want") == 0 for r in wants[1].refs)


def test_a_weak_piece_is_made_again_before_it_is_shown(house):
    drawn, good = [], house["studio"].handlers["actor_draw"]

    def first_blank(a):
        drawn.append(a["prompt"])
        got = good(a)
        if len(drawn) == 1:
            Image.new("RGB", (320, 480), "white").save(house["studio"].things[("picture", got["id"])]["file"])
        elif len(drawn) == 2:
            _portrait(house["studio"].things[("picture", got["id"])]["file"], "")         # the dress is not red
        return got
    house["studio"].handlers["actor_draw"] = first_blank
    begun = tools.call(house["hub"], "hub_order_start", {"words": "el retrato de Odila Brenn con el vestido rojo"})
    order = _until(house["hub"], begun["order"]["id"], "deciding")
    piece = order["pieces"][0]
    assert len(drawn) >= 2 and piece["checks"]["ok"] is True and all(v["weak"] for v in piece["versions"]) and "blanco" in piece["versions"][-1]["note"]


def test_a_tool_that_fails_is_said_and_another_way_is_taken(house):
    def broken(_a):
        return {"ok": False, "error": 'The build failed:\nTraceback (most recent call last):\n  File "w.py", line 22, in main\n    make()\nMemoryError: no hay memoria en la gráfica\n'}
    house["forge"].handlers["sculpt"] = broken
    begun = tools.call(house["hub"], "hub_order_start", {"words": "el modelo 3D y un render de Odila Brenn"})
    order = _until(house["hub"], begun["order"]["id"], "deciding", "stopped")
    model = _piece(order, "Modelo 3D")
    assert model["state"] == "stopped" and model["error"]["es"].endswith(": no hay memoria en la gráfica") and "Traceback" not in model["error"]["es"] and _piece(order, "Render")["stuck"] is True
    assert [w["actions"] for w in house["hub"].facet("orders").waiting() if w["stopped"]] == [["again"]]
    house["add"]("kiln", {"accepts": [{"type": "image", "tool": "bake", "args": {"path": "$path"}, "gives": {"type": "mesh/stl", "path": "path"}, "does": _does("Hace un modelo 3D", "Makes a 3D model"),
                                       "time": "hours", "quality": "guess"}]}, {"bake": lambda a: {"path": house["forge"].handlers["statue_make"](a) and house["forge"].things[("statue", str(len(house["forge"].things)))]["file"]}})
    house["hub"].rescan()
    house["hub"].facet("materials").read_ports()
    again = tools.call(house["hub"], "hub_order_decide", {"id": order["id"], "pieces": [model["id"]], "decision": "again"})
    assert again["ok"]
    order = _until(house["hub"], order["id"], "deciding", "stopped")
    assert _piece(order, "Modelo 3D")["state"] == "ready" and _piece(order, "Modelo 3D")["result"]["type"] == "mesh/stl"


def test_an_order_goes_on_after_the_hub_was_closed(house):
    asked, let = threading.Event(), threading.Event()
    sculpt = house["forge"].handlers["sculpt"]

    def slow(a):
        asked.set()
        let.wait(20)
        return sculpt(a)
    house["forge"].handlers["sculpt"] = slow
    begun = tools.call(house["hub"], "hub_order_start", {"words": ORDER, "things": ["hoard://novel/character/1"]})
    assert asked.wait(20)
    house["hub"].close()
    let.set()
    hub = house["new_hub"]()
    hub.facet("materials").runner.go_on()
    hub.facet("orders").crew.wake()
    order = _until(hub, begun["order"]["id"], "deciding", seconds=40)
    assert [p["state"] for p in order["pieces"]] == ["ready"] * 4 and len(house["told"]) == 1                 # the portrait is not drawn twice


def test_what_was_cut_short_is_made_the_same_way_again(house):
    begun_, polled, state = [], threading.Event(), {}

    def weave(a):
        begun_.append(a)
        path = Path(a["path"]).parent / f"cast{len(begun_)}.stl"
        path.write_text(STL)
        state["now"] = {"state": "working"} if len(begun_) == 1 else {"state": "done"}
        return {**loom.make("cast", "Modelo", path), "job": f"j{len(begun_)}"}

    def job_get(_a):
        polled.set()
        return state["now"]
    loom = house["add"]("loom", {"things": [{"kind": "cast", "type": "mesh", "label": _label("Modelo 3D"), "formats": ["mesh/stl"]}],
                                 "accepts": [{"type": "image", "tool": "weave", "args": {"path": "$path"}, "gives": {"kind": "cast", "id": "id"}, "does": _does("Hace un modelo 3D", "Makes a 3D model"), "time": "minutes",
                                              "quality": "exact", "wait": {"job": "job", "tool": "job_get", "args": {"id": "$job"}, "state": "state", "done": ["done"], "failed": ["failed"], "every_s": 1}}]},
                        {"weave": weave, "job_get": job_get})
    house["hub"].rescan()
    house["hub"].facet("materials").read_ports()
    begun = tools.call(house["hub"], "hub_order_start", {"words": "el modelo 3D de Odila Brenn"})
    assert _piece(begun["order"], "Modelo 3D")["app"] == "loom" and polled.wait(20)
    house["hub"].close()
    state["now"] = {"state": "failed", "error": "renders failed: ffmpeg exited 255"}      # its app was closed at the same time
    hub = house["new_hub"]()
    hub.facet("materials").runner.go_on()
    hub.facet("orders").crew.wake()
    order = _until(hub, begun["order"]["id"], "deciding", seconds=40)
    assert len(begun_) == 2 and _piece(order, "Modelo 3D")["result"]["uri"].startswith("hoard://loom/cast/")
    assert "sculpt" not in [name for name, _ in house["forge"].calls]                      # nor by a way that is not as good


def test_paused_and_another_day(house):
    hub = house["hub"]
    begun = tools.call(hub, "hub_order_start", {"words": ORDER, "things": ["hoard://novel/character/1"]})
    key = begun["order"]["id"]
    assert tools.call(hub, "hub_order_pause", {"id": key})["order"]["state"] == "paused"
    wait_for(lambda: hub.facet("orders").crew.busy() == 0, 15)
    made = tools.call(hub, "hub_order", {"id": key})["order"]["made"]
    assert made < 4
    tools.call(hub, "hub_order_pause", {"id": key, "paused": False})
    assert _until(hub, key, "deciding")["made"] == 4


def test_the_page_reads_orders_previews_and_files(house, tmp_path):
    hub = house["hub"]
    server = serve(hub)
    try:
        headers, base = ui_headers(hub), hub.config.url
        assert http(base + "/api/orders")[0] == 401
        status, begun = http(base + "/api/orders", {"words": "el modelo 3D y un render de Odila Brenn"}, headers=headers)
        assert status == 200, begun
        order = _until(hub, begun["order"]["id"], "deciding")
        render = _piece(order, "Render")
        status, seen = http(base + render["result"]["preview"], headers=headers)
        assert status == 200 and seen["blocks"][0]["as"] == "image" and seen["blocks"][0]["src"].startswith("/api/orders/asset?")
        assert render["result"]["file"].startswith("/api/orders/file?")
        status, shown = http(base + f"/api/orders/one?id={quote(order['id'])}", headers=headers)
        assert status == 200 and shown["order"]["pieces"][0]["result"]["preview"].startswith("/api/orders/preview?")
        assert [k["id"] for k in http(base + "/api/orders/kinds", headers=headers)[1]["kinds"]][:2] == ["figure", "trailer"]
        assert http(base + "/api/orders/waiting", headers=headers)[1]["count"] >= 2
        assert http(base + "/api/orders", {"words": "hola"}, headers=headers)[0] == 409
        photo = tmp_path / "busto.png"
        Image.new("RGB", (640, 480), (180, 40, 40)).save(photo)
        status, begun = http(base + "/api/orders", {"words": "el modelo 3D de esta imagen", "things": [{"path": str(photo)}]}, headers=headers)
        assert status == 200, begun
        status, seen = http(base + begun["order"]["things"][0]["preview"], headers=headers)       # a file in front is seen too, though it is no app's thing
        assert status == 200 and seen["blocks"][0]["as"] == "image" and urlopen(Request(base + seen["blocks"][0]["src"], headers=headers), timeout=20).read() == photo.read_bytes()
    finally:
        server.shutdown()


# ---- looking at colours -------------------------------------------------------------------------------------------------------------------------

def test_colours_are_measured_in_pictures_and_models(tmp_path):
    _portrait(tmp_path / "a.png", "rojo")
    with Image.open(tmp_path / "a.png") as picture:
        assert share(picture, "red") > 0.1 and share(picture, "blue") == 0
    import zipfile
    with zipfile.ZipFile(tmp_path / "m.3mf", "w") as box:
        box.writestr("3D/3dmodel.model", '<model><resources><basematerials id="1"><base name="a" displaycolor="#C01420FF"/></basematerials></resources></model>')
    assert mesh_colours(str(tmp_path / "m.3mf")) == [(192, 20, 32)]
    assert Path(tmp_path / "m.3mf").exists()


def test_colours_painted_on_the_points_of_a_model_count(tmp_path):
    red, points = (0.7, 0.1, 0.12), 9
    blob = struct.pack("<3f", *red) * points
    scene = json.dumps({"asset": {"version": "2.0"}, "bufferViews": [{"buffer": 0, "byteLength": len(blob)}], "accessors": [{"bufferView": 0, "componentType": 5126, "count": points, "type": "VEC3"}],
                        "meshes": [{"primitives": [{"attributes": {"COLOR_0": 0}}]}]}).encode()
    scene += b" " * (-len(scene) % 4)
    path = tmp_path / "m.glb"
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 20 + len(scene) + 8 + len(blob)) + struct.pack("<I4s", len(scene), b"JSON") + scene + struct.pack("<I4s", len(blob), b"BIN\0") + blob)
    assert mesh_colours(str(path)) == [(178, 26, 31)]


def test_the_files_of_something_just_made_are_waited_for(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from hoard_link.hub import order_checks
    (tmp_path / "gancho.stl").write_text(STL)
    answers = [{"ok": False, "reason": "not_found"}] * 2 + [{"ok": True, "path": str(tmp_path / "gancho.stl"), "type": "mesh/stl"}]
    monkeypatch.setattr(order_checks.time, "sleep", lambda _s: None)
    hub = SimpleNamespace(facet={"materials": SimpleNamespace(take=lambda _uri, _formats: answers.pop(0))}.get)
    assert order_checks.held_file(hub, {"uri": "hoard://smithy/part/1"}, "mesh")["path"].endswith("gancho.stl")
    monkeypatch.setattr(order_checks, "FILES_S", 0.0)
    answers.append({"ok": False, "reason": "not_found"})
    assert order_checks.held_file(hub, {"uri": "hoard://smithy/part/2"}, "mesh") == {"error": "not_found"}


def test_a_coloured_model_whose_parts_touch_has_no_holes(tmp_path):
    from types import SimpleNamespace

    from hoard_link.hub import order_checks

    def said(edges):
        found = {"measures": {"bbox_mm": [189, 174, 25], "watertight": False, "open_edges": edges, "nonmanifold_edges": 61648}}
        hub, notes = SimpleNamespace(get=lambda _id: None, facet=lambda _name: SimpleNamespace(validate=lambda _args: found)), order_checks.Notes()
        order_checks._prints(hub, "isla.3mf", {}, notes, {})
        return [n["es"] for n in notes]
    assert said(0) == ["La malla está cerrada", "189 × 174 × 25 mm"]
    assert said(12)[0] == "La malla tiene agujeros: no se puede laminar"

    coloured, whole, measured = tmp_path / "isla.3mf", tmp_path / "isla.stl", []
    coloured.write_bytes(b"parts")
    whole.write_bytes(b"one piece")
    files = SimpleNamespace(take=lambda _uri, formats: {"ok": True, "path": str(whole if formats == "mesh/stl" else coloured)})
    checks = SimpleNamespace(validate=lambda args: measured.append(args["path"]) or {"measures": {"bbox_mm": [189, 174, 25], "open_edges": 0}})
    hub = SimpleNamespace(get=lambda _id: None, facet={"materials": files, "piece_checks": checks}.get)
    assert order_checks.look(hub, {"id": "p1", "type": "mesh", "printable": True}, {"uri": "hoard://vulcan/terrain/1"}, [])["ok"] is True
    assert measured == [str(whole)]                                         # to print, it is measured in one piece


def test_a_file_is_called_by_its_heading_or_by_its_name(tmp_path):
    from hoard_link.hub.materials_run import titled
    for name, text, title in (("el-faro.md", "\n# La luz de guardia\n\nNadie.", "La luz de guardia"), ("el-faro.md", "Nadie contestó.", "El faro"), ("acta_2026-12-22.txt", "x", "acta_2026-12-22"),
                              ("La sal.md", "#etiqueta\n", "La sal")):
        (tmp_path / name).write_text(text, encoding="utf-8")
        assert titled(str(tmp_path / name), fm.type_of_file(name)) == title


def test_what_is_asked_for_is_not_what_is_already_called_that(house):
    house["forge"].put("model", "77", "Gancho para la puerta", "")
    house["studio"].put("picture", "78", "Un faro de noche", "")
    hub = house["hub"]
    hub.facet("materials").refresh_all()
    plan = lambda words: tools.call(hub, "hub_order_plan", {"words": words})  # noqa: E731
    assert not [t for t in plan("un gancho para la puerta para imprimir")["things"] if t.get("named")]
    assert not [t for t in plan("un faro de noche")["things"] if t.get("named")]
    assert [t["title"] for t in plan("un render de Gancho para la puerta")["things"]] == ["Gancho para la puerta"]
    assert [t["title"] for t in plan("dibuja a Odila Brenn, un retrato")["things"]] == ["Odila Brenn"]
    assert not [t for t in plan("un cartel que diga «Gancho para la puerta»")["things"] if t.get("named")]


def test_the_original_goes_before_its_copies_and_what_is_named_can_be_taken_away(house):
    hub = house["hub"]
    facet, words = hub.facet("orders"), "haz el retrato de Odila Brenn"
    first = facet.plan({"words": words})
    assert [t["uri"] for t in first["things"]] == ["hoard://novel/character/1"] and first["things"][0]["named"] is True
    done = _until(hub, facet.begin({"words": words})["order"]["id"], "deciding", "stopped")
    assert done["state"] == "deciding" and ("actor", "1") in house["studio"].things          # the studio has its own copy of her now
    hub.facet("materials").refresh_all()
    assert [t["uri"] for t in facet.plan({"words": words})["things"]] == ["hoard://novel/character/1"]
    assert next(k for k in facet.kinds()["kinds"] if k["id"] == "figure")["things"] == ["hoard://novel/character/1"]
    left = facet.plan({"words": words, "without": ["hoard://novel/character/1"]})
    assert "hoard://novel/character/1" not in [t["uri"] for t in left["things"]]
