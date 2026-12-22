"""The materials facet: the list of things, the routes worked out from the manifests, the conversions and their lineage."""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import pytest

from hoard_link import fam_materials as fm
from hoard_link.hub import tools
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub
from hoard_link.hub.materials_graph import Registry

from ._hub_fakes import _QuietServer, http, serve, ui_headers, wait_for
from .conftest import free_port, write_manifest

DOES = {"es": "Lo hace", "en": "Does it"}


def _label(text):
    return {"es": text, "en": text}


READER = {"things": [{"kind": "article", "type": "page", "label": _label("Artículo"), "formats": ["text/markdown", "link/url"]}],
          "accepts": [{"type": "link", "tool": "save_link", "args": {"url": "$url"}, "gives": {"kind": "article", "id": "id"}, "does": DOES}]}
SLIDES = {"things": [{"kind": "deck", "type": "deck", "label": _label("Presentación"), "formats": ["deck/pptx", "document/pdf", "text/markdown"]}],
          "accepts": [{"type": ["text/markdown", "text/plain"], "tool": "deck_from_markdown", "args": {"markdown": "$text", "title": "$title?"},
                       "gives": {"kind": "deck", "id": "deck.id"}, "does": DOES},
                      {"type": "image", "into": "deck", "tool": "asset_import", "args": {"deck_id": "$into", "path": "$path"}, "does": DOES}]}
VOICE = {"accepts": [{"type": "text", "tool": "speak", "args": {"text": "$text"}, "gives": {"type": "audio/wav", "path": "file"}, "does": DOES, "time": "minutes",
                      "asks": [{"arg": "voice", "label": _label("Voz"), "required": False}],
                      "wait": {"job": "job", "tool": "job_get", "args": {"id": "$job"}, "state": "state", "done": "done", "every_s": 1}}]}
VIDEO = {"things": [{"kind": "clip", "type": "video", "label": _label("Clip"), "formats": ["video/mp4"]}],
         "accepts": [{"type": "audio", "tool": "clip_from_audio", "args": {"path": "$path"}, "gives": {"kind": "clip", "id": "id"}, "does": DOES},
                     {"type": "video", "tool": "publish", "args": {"path": "$path"}, "gives": {"type": "link/url", "url": "url"}, "does": DOES, "outside": True}]}


def _registry(**apps):
    return Registry([{"id": a, "name": a.title(), "family": f if "handoffs" in f else {"materials": f}} for a, f in apps.items()])


# ---- the graph -----------------------------------------------------------------------------------------------------------

def test_a_route_between_apps_that_do_not_know_each_other():
    reg = _registry(reader=READER, slides=SLIDES, voice=VOICE, video=VIDEO)
    start = reg.holder("reader", "article")
    best = reg.routes(start, "deck")
    assert [r.id for r in best] == ["reader/article>text/markdown>slides:deck_from_markdown"]
    shown = reg.describe(best[0])
    assert shown["to"] == "deck" and shown["app"] == "slides" and shown["steps"][0]["takes"] == "text/markdown"
    far = reg.routes(start, "video")
    assert [[s.id for s in r.steps] for r in far] == [["voice:speak", "video:clip_from_audio"]]
    assert reg.build(far[0].id).id == far[0].id


def test_a_thing_is_saved_as_a_format_and_a_result_too():
    reg = _registry(reader=READER, slides=SLIDES)
    assert [r.id for r in reg.routes(reg.holder("slides", "deck"), "document/pdf")] == ["slides/deck>document/pdf"]
    best = reg.routes(reg.holder("reader", "article"), "document/pdf")[0]
    assert best.id == "reader/article>text/markdown>slides:deck_from_markdown>document/pdf"
    assert [s["tool"] for s in reg.describe(best)["steps"]] == ["deck_from_markdown", "family_material"]
    assert reg.build(best.id).export == "document/pdf"


def test_without_a_target_everything_nearest_first_and_nothing_published():
    reg = _registry(reader=READER, slides=SLIDES, voice=VOICE, video=VIDEO)
    ids = [[s.id for s in r.steps] for r in reg.routes(reg.holder("reader", "article"), limit=60)]
    assert ids == [["slides:deck_from_markdown"], ["voice:speak"], ["voice:speak", "video:clip_from_audio"]]
    assert reg.routes(reg.holder("video", "clip"), limit=60, outside=True) == []      # an app does not hand to itself
    loose = reg.loose("video/mp4")
    assert reg.routes(loose, "link") == [] and len(reg.routes(loose, "link", outside=True)) == 1
    assert reg.routes(reg.loose("image/png"), "deck") == []                           # adding to a thing needs the thing
    assert len(reg.routes(reg.loose("image/png"), into=("slides", "deck"))) == 1


def test_data_goes_as_text_only_to_a_tool_that_names_it():
    made = lambda kind, type_: {"kind": kind, "type": type_, "label": _label(kind), "formats": [f"{type_}/json" if type_ != "text" else "text/plain"]}
    cook = {"things": [made("recipe", "recipe"), made("draft", "text")],
            "accepts": [{"type": "recipe/json", "tool": "import_jsonld", "args": {"json_ld": "$text"}, "gives": {"kind": "recipe", "id": "id"}, "does": DOES},
                        {"type": "text", "tool": "read", "args": {"text": "$text"}, "gives": {"kind": "draft", "id": "id"}, "does": DOES}]}
    shelf = {"things": [made("item", "item")],
             "accepts": [{"type": "product", "tool": "add", "args": {"name": "$title", "source_ref": "$uri?"}, "gives": {"kind": "item", "id": "id"}, "does": DOES}]}
    reg = _registry(cook=cook, shelf=shelf)
    takes = lambda type_: {r.steps[0].tool for r in reg.routes(reg.loose(type_))}
    assert takes("recipe/json") == {"import_jsonld"} and takes("data/json") == set()
    assert takes("product/json") == {"add"} and takes("image/png") == set()                          # its name is all it needs


def test_no_silly_routes():
    describe = {"accepts": [{"type": "image", "tool": "caption", "args": {"path": "$path"}, "gives": {"type": "text/plain", "text": "text"}, "does": DOES, "quality": "guess"}]}
    sculpt = {"accepts": [{"type": "text", "tool": "sculpt", "args": {"prompt": "$text"}, "gives": {"type": "mesh/stl", "path": "p"}, "does": DOES, "quality": "guess"}]}
    agenda = {"accepts": [{"type": "text", "tool": "task_add", "args": {"text": "$text"}, "gives": {"type": "task/json", "json": "task"}, "does": DOES}]}
    typist = {"accepts": [{"type": "task", "tool": "task_print", "args": {"task": "$json"}, "gives": {"type": "document/pdf", "path": "p"}, "does": DOES}]}
    reg = _registry(describe=describe, sculpt=sculpt, agenda=agenda, typist=typist)
    assert reg.routes(reg.loose("image/png"), "mesh") == []                       # two guesses in a row
    assert len(reg.routes(reg.loose("image/png"), "text")) == 1
    assert reg.routes(reg.loose("text/plain"), "document") == []                  # a task is an end, not a way


