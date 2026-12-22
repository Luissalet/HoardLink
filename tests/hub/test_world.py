"""One world for every app: the traits of a character by moment, what was made with which, and the offers."""

from __future__ import annotations

import json

from hoard_link import fam_materials as fm
from hoard_link import fam_world as fw
from hoard_link.hub import tools

from ._hub_fakes import http, serve, ui_headers
from .test_materials import DOES, App, _label, family  # noqa: F401 - the fixture

START = {"at": "start", "label": {"es": "Al principio", "en": "At the start"}, "order": 0,
         "set": {"look": {"Ojos": "verdes", "Pelo": "negro, largo"}, "voice": {"Voz": "grave"}, "age": {"Edad": "34 años"}}}
SCAR = {"at": "c3", "label": {"es": "Capítulo 3", "en": "Chapter 3"}, "order": 3, "set": {"look": {"Cicatriz": "en la ceja izquierda"}}}
CROP = {"at": "c7", "label": {"es": "Capítulo 7", "en": "Chapter 7"}, "order": 7, "set": {"look": {"Pelo": "corto"}, "clothes": {"Abrigo": None}}}


# ---- the reckoning ---------------------------------------------------------------------------------------------------------

def test_a_trait_without_an_article_says_what_it_is():
    at = {"order": 3, "label": {"es": "Capítulo 3", "en": "Chapter 3"}}
    burned = {"part": "look", "trait": "Estado", "before": None, "now": "quemado", "since": at}
    assert fw.sentence(burned) == {"es": "Estado: quemado, desde el capítulo 3", "en": "Estado: quemado, since chapter 3"}
    assert fw.sentence({**burned, "trait": "Cicatriz", "now": "en la ceja"})["es"] == "La cicatriz es posterior (capítulo 3)"
    assert fw.sentence({**burned, "since": None})["es"] == "Estado: quemado"


def test_a_sentence_reads_as_one():
    said = fw.sentence({"trait": "Voz", "before": "Grave, arrastra las eses", "now": "Ronca de tanto gritar", "since": {"label": {"es": "Capítulo 5", "en": "Chapter 5"}, "order": 5}})
    assert said == {"es": "Voz: antes grave, arrastra las eses; ahora ronca de tanto gritar, desde el capítulo 5", "en": "Voz: was grave, arrastra las eses; now ronca de tanto gritar, since chapter 5"}
    assert fw.sentence({"trait": "Casa", "before": "Villa Mercedes", "now": "ONG del puerto", "since": None})["es"] == "Casa: antes Villa Mercedes; ahora ONG del puerto"


def test_values_at_a_moment():
    stages = fw.clean_stages({"stages": [CROP, START, SCAR, {"at": ""}, "x"]})
    assert [s["at"] for s in stages] == ["start", "c3", "c7"]
    assert "Cicatriz" not in fw.values_at(stages, "start")["look"] and fw.values_at(stages, "c3")["look"]["Pelo"] == "negro, largo"
    assert fw.values_at(stages)["look"] == {"Ojos": "verdes", "Pelo": "corto", "Cicatriz": "en la ceja izquierda"}
    between = {"id": "c5", "label": {"es": "Capítulo 5", "en": "Chapter 5"}, "order": 5}          # a chapter where nothing changes
    assert fw.values_at(stages, between)["look"]["Cicatriz"] and fw.values_at(stages, between)["look"]["Pelo"] == "negro, largo"


