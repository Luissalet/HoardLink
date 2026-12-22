"""What an agent meets on an errand: finding the tool, its definition in short, a call that helps, and materials in one language."""

from __future__ import annotations

import json
import time

import pytest

from hoard_link import fam_materials as fm
from hoard_link.hub import agent_call, mcp, tools
from hoard_link.hub.toolbox import brief, normal, signature

from ._hub_fakes import FakeApp, make_hub
from .test_materials import READER, _slides, family  # noqa: F401 - `family` is a fixture

TEXT = {"type": "string"}
PNG = "iVBORw0KGgo" + "A" * 4001


def _spec(name, line, props=None, need=(), **more):
    return {"name": name, "description": line, "inputSchema": {"type": "object", "properties": props or {}, "required": list(need)}, **more}


@pytest.fixture
def house(tmp_path):
    """Two apps with a catalogue: one makes slides, the other reads aloud."""
    def create(args):
        if "title" not in args:
            return 422, {"error": "Extra inputs are not permitted", "code": "invalid_arguments"}
        return {"id": "7", "title": args["title"], "cover": PNG}
    slides = FakeApp("slides", [_spec("deck_create", "Make a presentation from a text.", {"notes": TEXT, "title": TEXT}, ["title"]),
                                _spec("deck_list", "The decks there are.", annotations={"readOnlyHint": True})], {"deck_create": create})
    voice = FakeApp("voice", [_spec("chapter_read", "Read a chapter aloud with one voice per character.", {"text": TEXT}, ["text"])])
    hub = make_hub(tmp_path, [slides, voice])
    yield hub, slides, voice
    hub.close()
    slides.stop()
    voice.stop()