def test_a_picture_of_a_thing_is_not_the_thing():
    deck = {"things": [{"kind": "deck", "type": "deck", "label": _label("P"), "formats": ["deck/pptx", "text/markdown", "image/png"]}], "accepts": SLIDES["accepts"]}
    film = {"things": [{"kind": "film", "type": "video", "label": _label("F"), "formats": ["video/mp4", "text/markdown", "image/jpeg"]}],
            "accepts": [{"type": ["image", "audio"], "tool": "film_from", "args": {"path": "$path"}, "gives": {"kind": "film", "id": "id"}, "does": DOES}]}
    store = {"things": [{"kind": "doc", "type": "document", "label": _label("D"), "formats": ["document/pdf", "text/markdown", "deck/pptx"]}],
             "accepts": [{"type": "text", "tool": "keep", "args": {"text": "$text"}, "gives": {"kind": "doc", "id": "id"}, "does": DOES}]}
    face = {"accepts": [{"type": "image", "tool": "face_set", "args": {"path": "$path"}, "gives": {"type": "game/json", "json": "g"}, "does": DOES}]}
    kitchen = {"things": [{"kind": "recipe", "type": "recipe", "label": _label("R"), "formats": ["recipe/json"]}],
               "accepts": [{"type": "text", "tool": "recipe_read", "args": {"text": "$text"}, "gives": {"kind": "recipe", "id": "id"}, "does": DOES}]}
    reg = _registry(slides=deck, film=film, store=store, face=face, kitchen=kitchen)
    ids = [[s.id for s in r.steps] for r in reg.routes(reg.holder("slides", "deck"), limit=60)]
    assert ["face:face_set"] not in ids and ids[0] == ["store:keep"] and ["kitchen:recipe_read"] in ids[1:]
    assert [s.id for s in reg.routes(reg.holder("slides", "deck"), "video")[0].steps] == ["film:film_from"]       # asked for, the cover will do
    listen = {"accepts": [{"type": "audio", "tool": "transcribe", "args": {"path": "$path"}, "gives": {"type": "text/plain", "text": "t"}, "does": DOES, "time": "minutes",
                           "needs": ["gpu"], "quality": "good"}]}
    heard = _registry(film=film, store=store, listen=listen).routes(reg.loose("audio/wav"), "document")
    assert heard[0].steps[0].app == "listen"                 # the notes of a film are not what was said
    found = reg.routes(reg.loose("text/plain"), "deck")
    assert [r.id for r in found] == ["text/plain>text/plain>slides:deck_from_markdown"]                          # storing it does not make it one


def test_words_about_a_thing_are_an_end_and_not_a_stop():
    everything = ["text", "quote", "document", "deck", "table", "image", "audio", "video", "mesh", "page", "link"]
    memory = {"accepts": [{"type": everything, "tool": "known", "args": {"uri": "$uri", "title": "$title?"},
                           "gives": {"type": "text/markdown", "text": "markdown"}, "does": DOES}]}
    pictures = {"things": [{"kind": "photo", "type": "image", "label": _label("Foto"), "formats": ["image/png"]}], "accepts": []}
    reg = _registry(pictures=pictures, memory=memory, slides=SLIDES, voice=VOICE)
    start = reg.holder("pictures", "photo")
    assert [r.steps[-1].tool for r in reg.routes(start, limit=20)] == ["known"]
    assert reg.routes(start, "deck") == [] and reg.routes(start, "audio") == []


def test_order_by_time_trust_and_what_is_running():
    def printer(time_="seconds"):
        return {"accepts": [{"type": "text", "tool": "pdf", "args": {"text": "$text"}, "gives": {"type": "document/pdf", "path": "p"}, "does": DOES, "time": time_}]}
    reg = _registry(slow=printer("minutes"), broken=printer(), fine=printer(), gone=printer())
    states = {"gone": {"running": False, "can_start": False, "reason": "no_launch"}}
    found = reg.routes(reg.loose("text/plain"), "document", status=lambda a: states.get(a, {"running": True, "can_start": True}),
                       trust=lambda step: 0.2 if step.startswith("broken") else 0.9)
    assert [r.steps[0].app for r in found] == ["fine", "slow", "broken", "gone"]
    assert found[-1].blocked == [{"app": "gone", "reason": "no_launch"}] and found[0].score > found[1].score


def test_a_tool_that_leans_on_another_app_needs_it_installed():
    reader = {**READER, "delivers": [{"kind": "article", "tool": "read_aloud", "args": {"id": "$id"}, "gives": {"type": "audio/mp3", "path": "file"}, "does": DOES,
                                      "uses": ["studio"]}]}
    reg = _registry(reader=reader)
    states = {"studio": {"running": False, "can_start": False, "reason": "not_installed"}}
    found = reg.routes(reg.holder("reader", "article"), "audio", status=lambda a: states.get(a, {"running": True, "can_start": True}))
    assert found[0].blocked == [{"app": "studio", "reason": "not_installed"}]
    states["studio"] = {"running": False, "can_start": True}
    found = reg.routes(reg.holder("reader", "article"), "audio", status=lambda a: states.get(a, {"running": True, "can_start": True}))
    assert found[0].blocked == [] and reg.describe(found[0], lambda a: states.get(a, {"running": True}))["starts"] == ["studio"]


def test_the_handoffs_already_declared_are_read():
    old = {"handoffs": [{"v": 1, "tool": "board_from_deck", "accepts": ["slides/deck", "image/png"], "result_kind": "board"}]}
    reg = _registry(slides=SLIDES, reader=READER, wall=old)
    best = reg.routes(reg.holder("slides", "deck"), "wall")
    assert [s.id for s in best[0].steps] == ["wall:board_from_deck"] and best[0].end.type == "image" and reg.describe(best[0])["handoff"] is True
    assert [[s.id for s in r.steps] for r in reg.routes(reg.holder("reader", "article"), "wall")] == [["slides:deck_from_markdown", "wall:board_from_deck"]]