def test_what_leaves_a_result_behind():
    before = fw.clean_stages([START])
    used = fw.only(fw.values_at(before), fw.reads_for("image/png"))
    after = fw.clean_stages([START, SCAR])
    got = fw.judge(after, used, fw.reads_for("image"))
    assert got["state"] == "old" and got["why"][0]["text"]["es"] == "La cicatriz es posterior (capítulo 3)" and got["why"][0]["now"] == "en la ceja izquierda"
    voice = fw.only(fw.values_at(before), fw.reads_for("voice"))
    assert fw.judge(after, voice, fw.reads_for("voice"))["state"] == "ok"
    # the same portrait, said to be of the start: right for its moment, until the scar
    got = fw.judge(after, used, fw.reads_for("image"), "start")
    assert got["state"] == "until" and got["until"]["at"] == "c3"
    eyes = fw.clean_stages([{**START, "set": {**START["set"], "look": {"Ojos": "grises", "Pelo": "Negro; largo"}}}, SCAR])
    got = fw.judge(eyes, used, fw.reads_for("image"), "start")
    assert got["state"] == "old" and [w["trait"] for w in got["why"]] == ["Ojos"] and got["why"][0]["text"]["es"] == "Ojos: antes verdes; ahora grises"


# ---- with apps -----------------------------------------------------------------------------------------------------------------

BOOK = {"things": [{"kind": "character", "type": "character", "label": _label("Personaje"), "formats": ["character/json", "text/markdown"]},
                   {"kind": "card", "type": "text", "label": _label("Ficha"), "formats": ["data/json"]}]}
STUDIO = {"things": [{"kind": "portrait", "type": "image", "label": _label("Retrato"), "formats": ["image/png"]}],
          "accepts": [{"type": "character/json", "tool": "draw", "args": {"card": "$json"}, "gives": {"kind": "portrait", "id": "id"}, "does": DOES}]}
READS = {"things": [{"kind": "reading", "type": "audio", "label": _label("Lectura"), "formats": ["audio/wav"]}],
         "accepts": [{"type": "text/markdown", "tool": "read", "args": {"text": "$text"}, "gives": {"kind": "reading", "id": "id"}, "does": DOES}]}
VOICES = {"things": [{"kind": "voice", "type": "voice", "label": _label("Voz"), "formats": ["voice/json"]}],
          "accepts": [{"type": "character/json", "tool": "cast", "args": {"card": "$json"}, "gives": {"kind": "voice", "id": "id"}, "does": DOES}]}


class Book(App):
    """The app that has the characters: it answers for each moment."""

    def say(self, id_, name, stages, kind="character"):
        self.put(kind, id_, name, json.dumps(stages), updated=f"2026-12-21T10:00:{len(stages):02d}Z", stages=stages)

    def _things(self, q):
        return [fm.thing(k, i, t["title"], updated=t["updated"], revision=t["revision"], traits={"stages": t["stages"]}) for (k, i), t in self.things.items() if q.wants(k) and q.id in (None, i)]

    def _material(self, ref, type_):
        t = self.things.get((ref.kind, ref.id))
        if not t:
            return None
        at = (ref.locator or "")[3:]
        moment = fw.moment_of(fw.clean_stages(t["stages"]), at) or ({"id": "c5", "label": _label("Capítulo 5"), "order": 5} if at == "c5" else None)
        return fm.data({"name": t["title"], "at": moment, "traits": {p: {"values": v} for p, v in fw.values_at(fw.clean_stages(t["stages"]), moment).items()}}, type_)


def _maker(add, app_id, materials, tool, kind):
    app = add(app_id, materials)

    def make(args):
        n = str(len(app.things) + 1)
        app.put(kind, n, args["card"]["name"], json.dumps(args["card"]))
        return {"id": n}
    app.handlers = {tool: make}
    return app