def test_a_definition_takes_a_few_lines():
    block = {"type": "object", "required": ["kind"], "properties": {
        "kind": {"enum": ["text", "image"]}, "next": {"$ref": "#/$defs/Block"}, "note": {"type": "string", "description": "x" * 5000}}}
    spec = _spec("slide_add", "Add a slide.\nMore.\nKeywords: diapositiva, hoja", {
        "title": {"type": ["string", "null"], "description": "What it says\nat the top."}, "deck_id": TEXT,
        "blocks": {"type": "array", "items": {"$ref": "#/$defs/Block"}}, "layout": {"enum": ["title", "two"], "default": "title"}}, ["deck_id"])
    spec["inputSchema"]["$defs"] = {"Block": block}
    short = brief(spec)
    assert list(short["args"])[0] == "deck_id*" and short["does"] == "Add a slide. More."
    assert short["args"]["title"] == "str · What it says at the top." and short["args"]["layout"] == 'title|two="title"'
    assert short["args"]["blocks"] == "[Block]" and short["types"] == {"Block": "{kind: text|image, next?: Block, note?: str}"}
    assert len(json.dumps(short)) < 500 and signature(spec) == "deck_id, title?, blocks?, layout?"
    assert normal({"name": "x", "schema": {"type": "object"}, "writes": True}) == {
        "name": "x", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": False}}


def test_a_sentence_finds_the_tool_also_in_a_stopped_app(house):
    hub, _, voice = house
    for app in ("slides", "voice"):
        assert tools.call(hub, "hub_app_tools", {"app": app})["ok"]
    found = tools.call(hub, "hub_tool_find", {"q": "leer un capítulo en voz alta con una voz para cada personaje"})["tools"]
    first = next((r for r in found if r.get("app") == "voice"), None)
    assert first is not None, found
    assert (first["tool"], first["args"], first["writes"]) == ("chapter_read", "text", True)
    assert "deck_create" in [r["tool"] for r in tools.call(hub, "hub_tool_find", {"q": "make a presentation from this text"})["tools"][:3]]
    voice.stop()
    assert "chapter_read" in [r["tool"] for r in tools.call(hub, "hub_tool_find", {"q": "un capítulo con voces"})["tools"][:3]]
    kept = tools.call(hub, "hub_app_tools", {"app": "voice"})
    assert kept["stopped"] is True and kept["tools"] == ["chapter_read(text) · Read a chapter aloud with one voice per character."]
    nothing = tools.call(hub, "hub_tool_find", {"q": "xyzzy plugh"})
    assert nothing["tools"] == [] and nothing["note"]
    assert tools.call(hub, "hub_tool_find", {"q": "leer", "app": "nobody"})["ok"] is False


def test_the_tools_of_an_app_in_the_size_asked_for(house):
    hub, _, _ = house
    listed = tools.call(hub, "hub_app_tools", {"app": "slides", "limit": 1})
    assert listed["tools"] == ["deck_create(title, notes?) · Make a presentation from a text."] and (listed["total"], listed["more"]) == (2, 1)
    one = tools.call(hub, "hub_app_tools", {"app": "slides", "tool": "deck_create"})
    assert one["args"] == {"title*": "str", "notes": "str"}
    whole = tools.call(hub, "hub_app_tools", {"app": "slides", "tool": "deck_create", "full": True})
    assert whole["tools"][0]["inputSchema"]["required"] == ["title"]
    asked = tools.call(hub, "hub_app_tools", {"app": "slides", "query": "presentación"})
    assert asked["tools"][0]["tool"] == "deck_create"
    wrong = tools.call(hub, "hub_app_tools", {"app": "slides", "tool": "create_deck"})
    assert wrong["ok"] is False and "deck_create" in wrong["similar"]["create_deck"]


def test_a_refused_call_says_what_the_tool_expects_and_a_picture_travels_as_one(house):
    hub, _, _ = house
    tools.call(hub, "hub_app_tools", {"app": "slides"})
    wrong = tools.call(hub, "hub_call_app", {"app": "slides", "tool": "deck_create", "arguments": {"notes": "Uno"}})
    assert wrong["ok"] is False and wrong["expects"]["args"] == {"title*": "str", "notes": "str"}
    other = tools.call(hub, "hub_call_app", {"app": "slides", "tool": "create_deck", "arguments": {}})
    assert other["ok"] is False and other["similar"][0] == "deck_create"
    good = tools.call(hub, "hub_call_app", {"app": "slides", "tool": "deck_create", "arguments": {"title": "Uno"}})
    assert good["ok"] and good["result"]["id"] == "7" and not {"status", "contract", "tool", "app"} & set(good)
    text, picture = mcp._text(good)["content"]
    assert picture == {"type": "image", "data": PNG, "mimeType": "image/png"} and len(text["text"]) < 300 and "\n" not in text["text"]
    assert agent_call.pictures({"a": "iVBORw0KGgo", "b": "a sentence " * 400})[1] == []


def test_a_stopped_app_is_started_for_the_call_and_the_answer_names_what_was_made(family, monkeypatch):  # noqa: F811
    add, new_hub = family
    slides = _slides(add)

    def make(args):
        slides.put("deck", "9", "Uno", args["markdown"], updated=fm.iso(time.time()))
        return {"deck": {"id": "9"}}
    slides.handlers = {"deck_from_markdown": make}
    hub = new_hub()
    asked = {"app": "slides", "tool": "deck_from_markdown", "arguments": {"markdown": "# Uno"}}
    slides.down()
    stopped = tools.call(hub, "hub_call_app", dict(asked))
    assert stopped["ok"] is False and "is stopped" in stopped["error"]

    def start(app_id, **_):
        slides.up()
        hub.facet("materials").read_ports()
        return {"ok": True, "app": app_id, "ready": True}
    monkeypatch.setattr(hub, "start", start)
    monkeypatch.setattr(hub.get("slides"), "launchable", True)
    done = tools.call(hub, "hub_call_app", dict(asked))
    assert done["ok"] and done["started"] is True, json.dumps(done)
    assert [t["uri"] for t in done["things"]] == ["hoard://slides/deck/9"]


def test_a_slow_start_is_told_and_not_waited_for(house, monkeypatch):
    hub, _, _ = house
    monkeypatch.setattr(hub, "start", lambda app_id, **_: time.sleep(3) or {"ok": True})
    told = agent_call.start(hub, "slides", wait_s=0.1)
    assert told["ok"] is True and told["ready"] is False and told["state"] == "starting"


def test_materials_in_one_language_with_a_guessed_kind_put_right(family):  # noqa: F811
    add, new_hub = family
    reader, slides = add("reader", READER), _slides(add)
    for n, title in (("1", "Café"), ("2", "Té")):
        reader.put("article", n, title, f"# {title}\n\nTexto")
    hub = new_hub()
    hub.facet("materials").refresh_all()
    row = tools.call(hub, "hub_things", {"q": "cafe"})["things"][0]
    assert row == {"uri": "hoard://reader/article/1", "title": "Café", "type": "page", "updated": row["updated"]}
    got = tools.call(hub, "hub_routes", {"uri": "hoard://reader/page/1"})
    assert got["from"]["uri"] == "hoard://reader/article/1" and got["routes"][0]["does"] == "Lo hace"
    assert tools.call(hub, "hub_routes", {"uri": "hoard://reader/page/1", "lang": "en"})["routes"][0]["does"] == "Does it"
    assert tools.call(hub, "hub_routes", {"uri": "hoard://reader/page/77"})["kinds"] == ["article"]
    none = tools.call(hub, "hub_routes", {"uri": "hoard://reader/article/1", "to": "mesh"})
    assert none["ok"] and not none.get("routes") and none["can_become"] and "mesh" in none["note"]

    both = tools.call(hub, "hub_convert", {"uri": "hoard://reader/article/1", "to": ["deck", "document/pdf"]})
    assert both["ok"] and [(r["for"], r["state"]) for r in both["results"]] == [("deck", "done"), ("document/pdf", "done")]
    several = tools.call(hub, "hub_convert", {"uris": ["hoard://reader/article/1", "hoard://reader/article/2"], "to": "deck"})
    assert several["ok"] and len({r["result"]["uri"] for r in several["results"]}) == 2 and slides.things