def test_a_receiver_that_needs_what_the_thing_does_not_say():
    wall = {"handoffs": [{"v": 1, "tool": "keep_page", "accepts": ["article", "deck"], "result_kind": "document"}]}
    reg = _registry(slides=SLIDES, reader=READER, wall=wall)
    ends = lambda uri: [s.id for r in reg.routes(reg.holder(*uri), limit=60) for s in r.steps]
    assert "wall:keep_page" in ends(("slides", "deck"))                 # nobody has read what it asks for yet
    reg.fields[("wall", "keep_page")] = [{"name": "url", "required": True, "type": "string", "default": "$url"}, {"name": "source", "required": True, "type": "ref"}]
    assert "wall:keep_page" not in ends(("slides", "deck")) and "wall:keep_page" in ends(("reader", "article"))   # an article has its address
    assert reg.routes(reg.holder("slides", "deck"), "wall") == []       # nor when it is asked for: nobody can invent it
    reg.fields[("wall", "keep_page")] = [{"name": "shelf", "title": "Shelf", "required": True, "type": "string"}]
    shown = reg.describe(reg.routes(reg.holder("slides", "deck"), "wall")[0])
    assert [a["arg"] for a in shown["asks"]] == ["shelf"] and shown["asks"][0]["app"] == "wall"


def test_a_record_goes_to_the_app_that_keeps_it():
    papers = {"things": [{"kind": "paper", "type": "document", "label": _label("Papel"), "formats": ["document/pdf", "text/markdown", "expense/json"]}],
              "accepts": [{"type": "text", "tool": "file_text", "args": {"text": "$text"}, "gives": {"kind": "paper", "id": "id"}, "does": DOES}]}
    money = {"things": [{"kind": "tx", "type": "expense", "label": _label("Gasto"), "formats": ["expense/json"]}],
             "accepts": [{"type": "expense/json", "tool": "expense_record", "args": {"expense": "$json"}, "gives": {"kind": "tx", "id": "id"}, "does": DOES}]}
    reg = _registry(papers=papers, money=money, reader=READER)
    paper = reg.holder("papers", "paper")
    found = reg.routes(paper, "expense")
    assert [r.id for r in found] == ["papers/paper>expense/json>money:expense_record", "papers/paper>expense/json"]
    assert reg.routes(paper, "expense/json")[0].steps == []              # that very format: saved as it
    assert "money:expense_record" in [s.id for r in reg.routes(paper, limit=60) for s in r.steps]
    assert reg.routes(reg.holder("reader", "article"), "expense") == []  # filing a page does not make an expense of it
    gone = lambda app: {"running": app != "money", "can_start": app != "money"}
    assert [r.id for r in reg.routes(paper, "expense", status=gone) if not r.blocked] == ["papers/paper>expense/json"]


def test_the_general_list_does_not_go_round_in_circles():
    desk = {"things": [{"kind": "note", "type": "text", "label": _label("Nota"), "formats": ["text/markdown"]},
                       {"kind": "sheet", "type": "table", "label": _label("Tabla"), "formats": ["table/csv", "text/markdown"]}],
            "accepts": [{"type": "text", "tool": "sheet_from_text", "args": {"text": "$text"}, "gives": {"kind": "sheet", "id": "id"}, "does": DOES}],
            "handoffs": [{"v": 1, "tool": "deck_note", "accepts": ["deck"], "result_kind": "sheet"}]}
    reg = Registry([{"id": "desk", "name": "Desk", "family": {"materials": desk, "handoffs": desk["handoffs"]}},
                    {"id": "slides", "name": "Slides", "family": {"materials": SLIDES}}])
    everything = reg.routes(reg.holder("desk", "note"), limit=60)
    assert [r.end.key for r in everything] == ["slides/deck"]           # through the slides and back to the desk is not offered
    assert [s.app for s in reg.routes(reg.holder("desk", "note"), "desk/sheet")[0].steps] == ["slides", "desk"]   # asked for, it is
    ways = [r.steps[0].tool for r in reg.routes(reg.holder("slides", "deck"), limit=60)]
    assert ways == ["sheet_from_text"]                                  # the same sheet by its address only shows among the ways to it
    assert {r.steps[0].tool for r in reg.routes(reg.holder("slides", "deck"), "desk/sheet")} == {"sheet_from_text", "deck_note"}


def test_the_general_list_has_no_way_through_a_box():
    keep = {"things": [{"kind": "case", "type": "document", "label": _label("Caso"), "formats": ["text/markdown"]},
                       {"kind": "cut", "type": "video", "label": _label("Montaje"), "formats": ["video/mp4"]}],
            "accepts": [{"type": "expense", "tool": "case_from", "args": {"record": "$json"}, "gives": {"kind": "case", "id": "id"}, "does": DOES},
                        {"type": "audio", "tool": "cut_from", "args": {"path": "$path"}, "gives": {"kind": "cut", "id": "id"}, "does": DOES}]}
    stills = {"accepts": [{"type": "video", "tool": "stills", "args": {"path": "$path"}, "gives": {"type": "image/png", "path": "p"}, "does": DOES}]}
    cook = {"accepts": [{"type": "recipe/json", "tool": "recipe_in", "args": {"json_ld": "$text"}, "gives": {"type": "text/plain", "text": "t"}, "does": DOES}]}
    reg = _registry(keep=keep, slides=SLIDES, stills=stills, cook=cook)
    tools_of = lambda type_, to="": [[s.tool for s in r.steps] for r in reg.routes(reg.loose(type_), to, limit=60)]
    assert tools_of("expense/json") == [["case_from"]] and tools_of("audio/mp3") == [["cut_from"]]
    assert tools_of("expense/json", "deck") == [["case_from", "deck_from_markdown"]]         # asked for, it is
    assert tools_of("recipe/json") == [["recipe_in"]]                                        # JSON is text for who asks for text
    assert reg.holder("slides", "deck", formats=[]).formats == () and reg.routes(reg.holder("slides", "deck", formats=[]), "document/pdf") == []


def test_what_a_tool_makes_may_come_in_fewer_formats_than_its_kind():
    shelf = {"things": [{"kind": "paper", "type": "document", "label": _label("Papel"), "formats": ["document/pdf", "text/markdown"]}],
             "accepts": [{"type": "text", "tool": "file_text", "args": {"text": "$text"}, "gives": {"kind": "paper", "id": "id"}, "does": DOES}]}
    reg = _registry(slides=SLIDES, shelf=shelf, reader=READER)
    pdf = lambda **more: [[s.app for s in r.steps] for r in reg.routes(reg.holder("reader", "article"), "document/pdf", **more)]
    assert pdf()[0] == ["shelf"]
    assert pdf(trust=lambda key: 0.82 if key == "shelf:file_text>document/pdf" else 0.9)[0] == ["slides"]      # it did not come out in it
    shelf["accepts"][0]["gives"]["formats"] = ["text/markdown"]
    reg = _registry(slides=SLIDES, shelf=shelf, reader=READER)
    assert pdf() == [["slides"]]