def test_a_scar_leaves_the_portrait_behind_and_not_the_voice(family, tmp_path):  # noqa: F811
    add, new_hub = family
    book = Book("book", tmp_path / "apps" / "book", BOOK)
    studio, voices = _maker(add, "studio", STUDIO, "draw", "portrait"), _maker(add, "voices", VOICES, "cast", "voice")
    _maker(add, "reader", READS, "read", "reading")              # what reads the card aloud makes nothing of them
    nerea = "hoard://book/character/1"
    book.say("1", "Nerea", [START])
    hub = new_hub()
    try:
        hub.facet("materials").refresh_all()
        assert [t["title"] for t in tools.call(hub, "hub_world", {"type": "character", "q": "nerea"})["things"]] == ["Nerea"]
        for to in ("image", "voice"):
            assert tools.call(hub, "hub_convert", {"uri": nerea, "to": to})["state"] == "done"
        seen = tools.call(hub, "hub_world", {"uri": nerea})
        assert {r["type"]: r["state"] for r in seen["made"]} == {"image": "ok", "voice": "ok"} and all(c["have"] for c in seen["can_make"])

        book.say("1", "Nerea", [START, SCAR])
        seen = tools.call(hub, "hub_world", {"uri": nerea})
        by = {r["type"]: r for r in seen["made"]}
        assert by["image"]["state"] == "old" and by["voice"]["state"] == "ok" and seen["behind"] == 1
        assert by["image"]["why"][0]["text"]["es"] == "La cicatriz es posterior (capítulo 3)"
        assert [s["changes"][0]["trait"] for s in seen["thing"]["stages"][1:]] == ["Cicatriz"]
        assert tools.call(hub, "hub_stale", {})["total"] == 1                       # the list everybody reads agrees: the voice is not there
        told = tools.call(hub, "hub_world", {"made": "hoard://studio/portrait/1"})
        assert told["state"] == "old" and told["from"]["title"] == "Nerea" and [s["at"] for s in told["stages"]] == ["start", "c3"]

        # made again: beside the old one until somebody says which
        again = tools.call(hub, "hub_world_redo", {"uri": "hoard://studio/portrait/1"})
        assert again["state"] == "done" and "Cicatriz" in studio.things[("portrait", "2")]["body"]
        portrait = next(r for r in tools.call(hub, "hub_world", {"uri": nerea})["made"] if r["type"] == "image")
        offer = portrait["offer"]
        assert portrait["result"]["uri"].endswith("/1") and offer["result"]["uri"].endswith("/2") and offer["state"] == "ok"
        assert tools.call(hub, "hub_world_redo", {"uri": "hoard://studio/portrait/1"})["state"] == "waiting_decision"
        assert tools.call(hub, "hub_world", {"made": "hoard://studio/portrait/2"})["is_offer"] is True
        row = next(r for r in hub.facet("waiting").rows(fresh=True) if r["kind"] == "offer")                       # it waits with everything else
        assert row["id"] == f"offer:{offer['id']}" and row["uri"].endswith("/2") and [x["body"]["keep"] for x in row["actions"]] == [True, False]
        assert tools.call(hub, "hub_world_decide", {"id": offer["id"], "keep": True})["kept"] is True
        kept = [r for r in tools.call(hub, "hub_world", {"uri": nerea})["made"] if r["type"] == "image"]
        assert [(r["result"]["uri"][-1], r["state"]) for r in kept] == [("2", "ok")] and tools.call(hub, "hub_stale", {})["total"] == 0
        tools.call(hub, "hub_world_decide", {"id": offer["id"], "action": "undo"})
        assert next(r for r in tools.call(hub, "hub_world", {"uri": nerea})["made"] if r["type"] == "image")["offer"]["id"] == offer["id"]
        tools.call(hub, "hub_world_decide", {"id": offer["id"], "keep": False})
        assert next(r for r in tools.call(hub, "hub_world", {"uri": nerea})["made"] if r["type"] == "image")["result"]["uri"].endswith("/1")
    finally:
        book.down()


def test_moments_the_right_portrait_for_its_chapter(family, tmp_path):  # noqa: F811
    add, new_hub = family
    book, studio = Book("book", tmp_path / "apps" / "book", BOOK), _maker(add, "studio", STUDIO, "draw", "portrait")
    book.say("1", "Nerea", [START, SCAR, CROP])
    nerea, hub = "hoard://book/character/1", new_hub()
    try:
        hub.facet("materials").refresh_all()
        done = tools.call(hub, "hub_convert", {"uri": nerea + "#at:start", "to": "image"})
        assert done["state"] == "done" and "Cicatriz" not in studio.things[("portrait", "1")]["body"]
        row = tools.call(hub, "hub_world", {"uri": nerea})["made"][0]
        assert row["at"]["id"] == "start" and row["state"] == "until" and row["until"]["at"] == "c3" and row["why"][0]["trait"] == "Cicatriz"
        assert tools.call(hub, "hub_stale", {})["total"] == 0                       # it is not wrong: it is of the start

        # for chapter 5, where nothing changes: its app says where it falls
        assert tools.call(hub, "hub_world_redo", {"id": row["id"], "at": "c5"})["state"] == "done"
        assert "Cicatriz" in studio.things[("portrait", "2")]["body"]
        rows = {r["result"]["uri"][-1]: r for r in tools.call(hub, "hub_world", {"uri": nerea})["made"]}
        assert rows["1"]["state"] == "ok" and rows["1"]["next"]["id"] == rows["2"]["id"] and rows["1"]["offer"] is None
        assert rows["2"]["at"] == {"id": "c5", "label": _label("Capítulo 5"), "order": 5.0} and rows["2"]["state"] == "until" and rows["2"]["until"]["at"] == "c7"
        assert rows["2"]["why"][0]["text"]["es"] == "Pelo: antes negro, largo; ahora corto, desde el capítulo 7"
        tools.call(hub, "hub_world_decide", {"id": rows["2"]["id"], "action": "accept"})     # it will do for the rest of the book
        assert all(r["state"] == "ok" for r in tools.call(hub, "hub_world", {"uri": nerea})["made"])
        assert tools.call(hub, "hub_convert", {"uri": nerea + "#at:nowhere", "to": "image"})["reason"] == "bad_moment"
    finally:
        book.down()


def test_what_an_app_made_by_itself(family, tmp_path):  # noqa: F811
    add, new_hub = family
    book, studio = Book("book", tmp_path / "apps" / "book", BOOK), _maker(add, "studio", STUDIO, "draw", "portrait")
    book.say("1", "Nerea", [START])
    studio.put("portrait", "9", "Nerea a mano", "x")
    hub = new_hub()
    hub.facet("materials").refresh_all()
    server = serve(hub)
    try:
        base, headers = hub.config.url, ui_headers(hub)
        status, got = http(base + "/api/world/made", {"result": {"uri": "hoard://studio/portrait/9"}, "from": "hoard://book/character/1#at:start"}, headers)
        assert status == 200 and got["at"]["id"] == "start" and got["reads"][0] == "look", got
        eyes = {**START, "set": {**START["set"], "look": {"Ojos": "grises", "Pelo": "negro, largo"}}}
        book.say("1", "Nerea", [eyes])
        row = http(base + "/api/world?uri=hoard%3A%2F%2Fbook%2Fcharacter%2F1", headers=headers)[1]["made"][0]
        assert row["state"] == "old" and row["can_redo"] is True
        assert http(base + "/api/world/made", {"result": {"path": "/tmp/busto.glb", "type": "mesh", "title": "Busto"}, "from": "hoard://book/character/1#at:start"}, headers)[0] == 200
        by_hand = next(r for r in http(base + "/api/world?uri=hoard%3A%2F%2Fbook%2Fcharacter%2F1", headers=headers)[1]["made"] if r["type"] == "mesh")
        assert by_hand["can_redo"] is False                            # no app makes one of a card: only the person can
        started = http(base + "/api/world/redo", {"source": "hoard://book/character/1"}, headers)[1]["started"]
        assert [s["ok"] for s in started] == [True]
        assert hub.facet("materials").runner.wait(started[0]["conversion"], 20)["state"] == "done"
        offer = http(base + "/api/world?made=hoard%3A%2F%2Fstudio%2Fportrait%2F9", headers=headers)[1]["offer"]
        assert offer["result"]["uri"] == "hoard://studio/portrait/2" and offer["at"]["id"] == "start"
        assert http(base + "/api/world?made=hoard%3A%2F%2Fstudio%2Fportrait%2F77", headers=headers)[1] == {"ok": True, "from": None}
        assert http(base + "/api/world/made", {})[0] == 401
    finally:
        server.shutdown()
        book.down()