def test_what_can_be_added_to_things_of_other_apps():
    face = {"things": [{"kind": "person", "type": "contact", "label": _label("Persona"), "formats": ["contact/json"]}],
            "accepts": [{"type": "document", "into": "person", "tool": "attach", "args": {"id": "$into", "uri": "$uri"}, "does": DOES}]}
    reg = _registry(slides=SLIDES, face=face)
    found = reg.receivers(reg.holder("slides", "deck"))
    assert [(r["app"], r["kind"], r["tool"], r["label"]["es"]) for r in found] == [("face", "person", "attach", "Persona")]
    assert reg.receivers(reg.holder("face", "person")) == [] and reg.receivers(reg.holder("slides", "deck"), "slides") == []


# ---- the facet, with apps that answer ------------------------------------------------------------------------------------------

class App:
    """A running app on the contract: things in a dict, the common helper's own Provider answering the routes."""

    def __init__(self, app_id, folder: Path, materials, handlers=None):
        self.id, self.port, self.token, self.calls, self.things = app_id, free_port(), f"token-{app_id}", [], {}
        self.folder, self.handlers = folder, handlers or {}
        opened = [{"uri": f"hoard://{app_id}/{t['kind']}/{{id}}", "path": f"/#/{t['kind']}/{{id}}"} for t in materials.get("things", [])]
        write_manifest(folder, app_id, self.port, service=f"{app_id}-hoard", extra={"x-family": {"materials": materials, "open": opened}})
        (folder / "data").mkdir(exist_ok=True)
        (folder / "data" / "mcp-token").write_text(self.token, encoding="utf-8")
        self.provider = fm.Provider(app_id, self._things, self._preview, self._material, str(folder / "faustus-plugin.json"))
        self.server = None
        self.up()

    def put(self, kind, id_, title, body, updated="2026-12-21T10:00:00Z", **more):
        self.things[(kind, id_)] = {"title": title, "body": body, "updated": updated, "revision": hashlib.sha1(body.encode()).hexdigest()[:10], **more}

    def _things(self, q):
        return [fm.thing(k, i, t["title"], updated=t["updated"], revision=t["revision"], uri=t.get("uri"), **{f: t[f] for f in ("created", "project", "summary", "touched") if f in t}) for (k, i), t in self.things.items()
                if q.wants(k) and q.id in (None, i)]

    def _preview(self, ref):
        t = self.things.get((ref.kind, ref.id))
        return t and [fm.image(str(self.picture), "p"), fm.text(t["body"])]

    @property
    def picture(self):
        path = self.folder / "p.png"
        if not path.exists():
            from PIL import Image
            Image.new("RGB", (80, 40), "red").save(path)
        return path

    def _material(self, ref, type_):
        t = self.things.get((ref.kind, ref.id))
        if not t or (t.get("only") and type_ not in t["only"]):
            return None
        return fm.url("https://example.test/a") if type_ == "link/url" else fm.content(t["body"], type_)

    def up(self):
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, body, status=200, kind="application/json"):
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                u = urlsplit(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                if u.path == "/api/agent/tools":
                    return self.reply({"tools": [{"name": n, "inputSchema": {"type": "object"}} for n in outer.handlers]})
                if u.path == fm.THINGS_PATH:
                    status, body = asyncio.run(outer.provider.things(q))
                elif u.path == fm.PREVIEW_PATH:
                    status, body = asyncio.run(outer.provider.preview(q.get("uri", ""), q.get("revision", ""), q.get("at", ""), q.get("full") == "1"))
                elif u.path == fm.MATERIAL_PATH:
                    status, body = asyncio.run(outer.provider.material(q.get("uri", ""), q.get("type", "")))
                elif u.path == fm.ASSET_PATH:
                    status, body = asyncio.run(outer.provider.asset(q.get("uri", ""), q.get("n", "0")))
                    if "file" in body:
                        return self.reply(Path(body["file"]).read_bytes(), kind="image/png")
                else:
                    status, body = 200, {"ok": True, "service": f"{outer.id}-hoard"}
                return self.reply(body, status)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.headers.get("Authorization") != "Bearer " + outer.token:
                    return self.reply({"error": "token"}, 401)
                outer.calls.append((body["name"], body["arguments"]))
                if body["name"] not in outer.handlers:
                    return self.reply({"error": f"unknown tool: {body['name']}"}, 404)
                try:
                    return self.reply(outer.handlers[body["name"]](body["arguments"]))
                except RuntimeError as exc:
                    return self.reply({"error": str(exc)}, 500)
        self.server = _QuietServer(("127.0.0.1", self.port), H)
        self.server.daemon_threads = True
        threading.Thread(target=lambda s=self.server: s.serve_forever(poll_interval=0.02), daemon=True).start()

    def down(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


@pytest.fixture
def family(tmp_path):
    apps, hubs, root = [], [], tmp_path / "apps"

    def add(app_id, materials, handlers=None):
        apps.append(App(app_id, root / app_id, materials, handlers))
        return apps[-1]

    def hub():
        hubs.append(Hub(HubConfig(port=free_port(), data_dir=str(tmp_path / "hubdata"), roots=[str(root)], icon_dirs=[],
                                  faustus_urls=["http://127.0.0.1:1"], jobs_enabled=False)))
        return hubs[-1]
    yield add, hub
    for h in hubs:
        h.close()
    for a in apps:
        a.down()


def _slides(add):
    app = add("slides", SLIDES)

    def make(args):
        n = str(len(app.things) + 1)
        app.put("deck", n, args.get("title") or "Sin título", args["markdown"])
        return {"deck": {"id": n}}
    app.handlers = {"deck_from_markdown": make}
    return app


def test_a_table_or_a_page_whose_view_is_empty_says_so(family):
    add, new_hub = family
    reader = add("reader", READER)
    reader.provider = fm.Provider("reader", reader._things, lambda ref: [fm.text(reader.things[(ref.kind, ref.id)]["body"])], reader._material, str(reader.folder / "faustus-plugin.json"))
    for key, text in (("1", " "), ("2", "Una tarde larga y sin viento, de esas que no se acaban nunca del todo.")):
        reader.put("article", key, f"Ficha {key}", text)
    hub = new_hub()
    facet = hub.facet("materials")
    facet.refresh_all()
    told = lambda: {t["title"]: t.get("bare", False) for t in facet.things()["things"]}  # noqa: E731
    assert told() == {"Ficha 1": False, "Ficha 2": False}                           # nobody has looked yet
    for key in "12":
        assert facet.preview(f"hoard://reader/article/{key}")["ok"]
    assert told() == {"Ficha 1": True, "Ficha 2": False}


def test_things_previews_and_a_stopped_app(family):
    add, new_hub = family
    reader = add("reader", READER)
    reader.put("article", "1", "Sobre el café", "# Café")
    reader.put("article", "2", "Otro", "x", updated="2026-12-20T10:00:00Z")
    reader.put("article", "a/b", "Con barra", "y", updated="2026-12-19T10:00:00Z", uri="hoard://reader/article/a/b")
    hub = new_hub()
    facet, heard = hub.facet("materials"), []
    facet.on_change(heard.extend)
    assert facet.refresh_all()["ok"] is True
    assert {r["title"] for r in facet.all_rows()} == {"Con barra", "Otro", "Sobre el café"} and all(r["gone"] is False for r in heard)
    got = tools.call(hub, "hub_things", {"q": "cafe", "full": True})
    assert [t["title"] for t in got["things"]] == ["Sobre el café"] and got["things"][0]["type_label"]["es"] == "Artículo"
    server = serve(hub)
    try:
        headers, base = ui_headers(hub), hub.config.url
        first = quote("hoard://reader/article/1", safe="")

        def raw(path, **more):
            with urllib.request.urlopen(urllib.request.Request(base + path, headers={**headers, **more})) as r:
                return r.status, r.headers, r.read()
        status, listed = http(base + "/api/things?limit=5000", headers=headers)
        assert status == 200 and listed["total"] == 3 and listed["apps"][0]["running"] is True and listed["things"][0]["aspect"] is None
        status, view = http(base + f"/api/things/preview?uri={first}", headers=headers)
        assert status == 200 and view["saved"] is False and view["blocks"][0]["src"].startswith("/api/things/asset?app=reader&src=")
        _, kind, body = raw(view["blocks"][0]["src"])
        assert kind["Content-Type"] == "image/png" and body == reader.picture.read_bytes() == raw(f"/api/things/thumb?uri={first}")[2]
        assert kind.get_all("Cache-Control") == ["private, no-cache"]
        with pytest.raises(urllib.error.HTTPError) as again:                              # a picture that is the same does not travel twice
            raw(view["blocks"][0]["src"], **{"If-None-Match": kind["ETag"]})
        assert again.value.code == 304
        for uri in ("hoard://reader/article/a/b", "hoard://reader/article/a%2Fb"):      # an address with bars, written either way
            assert http(base + "/api/things/one?uri=" + quote(uri, safe=""), headers=headers)[1]["thing"]["uri"] == "hoard://reader/article/a/b"

        reader.down()
        facet.read_ports()
        status, listed = http(base + "/api/things", headers=headers)
        assert listed["total"] == 3 and listed["things"][0]["running"] is False and listed["things"][0]["aspect"] == 2.0 and listed["took_ms"] < 300
        with pytest.raises(urllib.error.HTTPError) as same:
            raw("/api/things", **{"If-None-Match": f'"{listed["version"]}"'})
        assert same.value.code == 304
        view = http(base + f"/api/things/preview?uri={first}", headers=headers)[1]
        assert view["saved"] is True and view["blocks"][1]["text"] == "# Café" and raw(view["blocks"][0]["src"])[2] == body
        assert http(base + "/api/things")[0] == 401
    finally:
        server.shutdown()
    reader.up()
    facet.read_ports()
    del reader.things[("article", "2")]
    heard.clear()
    facet.refresh("reader", full=True)
    assert [(r["title"], r["gone"]) for r in heard] == [("Otro", True)] and tools.call(hub, "hub_things", {})["total"] == 2


def test_an_app_that_does_not_answer_is_not_waited_for_twice(family, monkeypatch):
    add, new_hub = family
    reader = add("reader", READER)
    for n in "12":
        reader.put("article", n, "Artículo " + n, "x")
    facet = new_hub().facet("materials")
    facet.refresh_all()
    one, two = "hoard://reader/article/1", "hoard://reader/article/2"
    assert facet.preview(one)["saved"] is False
    calls = []
    monkeypatch.setattr(facet, "ask", lambda app, path, timeout=8.0: calls.append(path) or (None, "timed out"))
    assert facet.preview(one)["saved"] is True and facet.preview(two)["reason"] and len(calls) == 1      # the second does not wait
    facet.preview(two, full=True)
    assert len(calls) == 2                                                                               # opened by the person: asked again
    facet._mute.clear()
    facet.preview(two)
    assert len(calls) == 3


def test_convert_lineage_stale_and_redo(family):
    add, new_hub = family
    reader, slides = add("reader", READER), _slides(add)
    reader.put("article", "1", "Café", "# Café\n\nTexto")
    hub = new_hub()
    facet = hub.facet("materials")
    facet.refresh_all()
    routes = tools.call(hub, "hub_routes", {"uri": "hoard://reader/article/1", "full": True})
    assert [r["to"] for r in routes["routes"]] == ["deck"] and routes["routes"][0]["ready"] is True
    done = tools.call(hub, "hub_convert", {"uri": "hoard://reader/article/1", "to": "deck"})
    assert done["state"] == "done", done
    assert slides.calls == [("deck_from_markdown", {"markdown": "# Café\n\nTexto", "title": "Café"})]
    assert done["result"]["uri"] == "hoard://slides/deck/1" and done["result"]["open"].endswith("/#/deck/1")
    assert any(e["rel"] == "made_into" for e in hub.facet("refs").around("hoard://slides/deck/1")["edges"])
    one = facet.one("hoard://slides/deck/1")["thing"]
    assert one["made_from"] == {"uri": "hoard://reader/article/1", "path": None, "title": "Café", "outdated": False}
    assert tools.call(hub, "hub_stale", {})["total"] == 0

    reader.put("article", "1", "Café", "# Café\n\nOtro texto", updated="2026-12-21T11:00:00Z")
    facet.refresh("reader")
    stale = tools.call(hub, "hub_stale", {})
    assert stale["total"] == 1 and stale["items"][0]["can_redo"] is True and stale["items"][0]["edited"] is False
    assert [e["data"]["results"] for e in hub.events.query(type="materials.stale")] == [["hoard://slides/deck/1"]]
    assert facet.one("hoard://reader/article/1")["thing"]["stale"] == 1
    again = tools.call(hub, "hub_redo", {"uri": "hoard://slides/deck/1"})
    assert again["state"] == "done" and again["result"]["uri"] == "hoard://slides/deck/2" and slides.things[("deck", "2")]["body"].endswith("Otro texto")
    assert tools.call(hub, "hub_stale", {})["total"] == 0 and ("deck", "1") in slides.things
    # the new one stands beside the old one until somebody says which one stays
    tree = tools.call(hub, "hub_lineage", {"uri": "hoard://reader/article/1", "full": True})
    assert [(m["result"]["uri"], m.get("offer", False)) for m in tree["made"]] == [("hoard://slides/deck/2", True), ("hoard://slides/deck/1", False)]
    waiting = tools.call(hub, "hub_redo", {"uri": "hoard://slides/deck/1"})
    assert waiting["state"] == "waiting_decision" and ("deck", "3") not in slides.things
    assert [r["kind"] for r in tools.call(hub, "hub_waiting", {})["waiting"]] == ["offer"]
    assert tools.call(hub, "hub_world_decide", {"id": waiting["offer"], "keep": True})["kept"] is True
    tree = tools.call(hub, "hub_lineage", {"uri": "hoard://reader/article/1", "full": True})
    assert [m["result"]["uri"] for m in tree["made"]] == ["hoard://slides/deck/2"]

    saved = tools.call(hub, "hub_convert", {"uri": "hoard://reader/article/1", "to": "document/pdf", "title": "Mi café", "full": True})
    assert saved["state"] == "done" and saved["result"]["name"] == "Mi café.pdf" and Path(saved["result"]["path"]).read_text(encoding="utf-8").endswith("Otro texto")
    assert [s["tool"] for s in saved["steps"]] == ["deck_from_markdown", "family_material"]
    assert [m["result"]["type"] for m in facet.lineage("hoard://slides/deck/3")["made"]] == ["document/pdf"]


def test_a_job_and_a_loose_text(family, tmp_path):
    add, new_hub = family
    polls = []

    def job_get(args):
        polls.append(args["id"])
        return {"state": "done" if len(polls) > 1 else "working", "file": str(tmp_path / "out.wav")}
    voice = add("voice", VOICE, {"speak": lambda a: {"job": "j1"}, "job_get": job_get})
    printer = add("printer", {"accepts": [{"type": "text", "tool": "sheet", "args": {"text": "$text", "out_dir": "$folder"},
                                           "gives": {"type": "document/pdf", "path": "path"}, "does": DOES}]},
                  {"sheet": lambda a: {"path": str(Path(a["out_dir"], "sheet.pdf").write_bytes(b"%PDF") and Path(a["out_dir"], "sheet.pdf"))}})
    (tmp_path / "out.wav").write_bytes(b"RIFF")
    hub = new_hub()
    done = tools.call(hub, "hub_convert", {"text": "Hola\nque tal", "to": "audio", "args": {"voice": "Ana"}, "full": True})
    assert done["state"] == "done", done
    assert voice.calls[0] == ("speak", {"text": "Hola\nque tal", "voice": "Ana"}) and polls == ["j1", "j1"]
    assert done["result"]["type"] == "audio/wav" and done["result"]["path"] == str(tmp_path / "out.wav") and done["title"].startswith("Hola → ")
    voice.handlers["job_get"] = lambda a: {"state": "failed", "error": {"code": "no_voice", "message": "No voices here.", "message_es": "No hay voces."}}
    assert tools.call(hub, "hub_convert", {"text": "Otra cosa", "to": "audio", "args": {"voice": "Ana"}, "full": True})["error"] == "No hay voces. / No voices here."
    assert tools.call(hub, "hub_convert", {"text": "Hola", "to": "mesh"})["reason"] == "no_route"
    made = tools.call(hub, "hub_convert", {"text": "Hola", "to": "document/pdf"})
    assert sum(ch.isdigit() for ch in made["id"]) == 8                       # no run of digits an app could take for a card and hide
    assert made["state"] == "done" and Path(printer.calls[0][1]["out_dir"]).is_dir() and made["id"] in made["result"]["path"]   # a folder of its own
    assert tools.call(hub, "hub_convert", {"text": "Hola", "to": "cosa"})["reason"] == "bad_type"


def test_a_thing_named_before_its_job_ends_is_the_result(family):
    add, new_hub = family
    says = {"things": [{"kind": "film", "type": "video", "label": _label("Película"), "formats": ["video/mp4"]}],
            "accepts": [{"type": "text", "tool": "film_new", "args": {"text": "$text"}, "gives": {"kind": "film", "id": "film.id"}, "does": DOES,
                         "wait": {"job": "job", "tool": "job_get", "args": {"id": "$job"}, "state": "state", "done": "done", "every_s": 1}}]}
    studio = add("studio", says)
    studio.handlers = {"film_new": lambda a: (studio.put("film", "f7", "Olas", ""), {"film": {"id": "f7"}, "job": "j1"})[1], "job_get": lambda a: {"state": "done", "id": "j1"}}
    done = tools.call(new_hub(), "hub_convert", {"text": "Olas", "to": "studio/film"})
    assert done["state"] == "done" and done["result"]["uri"] == "hoard://studio/film/f7", done
    maps = add("maps", {"things": [{"kind": "land", "type": "mesh", "label": _label("Maqueta"), "formats": ["mesh/stl"]}],
                        "accepts": [{**says["accepts"][0], "tool": "land_new", "gives": {"kind": "land", "id": "id"}}]})
    maps.handlers = {"land_new": lambda a: (maps.put("land", "l3", "Isla", ""), {"id": "l3", "job": "j5"})[1], "job_get": lambda a: {"state": "done", "id": "j5"}}
    done = tools.call(new_hub(), "hub_convert", {"text": "Isla", "to": "maps/land"})
    assert done["state"] == "done" and done["result"]["uri"] == "hoard://maps/land/l3", done    # both answers say «id»: the last one is the job's


def test_the_id_of_the_job_is_not_the_id_of_what_it_made(family):
    add, new_hub = family
    says = {"things": [{"kind": "part", "type": "mesh", "label": _label("Pieza"), "formats": ["mesh/stl"]}],
            "accepts": [{"type": "text", "tool": "part_new", "args": {"text": "$text"}, "gives": {"kind": "part", "id": "id"}, "does": DOES,
                         "wait": {"job": "job_id", "tool": "job_get", "args": {"id": "$job"}, "state": "state", "done": "done", "every_s": 1}}]}
    shop = add("shop", says)
    shop.handlers = {"part_new": lambda a: (shop.put("part", "p7", "Bisagra", ""), {"id": "p7", "job_id": "j1"})[1], "job_get": lambda a: {"state": "done", "id": "j1", "part": "p7"}}
    done = tools.call(new_hub(), "hub_convert", {"text": "Bisagra", "to": "shop/part"})
    assert done["state"] == "done" and done["result"]["uri"] == "hoard://shop/part/p7", done


def test_a_conversion_goes_on_after_a_closed_hub_and_a_stopped_app(family, tmp_path):
    add, new_hub = family
    asked, state = threading.Event(), {"now": "working"}

    def job_get(_args):
        asked.set()
        return {"state": state["now"], "file": str(tmp_path / "out.wav")}
    (tmp_path / "out.wav").write_bytes(b"RIFF")
    reader = add("reader", READER)
    reader.put("article", "1", "Café", "Texto")
    voice = add("voice", VOICE, {"speak": lambda a: {"job": "j9"}, "job_get": job_get})
    video = add("video", VIDEO, {"clip_from_audio": lambda a: {"id": 1}})
    video.put("clip", "1", "Clip", "x")
    hub = new_hub()
    begun = tools.call(hub, "hub_convert", {"uri": "hoard://reader/article/1", "to": "video", "wait_s": 0, "full": True})
    assert begun["total"] == 2 and asked.wait(5)
    hub.close()                                                             # it closes while the job goes on
    video.down()
    state["now"] = "done"
    hub = new_hub()
    runner = hub.facet("materials").runner
    kept = runner.conversion(begun["id"])
    assert kept["steps"][0]["state"] == "running" and kept["steps"][0]["phase"] == "waiting"
    runner.go_on()
    stuck = wait_for(lambda: (lambda c: c if c["state"] == "failed" else None)(runner.conversion(begun["id"])), 8)
    assert stuck and stuck["steps"][0]["state"] == "done" and "stopped" in stuck["error"], runner.conversion(begun["id"])
    assert [c[0] for c in voice.calls].count("speak") == 1                    # the voice is not asked twice
    video.up()
    end = tools.call(hub, "hub_convert_resume", {"id": begun["id"]})
    assert end["state"] == "done" and end["result"]["uri"] == "hoard://video/clip/1", json.dumps(end["steps"])
    assert [m["source"]["uri"] for m in hub.facet("materials").lineage("hoard://video/clip/1")["from"]] == ["hoard://reader/article/1"]
    assert any(f["flow_id"] == begun["id"] for f in hub.facet("flows").get_flow("")["flows"])


def test_a_lost_answer_waits_for_the_person_and_an_ask_for_its_answer(family):
    add, new_hub = family
    reader, slides = add("reader", READER), _slides(add)
    reader.put("article", "1", "Café", "Texto")
    ok = slides.handlers["deck_from_markdown"]

    def cut(_args):
        raise RuntimeError("cut")
    slides.handlers["deck_from_markdown"] = cut
    hub = new_hub()
    lost = tools.call(hub, "hub_convert", {"uri": "hoard://reader/article/1", "to": "slides"})
    assert lost["state"] == "needs_confirm", lost
    slides.handlers["deck_from_markdown"] = ok
    assert tools.call(hub, "hub_convert_resume", {"id": lost["id"]})["state"] == "needs_confirm" and slides.things == {}
    assert tools.call(hub, "hub_convert_resume", {"id": lost["id"], "confirm": True})["state"] == "done"

    add("post", {"accepts": [{"type": "text", "tool": "letter", "args": {"text": "$text"}, "gives": {"type": "document/pdf", "path": "p"}, "does": DOES,
                              "asks": [{"arg": "to", "label": _label("Para"), "required": True}]}]})
    hub.rescan()
    asks = tools.call(hub, "hub_convert", {"uri": "hoard://reader/article/1", "route": "reader/article>text/markdown>post:letter"})
    assert asks["state"] == "needs_input" and asks["id"] is None and asks["asks"][0]["arg"] == "to"


def test_why_a_format_does_not_come_out_is_said_in_words(family):
    add, new_hub = family
    add("reader", READER).put("article", "1", "Café", "Uno", only=["text/plain"])
    facet = new_hub().facet("materials")
    facet.refresh("reader")
    got = facet.take("hoard://reader/article/1", "text/markdown")
    assert not got["ok"] and got["reason"] in ("no_format", "not_found") and "_" not in got["error"] and " / " in got["error"], got


def test_a_format_that_does_not_come_out_goes_on_by_the_next_route(family):
    add, new_hub = family
    shelf_says = {"things": [{"kind": "paper", "type": "document", "label": _label("Papel"), "formats": ["document/pdf", "text/markdown"]}],
                  "accepts": [{"type": "text", "tool": "file_text", "args": {"text": "$text"}, "gives": {"kind": "paper", "id": "id"}, "does": DOES}]}
    shelf = add("shelf", shelf_says)
    shelf.handlers["file_text"] = lambda a: (shelf.put("paper", "p1", "Hola", a["text"], only=["text/markdown"]), {"id": "p1"})[1]
    printer = add("printer", {"accepts": [{"type": "text", "tool": "sheet", "args": {"text": "$text", "out": "$folder"}, "gives": {"type": "document/pdf", "path": "path"},
                                           "does": DOES, "time": "minutes"}]})

    def sheet(a):
        Path(a["out"], "hoja.pdf").write_bytes(b"%PDF")
        return {"path": str(Path(a["out"], "hoja.pdf"))}
    printer.handlers["sheet"] = sheet
    hub = new_hub()
    first = tools.call(hub, "hub_routes", {"from": "text/plain", "to": "document/pdf", "full": True})["routes"][0]
    assert first["steps"][0]["app"] == "shelf"
    done = tools.call(hub, "hub_convert", {"text": "Hola", "to": "document/pdf", "full": True})
    assert done["state"] == "done" and done["result"]["path"].endswith("hoja.pdf") and done["route"].endswith("printer:sheet"), done
    assert [x["uri"] for x in done["left"]] == ["hoard://shelf/paper/p1"]                  # what the first way made is still there, and it is said
    assert len(printer.calls) == len(shelf.calls) == 1
    again = tools.call(hub, "hub_convert", {"text": "Hola otra vez", "to": "document/pdf"})
    assert again["state"] == "done" and "left" not in again and len(shelf.calls) == 1      # learnt
    chosen = tools.call(hub, "hub_convert", {"text": "Hola", "route": first["id"]})
    assert chosen["state"] == "failed" and len(printer.calls) == 2                         # the way the person chose is not changed for another


def test_adding_to_a_thing(family):
    add, new_hub = family
    slides = _slides(add)
    slides.put("deck", "1", "Consejo", "x")
    slides.handlers["asset_import"] = lambda a: {"asset": 4}
    hub = new_hub()
    hub.facet("materials").refresh_all()
    assert [t["tool"] for t in tools.call(hub, "hub_routes", {"into": "hoard://slides/deck/1"})["takes"]] == ["asset_import"]
    done = tools.call(hub, "hub_convert", {"path": str(slides.picture), "into": "hoard://slides/deck/1"})
    assert done["state"] == "done" and done["result"]["uri"] == "hoard://slides/deck/1", done
    assert slides.calls == [("asset_import", {"deck_id": "1", "path": str(slides.picture)})]
    time.sleep(0.02)
    slides.picture.write_bytes(b"other")
    stale = tools.call(hub, "hub_stale", {})
    assert stale["total"] == 1 and stale["items"][0]["can_redo"] is False
    assert tools.call(hub, "hub_redo", {"uri": "hoard://slides/deck/1"})["reason"] == "added"


def test_the_list_is_fast_with_many_things(family):
    add, new_hub = family
    add("reader", READER).down()
    facet = new_hub().facet("materials")
    facet._keep("reader", [{"uri": f"hoard://reader/article/{i}", "kind": "article", "type": "page", "title": f"Artículo {i}", "updated": f"2026-12-{i % 28 + 1:02d}",
                            "revision": str(i), "formats": []} for i in range(6000)])
    first = facet.things(limit=60)
    assert first["total"] == 6000 and first["took_ms"] < 300
    every = facet.things(limit=5000)
    assert len(every["things"]) == 5000 and every["version"] == facet.things(limit=5000)["version"] and every["took_ms"] < 1500


# ---- what reaches the tool ---------------------------------------------------------------------------------------------------

DESK = {"v": 1, "things": [{"kind": "note", "type": "text", "label": {"es": "Nota", "en": "Note"}, "formats": ["text/markdown"]}],
        "accepts": [{"type": ["text/plain", "text/markdown"], "tool": "note_file", "args": {"path": "$path", "title": "$title?"}, "gives": {"kind": "note", "id": "id"},
                     "does": {"es": "Guarda la nota", "en": "Keeps the note"}},
                    {"type": "contact/json", "tool": "card_make", "args": {"name": "$title", "card": "$json"}, "gives": {"kind": "note", "id": "id"},
                     "does": {"es": "Guarda la ficha", "en": "Keeps the card"}},
                    {"type": "quote/json", "tool": "cite", "args": {"origin": "$origin", "text": "$text"}, "gives": {"kind": "note", "id": "id"},
                     "does": {"es": "Guarda la cita", "en": "Keeps the quote"}}]}


def _desk(add):
    app = add("desk", DESK)

    def keep(args):
        n = str(len(app.things) + 1)
        app.put("note", n, args.get("title") or args.get("name") or "x", Path(args["path"]).read_text(encoding="utf-8") if args.get("path") else args.get("text") or "")
        return {"id": n}
    app.handlers = {"note_file": keep, "card_make": keep, "cite": keep}
    return app


def _done(hub, **args):
    facet = hub.facet("materials")
    begun = facet.runner.convert(args)
    return facet.runner.wait(begun["id"], 20) if begun.get("id") else begun


def test_a_loose_record_says_its_name_and_where_it_is_from(family, tmp_path):
    add, new_hub = family
    desk, hub = _desk(add), new_hub()
    card, quote_ = tmp_path / "x1.json", tmp_path / "x2.json"
    card.write_text(json.dumps({"name": "Begoña Muñoz"}), encoding="utf-8")
    quote_.write_text(json.dumps({"uri": "hoard://reader/article/1", "title": "El adobe", "text": "La cal deja pasar el vapor."}), encoding="utf-8")
    assert _done(hub, path=str(card), type="contact/json", to="desk")["state"] == "done"
    assert desk.calls[-1][1]["name"] == "Begoña Muñoz"
    assert _done(hub, path=str(quote_), type="quote/json", route="quote/json>quote/json>desk:cite")["state"] == "done"
    assert desk.calls[-1][1]["origin"]["uri"] == "hoard://reader/article/1" and desk.calls[-1][1]["text"].startswith("La cal deja pasar el vapor.")


def test_a_passage_goes_as_text_where_a_text_is_asked(family, tmp_path):
    add, new_hub = family
    desk, hub = _desk(add), new_hub()
    quote_ = tmp_path / "pasaje.json"
    quote_.write_text(json.dumps({"title": "El adobe", "text": "La cal deja pasar el vapor."}), encoding="utf-8")
    assert _done(hub, path=str(quote_), type="quote/json", route="quote/json>quote/json>desk:note_file")["state"] == "done"
    sent = desk.calls[-1][1]["path"]
    assert sent.endswith(".md") and desk.things[("note", "1")]["body"] == "La cal deja pasar el vapor.\n\n(El adobe)"
    code = tmp_path / "agua.py"
    code.write_text("print(1)\n", encoding="utf-8")
    assert _done(hub, path=str(code), route="code/text>code/text>desk:note_file")["state"] == "done" and desk.calls[-1][1]["path"].endswith("agua.txt")
    said = tmp_path / "reunión.srt"
    said.write_text("1\n00:00:00,000 --> 00:00:04,000\nEmpezamos.\n", encoding="utf-8")
    assert _done(hub, path=str(said), route="text/srt>text/srt>desk:note_file")["state"] == "done" and desk.calls[-1][1]["path"].endswith("reunión.txt")
    assert not fm.fits("code/zip", "text") and fm.fits("code/text", "text")


def test_what_the_app_says_is_what_the_person_reads(family, tmp_path):
    add, new_hub = family
    desk, hub = _desk(add), new_hub()
    old = tmp_path / "vieja.txt"
    old.write_bytes("Peñaranda".encode("cp1252"))
    desk.handlers["note_file"] = lambda args: {"id": "", "message": "Esa nota no trae nada que guardar."}
    got = _done(hub, path=str(old), to="desk")
    assert got["state"] == "failed" and got["error"] == "Esa nota no trae nada que guardar."
    desk.handlers["note_file"] = lambda args: {"ok": False, "error": "failed", "message": "Aquí no hay vídeo."}
    assert _done(hub, path=str(old), to="desk")["error"] == "refused: failed: Aquí no hay vídeo."
    from hoard_link.hub.materials_run import read_text
    assert read_text(str(old)) == "Peñaranda"
