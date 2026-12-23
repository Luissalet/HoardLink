"""Proposals: keep, discard, stale, undo, rehearsal and stored calls, over a small app that behaves like the real ones."""

from __future__ import annotations

import json
import random

import pytest

from hoard_link import fam_proposals as fp
from hoard_link import family
from hoard_link.agentkit import AppError, Tool, ann, call_tool
from hoard_link.sqlkit import Database

NOTES = ("Las ventas suben un 12 % en el trimestre. El margen se mantiene en el 31 %. Falta cerrar el dato de Lisboa. "
         "Hay que dar las gracias al equipo de campo. La siguiente revisión es en marzo.")


def test_a_thing_is_read_as_tables(tmp_path):
    app = App(tmp_path)
    p = fp.Proposals(tmp_path, app="demo", ctx=lambda: app)
    p.kind("deck", load=lambda a, i: a.load(i), apply=lambda a, ref, v: a.apply(ref, v))
    got = p.call_tool("proposal_document", {"uri": "hoard://demo/deck/d1"})
    assert got["title"] == "Trimestre" and got["document"]["slides"][0]["id"] == "a"
    assert got["tables"] == [{"path": "slides", "rows": 4, "columns": [
        {"name": "id", "type": "text"}, {"name": "title", "type": "text"}, {"name": "notes", "type": "text"}]}]
    page = p.call_tool("proposal_document", {"uri": "hoard://demo/deck/d1", "path": "slides", "offset": 1, "limit": 2})
    assert [r["id"] for r in page["rows"]] == ["b", "c"] and (page["total"], page["next"]) == (4, 3)
    assert p.read("hoard://demo/deck/d1", "slides/b/title")["value"] == "Ventas"
    with pytest.raises(AppError):
        p.read("hoard://demo/deck/d1", "slides/z")
    nested = {"rows": [{"id": 1, "n": 2, "on": "2026-01-02", "ok": True, "sub": [{"id": "x", "v": 1.5}]}]}
    assert [t["path"] for t in fp.tables_in(nested)] == ["rows", "rows/1/sub"]
    assert {c["name"]: c["type"] for c in fp.tables_in(nested)[0]["columns"]} == {"id": "number", "n": "number", "on": "date", "ok": "boolean", "sub": "json"}


class App:
    """Decks with slides in SQLite, written with the same shape of functions a real app has."""

    def __init__(self, folder, new_ids=False):
        self.db = Database(folder / "app.db", migrations=[
            "CREATE TABLE decks(id TEXT PRIMARY KEY, title TEXT);"
            "CREATE TABLE slides(id TEXT PRIMARY KEY, deck TEXT, position INTEGER, title TEXT, notes TEXT, revision INTEGER DEFAULT 1);"
            "CREATE TABLE audit(id INTEGER PRIMARY KEY, what TEXT);"])
        self.new_ids, self.sent, self.writes, self.seq = new_ids, [], 0, 0
        self.db.insert("decks", {"id": "d1", "title": "Trimestre"})
        for i, (sid, title) in enumerate((("a", "Portada"), ("b", "Ventas"), ("c", "Margen"), ("d", "Cierre")), 1):
            self.db.insert("slides", {"id": sid, "deck": "d1", "position": i, "title": title, "notes": NOTES if sid == "b" else ""})

    def slides(self, deck):
        return [dict(r) for r in self.db.query("SELECT * FROM slides WHERE deck = ? ORDER BY position", (deck,))]

    def load(self, deck):
        row = self.db.one("SELECT * FROM decks WHERE id = ?", (deck,))
        return row and {"title": row["title"], "slides": [{"id": s["id"], "title": s["title"], "notes": s["notes"]} for s in self.slides(deck)]}

    def patch(self, sid, **values):
        self.writes += 1
        for key, value in values.items():
            assert key in ("title", "notes")
            if key == "title" and not value:
                raise AppError("invalid", "A slide needs a title.")
            self.db.execute(f"UPDATE slides SET {key} = ?, revision = revision + 1 WHERE id = ?", (value, sid))

    def order(self, deck, ids):
        for i, sid in enumerate(ids, 1):
            self.db.execute("UPDATE slides SET position = ? WHERE id = ?", (i, sid))

    def add(self, deck, item, after):
        with self.db.tx():
            self.seq += 1
            sid = f"n{self.seq}" if self.new_ids or not item.get("id") else item["id"]
            ids = [s["id"] for s in self.slides(deck)]
            self.db.insert("slides", {"id": sid, "deck": deck, "position": 0, "title": item.get("title", ""), "notes": item.get("notes", "")})
            ids.insert(ids.index(after) + 1 if after in ids else 0, sid)
            self.order(deck, ids)
        return sid

    def delete(self, sid):
        self.db.execute("DELETE FROM slides WHERE id = ?", (sid,))

    def apply(self, ref, value):
        if ref.parts == ("title",):
            self.db.execute("UPDATE decks SET title = ? WHERE id = ?", (value, ref.id))
        elif len(ref.parts) == 2 and ref.op == "insert":
            return "slides/" + self.add(ref.id, value, ref.after)
        elif len(ref.parts) == 2:
            assert value is fp.MISSING
            self.delete(ref.parts[1])
        elif ref.parts[2] == fp.AFTER:
            ids = [s["id"] for s in self.slides(ref.id) if s["id"] != ref.parts[1]]
            ids.insert(ids.index(value) + 1 if value else 0, ref.parts[1])
            self.order(ref.id, ids)
        else:
            self.patch(ref.parts[1], **{ref.parts[2]: value})


def tools(app):
    w, r = ann(), ann(read_only=True)
    return [
        Tool("slide_update", "Edit a slide.", None, w, lambda ctx, a: (app.patch(a["slide_id"], **{k: a[k] for k in ("title", "notes") if k in a}), {"slide_id": a["slide_id"]})[1]),
        Tool("slide_add", "Add a slide.", None, w, lambda ctx, a: {"slide_id": app.add(a["deck_id"], a, a.get("after"))}),
        Tool("slide_delete", "Delete a slide.", None, w, lambda ctx, a: (app.delete(a["slide_id"]), {"ok": True})[1]),
        Tool("slides_order", "Order the slides.", None, w, lambda ctx, a: (app.order(a["deck_id"], a["order"]), {"ok": True})[1]),
        Tool("deck_get", "Read a deck.", None, r, lambda ctx, a: app.load(a["deck_id"])),
        Tool("audit_add", "Write elsewhere.", None, w, lambda ctx, a: (app.patch("a", title="X"), app.db.insert("audit", {"what": "x"}), {"ok": True})[2]),
        Tool("ask_model", "Ask the model, then write.", None, w, lambda ctx, a: (family.chat([]), app.patch("a", title="IA"))[1]),
        Tool("deck_send", "Send the deck by mail.", None, w, lambda ctx, a: (app.sent.append(a["to"]), {"id": "m1"})[1],
             undo=lambda ctx, record: app.sent.pop()),
        Tool("deck_print", "Print the deck.", None, w, lambda ctx, a: (app.sent.append("printer"), {})[1]),
    ]


@pytest.fixture
def app(tmp_path):
    return App(tmp_path)


def make(app, tmp_path):
    events = []
    p = fp.Proposals(tmp_path / "data", app="demo", ctx=lambda: app, sandbox=lambda a: a.db.tx(), emit=lambda t, d: events.append((t, d)))
    p.events = events
    p.kind("deck", load=lambda ctx, i: ctx.load(i), apply=lambda ctx, ref, v: ctx.apply(ref, v),
           label=lambda doc, path: "Título" if path == "title" else "")
    listed = tools(app)
    p.tools(listed, call=lambda ctx, n, a: call_tool(listed, ctx, n, a, cap=False), covers={"decks", "slides"},
            rehearse={"slide_update", "slide_add", "slide_delete", "slides_order", "deck_get", "audit_add", "ask_model"})
    return p


@pytest.fixture
def p(app, tmp_path):
    made = make(app, tmp_path)
    yield made
    made.close()


URI = "hoard://demo/deck/d1"


def opened(p, *changes, **more):
    return p.open(URI, "Déjala en ocho minutos", changes=list(changes) or None, **more)


def state(p, pid):
    return {c["n"]: c["status"] for c in p.get(pid)["changes"]}


def ids(app):
    return [s["id"] for s in app.slides("d1")]


# ------------------------------------------------------------------------------------------------ text

@pytest.mark.parametrize("text", ["", "Una. Dos. Tres", "Línea\nOtra\n\nY 12.5 más.  Fin", "\n\n¿Sí? «No.» Vale…\n", "sin punto"])
def test_sentences_lose_nothing(text):
    assert "".join(fp.sentences(text)) == text


def test_text_steps_are_one_per_sentence():
    after = NOTES.replace("12 %", "9 %").replace("Falta cerrar el dato de Lisboa. ", "").replace("en marzo", "en abril")
    steps = fp.text_steps(NOTES, after)
    assert [NOTES[s:e] for s, e, _t in steps] == ["Las ventas suben un 12 % en el trimestre.", "Falta cerrar el dato de Lisboa. ",
                                                 "La siguiente revisión es en marzo."]
    assert fp._splice(NOTES, [((s, e), t) for s, e, t in steps])[0] == after


def test_anchor_survives_edits_around_it_and_not_inside():
    at = NOTES.index("Falta cerrar")
    anchor = fp.make_anchor(NOTES, at, at + len("Falta cerrar el dato de Lisboa."))
    moved = "Un párrafo nuevo al principio.\n" + NOTES.replace("El margen se mantiene en el 31 %.", "El margen sube.")
    spot, why = fp.locate(moved, anchor)
    assert why is None and moved[slice(*spot)] == "Falta cerrar el dato de Lisboa."
    assert fp.locate(NOTES.replace("Lisboa", "Oporto"), anchor) == (None, "changed")


def test_repeated_passages_need_their_context():
    text = "un 5 %. Primero va el norte, un 5 %. Después va el sur, un 5 %. Al final va el centro."
    at = text.index("un 5 %. Después")
    anchor = fp.make_anchor(text, at, at + 6)
    spot, _ = fp.locate("Antes. " + text, anchor)
    assert spot[0] == at + 7
    assert fp.locate("Ayer costaba un 5 % y ya no.", anchor) == (None, "changed")      # the same words somewhere else
    twice = {"quote": "hola", "prefix": "", "suffix": "", "start": 99}
    assert fp.locate("hola hola", twice) == (None, "ambiguous")


def test_diff_reads_items_by_id():
    a = {"title": "A", "slides": [{"id": 1, "t": "x"}, {"id": 2, "t": "y"}, {"id": 3, "t": "z"}], "tags": ["a"]}
    b = {"title": "A", "slides": [{"id": 3, "t": "z"}, {"id": 1, "t": "x2"}, {"id": 9, "t": "n"}], "tags": ["a", "b"]}
    steps = {(s["op"], fp.join_path(s["parts"])): s for s in fp.diff(a, b)}
    assert set(steps) == {("delete", "slides/2"), ("insert", "slides/9"), ("set", "slides/3/@after"), ("set", "slides/1/t"), ("set", "tags")} \
        or ("set", "slides/1/@after") in steps
    assert steps[("insert", "slides/9")]["position"] == {"after": 1, "index": 2}


def test_place_in_edits_a_copy():
    doc = {"t": "a", "s": [{"id": 1, "x": "1"}, {"id": 2, "x": "2"}, {"id": 3, "x": "3"}]}
    assert fp.place_in(doc, ("s", "2", "x"), "dos")["s"][1] == {"id": 2, "x": "dos"} and doc["s"][1]["x"] == "2"
    assert [i["id"] for i in fp.place_in(doc, ("s", "3", fp.AFTER), None)["s"]] == [3, 1, 2]
    assert [i["id"] for i in fp.place_in(doc, ("s", "9"), {"id": 9}, 1)["s"]] == [1, 9, 2, 3]
    assert [i["id"] for i in fp.place_in(doc, ("s", "1"), fp.MISSING)["s"]] == [2, 3]
    assert fp.place_in(doc, ("t",), fp.MISSING) == {"s": doc["s"]} and fp.place_in(doc, ("n",), 1)["n"] == 1
    with pytest.raises(AppError):
        fp.place_in(doc, ("s", "8", "x"), 1)


def test_how_it_would_look(p, app):
    pid = opened(p, {"path": "title", "after": "Otro"}, {"path": "slides/a", "op": "delete"})["id"]
    assert p.within(pid, lambda ctx: (ctx.load("d1")["title"], ids(ctx))) == ("Otro", ["b", "c", "d"])
    assert app.load("d1")["title"] == "Trimestre" and ids(app) == ["a", "b", "c", "d"]


# ------------------------------------------------------------------------------------------------ deciding

def test_nothing_is_written_until_it_is_kept(p, app):
    got = opened(p, {"path": "title", "after": "Trimestre en ocho minutos", "reason": "Lo pide el encargo"},
                 {"path": "slides/b/notes", "quote": "un 12 %", "after": "un 9 %", "reason": "Cifra de la fuente"})
    assert app.load("d1")["title"] == "Trimestre" and app.writes == 0
    assert [c["label"] for c in got["changes"]] == ["Título", "slides, b, notes"]
    assert got["changes"][1]["before"] == "un 12 %"
    out = p.decide(got["id"], keep=[2], discard=[1])
    assert out["kept"] == [f"{got['id']}-2"] and out["discarded"] == [f"{got['id']}-1"]
    assert app.load("d1")["title"] == "Trimestre" and "un 9 %" in app.slides("d1")[1]["notes"]
    assert out["proposal"]["counts"] == {"total": 2, "pending": 0, "kept": 1, "discarded": 1, "stale": 0}


def test_a_long_text_becomes_one_change_per_sentence_and_is_written_once(p, app):
    after = NOTES.replace("12 %", "9 %").replace("Falta cerrar el dato de Lisboa. ", "").replace("en marzo", "en abril")
    pid = opened(p, {"path": "slides/b/notes", "after": after})["id"]
    assert len(p.get(pid)["changes"]) == 3
    p.decide(pid, keep=[1, 3], discard=[2])
    assert app.slides("d1")[1]["notes"] == NOTES.replace("12 %", "9 %").replace("en marzo", "en abril")
    assert app.writes == 1


def test_stale_when_the_person_edited_it_and_back_when_it_fits_again(p, app):
    pid = opened(p, {"path": "slides/c/title", "after": "El margen aguanta"}, {"path": "slides/a/title", "after": "Inicio"})["id"]
    app.patch("c", title="Margen bruto")
    got = p.get(pid)
    assert state(p, pid) == {1: "stale", 2: "pending"}
    assert got["changes"][0]["stale_reason"] == "changed" and got["changes"][0]["current"] == "Margen bruto"
    out = p.decide(pid, keep=[1])
    assert out["stale"][0]["stale_reason"] == "changed" and app.slides("d1")[2]["title"] == "Margen bruto"
    app.patch("c", title="Margen")
    assert state(p, pid)[1] == "pending"
    app.patch("c", title="El margen aguanta")
    assert p.get(pid)["changes"][0]["stale_reason"] == "already"
    app.delete("c")
    assert p.get(pid)["changes"][0]["stale_reason"] == "gone"


def test_editing_elsewhere_in_the_text_does_not_matter(p, app):
    pid = opened(p, {"path": "slides/b/notes", "quote": "Falta cerrar el dato de Lisboa.", "after": "Lisboa ya está cerrada."})["id"]
    app.patch("b", notes="Buenos días. " + NOTES.replace("31 %", "33 %"))
    p.decide(pid, keep="all")
    assert app.slides("d1")[1]["notes"] == "Buenos días. " + NOTES.replace("31 %", "33 %").replace("Falta cerrar el dato de Lisboa.", "Lisboa ya está cerrada.")


def test_undo_the_last_decision_one_change_or_none_if_edited(p, app):
    pid = opened(p, {"path": "title", "after": "Uno"}, {"path": "slides/a/title", "after": "Dos"},
                 {"path": "slides/b/notes", "quote": "un 12 %", "after": "un 9 %"}, {"path": "slides/b/notes", "quote": "31 %", "after": "33 %"})["id"]
    p.ready(pid)
    p.decide(pid, keep=[1, 2])
    p.decide(pid, keep=[3, 4])
    p.undo(pid, [3])                                                    # one passage of a text with two
    assert "un 12 %" in app.slides("d1")[1]["notes"] and "33 %" in app.slides("d1")[1]["notes"]
    assert state(p, pid) == {1: "kept", 2: "kept", 3: "pending", 4: "kept"}
    p.decide(pid, discard=[3])
    assert p.get(pid)["status"] == "closed"
    p.undo(pid)
    assert state(p, pid)[3] == "pending" and p.get(pid)["status"] == "ready"
    app.patch("a", title="Mío")
    with pytest.raises(AppError) as error:
        p.undo(pid, [2])
    assert error.value.code == "conflict" and app.slides("d1")[0]["title"] == "Mío"


def test_new_deleted_and_moved_items(p, app):
    pid = opened(p, {"path": "slides/x", "after": {"title": "Nueva"}, "position": {"after": "a"}, "ref": "nueva"},
                 {"path": "slides/c", "op": "delete"}, {"path": "slides/d/@after", "after": "a"})["id"]
    p.decide(pid, keep="all")
    assert ids(app) == ["a", "d", "x", "b"]
    p.undo(pid, [2])
    assert set(ids(app)) == {"a", "b", "c", "d", "x"} and app.slides("d1")[-1]["id"] in ("b", "c")
    p.undo(pid, [1])
    assert "x" not in ids(app)
    p.undo(pid, [3])
    assert ids(app)[-1] == "d"


def test_dependencies_go_together(p, app):
    pid = opened(p, {"path": "slides/x", "after": {"title": "Nueva"}, "ref": "n"}, {"path": "title", "after": "T", "depends_on": ["n"]},
                 {"path": "slides/a/title", "after": "Sola"})["id"]
    out = p.decide(pid, discard=[1])
    assert out["also_discarded"] == [f"{pid}-2"]
    p.undo(pid)
    assert set(state(p, pid).values()) == {"pending"}
    out = p.decide(pid, keep=[2])
    assert out["also_kept"] == [f"{pid}-1"] and app.load("d1")["title"] == "T"
    out = p.undo(pid, [1])                                              # what rests on it comes back too
    assert out["also_undone"] == [f"{pid}-2"] and app.load("d1")["title"] == "Trimestre" and "x" not in ids(app)
    p.decide(pid, keep=[2], discard=[3])
    assert sorted(p.undo(pid, "all")["undone"]) == [f"{pid}-1", f"{pid}-2", f"{pid}-3"] and set(state(p, pid).values()) == {"pending"}


def test_a_value_that_names_a_new_item_needs_it(p, app):
    pid = opened(p, {"path": "slides/01KDTEMA", "after": {"title": "Tema"}}, {"path": "slides/01KDPREG", "after": {"title": "Pregunta", "notes": "01KDTEMA"}},
                 {"path": "slides/a/notes", "after": "01KDTEMA"}, {"path": "title", "after": "Sin relación"})["id"]
    assert [c["depends_on"] for c in p.get(pid)["changes"]] == [[], [f"{pid}-1"], [f"{pid}-1"], []]
    assert p.decide(pid, keep=[2])["also_kept"] == [f"{pid}-1"] and {"01KDTEMA", "01KDPREG"} <= set(ids(app))


def test_the_app_can_give_a_new_item_its_own_id(tmp_path):
    app = App(tmp_path, new_ids=True)
    p = make(app, tmp_path)
    pid = opened(p, {"path": "slides/x", "after": {"title": "Nueva"}}, {"path": "slides/a/@after", "after": "x", "depends_on": [1]})["id"]
    out = p.decide(pid, keep="all")
    assert not out["failed"] and not out["stale"] and ids(app) == ["b", "c", "d", "n1", "a"]
    p.undo(pid, [1])
    assert "n1" not in ids(app)


def test_what_the_app_refuses_does_not_stop_the_rest(p, app):
    pid = opened(p, {"path": "slides/a/title", "after": ""}, {"path": "title", "after": "Bien"})["id"]
    out = p.decide(pid, keep="all")
    assert out["failed"][0]["error"] == "A slide needs a title." and app.load("d1")["title"] == "Bien"
    assert state(p, pid) == {1: "pending", 2: "kept"}


def test_a_place_the_app_does_not_keep_is_not_said_to_be_kept(tmp_path):
    store = {"title": "Viaje", "notes": "Llevar mapa", "tags": ["mar"], "rating": 3, "days": [{"id": "1", "title": "Lunes"}]}
    kept = {"title": lambda v: str(v or "").strip() or None, "notes": lambda v: v, "tags": lambda v: v or [], "done": lambda v: v or None}

    def apply(_ctx, ref, value):
        if ref.path in kept:
            store[ref.path] = kept[ref.path](None if value is fp.MISSING else value)       # everything else is taken and forgotten

    p = fp.Proposals(tmp_path, app="demo", ctx=lambda: None)
    p.kind("trip", load=lambda _c, _i: json.loads(json.dumps(store)), apply=apply)
    uri = "hoard://demo/trip/1"

    def keep(*changes):
        out = p.decide(p.open(uri, "Prueba", changes=list(changes))["id"], keep="all")
        return len(out["kept"]), [f["code"] for f in out["failed"]]

    pid = p.open(uri, "Alárgalo", changes=[{"path": "end_date", "after": "2027-03-06", "label": "Fin"}, {"path": "title", "after": "  Viaje al norte "}])["id"]
    out = p.decide(pid, keep="all")
    assert [f["code"] for f in out["failed"]] == ["not_kept"] and "Fin" in out["failed"][0]["error"]
    assert store["title"] == "Viaje al norte" and "end_date" not in store and state(p, pid) == {1: "pending", 2: "kept"}
    assert keep({"path": "rating", "after": 5}) == (0, ["not_kept"])                                       # what was there still is
    assert keep({"path": "rating", "op": "delete"}) == (0, ["not_kept"])
    assert keep({"path": "days/2", "op": "insert", "after": {"id": "2", "title": "Martes"}}) == (0, ["not_kept"])
    assert keep({"path": "notes", "quote": "mapa", "after": "brújula"}) == (1, []) and store["notes"] == "Llevar brújula"
    assert keep({"path": "notes", "after": ""}) == (1, []) and keep({"path": "tags", "after": []}) == (1, [])    # emptied, not ignored
    assert keep({"path": "done", "after": False}) == (1, []) and keep({"path": "title", "op": "delete"}) == (1, [])
    p.close()


def test_bad_changes_store_nothing(p):
    pid = opened(p)["id"]
    for bad, code in (({"path": "nada", "after": {"a": 1}}, None), ({"path": "slides/zz/title", "after": "x"}, "not_found"),
                      ({"path": "slides/b/notes", "quote": "no está", "after": "x"}, "not_found"), ({"path": "title"}, "invalid_arguments")):
        if code is None:
            continue
        with pytest.raises(AppError) as error:
            p.add(pid, [{"path": "title", "after": "Bien"}, bad])
        assert error.value.code == code and error.value.details["index"] == 1
    assert p.get(pid)["changes"] == []


def test_events_and_lists(p, app):
    pid = opened(p, {"path": "title", "after": "Uno"}, agent="faustus")["id"]
    p.ready(pid, "Cambio el título")
    assert p.events[0][0] == "proposal.ready" and p.events[0][1]["pending"] == 1
    assert p.list()["counts"] == {"proposals": 1, "pending": 1} and p.list(uri=URI)["proposals"][0]["summary"] == "Cambio el título"
    p.decide(pid, keep="all")
    assert [t for t, _d in p.events] == ["proposal.ready", "proposal.changed", "proposal.closed"]
    assert p.list()["proposals"] == [] and p.list(status="closed")["proposals"][0]["counts"]["kept"] == 1


def test_a_forgotten_proposal_is_shown(p):
    pid = opened(p, {"path": "title", "after": "Uno"})["id"]
    now = p.clock()
    p.clock = lambda: now + fp.IDLE_READY_S + 1
    assert p.list()["proposals"][0]["status"] == "ready" and p.events[0][1]["proposal"] == pid


# ------------------------------------------------------------------------------------------------ rehearsal

def run(p, name, arguments, **more):
    work = p.plan(name, dict(arguments), write=name != "deck_get", agent="faustus", session="s1", **more)
    return None if work is None else work()


def test_a_normal_call_becomes_changes_and_nothing_is_written(p, app):
    opened(p, session="s1")
    out = run(p, "slide_update", {"slide_id": "b", "title": "Ventas del trimestre", "notes": NOTES.replace("12 %", "9 %")}, reason="Cifras al día")
    assert out["slide_id"] == "b" and out["proposal"]["applied"] is False and out["proposal"]["changes"] == [1, 2]
    assert app.slides("d1")[1]["title"] == "Ventas" and app.db.one("SELECT revision FROM slides WHERE id = 'b'")["revision"] == 1
    got = p.get(out["proposal"]["id"])
    assert {c["path"] for c in got["changes"]} == {"slides/b/title", "slides/b/notes"} and got["changes"][0]["reason"] == "Cifras al día"
    p.decide(got["id"], keep="all")
    assert app.slides("d1")[1]["title"] == "Ventas del trimestre"


def test_the_agent_sees_its_own_branch(p, app):
    pid = opened(p, session="s1")["id"]
    made = run(p, "slide_add", {"deck_id": "d1", "title": "Riesgos", "after": "b", "id": "r"})["slide_id"]
    run(p, "slide_update", {"slide_id": made, "title": "Riesgos y plazos"})
    run(p, "slide_update", {"slide_id": "a", "title": "Uno"})
    run(p, "slide_update", {"slide_id": "a", "title": "Dos"})
    seen = run(p, "deck_get", {"deck_id": "d1"})
    assert [s["title"] for s in seen["slides"]] == ["Dos", "Ventas", "Riesgos y plazos", "Margen", "Cierre"]
    assert ids(app) == ["a", "b", "c", "d"]
    changes = p.get(pid)["changes"]
    assert [(c["op"], c["path"], c["before"]) for c in changes] == [("insert", "slides/r", None), ("set", "slides/a/title", "Portada")]
    assert changes[0]["after"]["title"] == "Riesgos y plazos" and changes[1]["after"] == "Dos"
    run(p, "slide_update", {"slide_id": "a", "title": "Portada"})          # back to how it was
    run(p, "slide_delete", {"slide_id": made})
    assert p.get(pid)["changes"] == []


def test_an_order_kept_after_a_delete_is_undone_with_it(p, app):
    pid = opened(p, {"path": "slides/c", "op": "delete"}, {"path": "slides/d/@after", "after": "a"})["id"]
    p.decide(pid, keep="all")
    assert ids(app) == ["a", "d", "b"]
    out = p.undo(pid, "all")                                            # it followed the one that was taken out
    assert len(out["undone"]) == 2 and not out["conflicts"] and ids(app) == ["a", "b", "c", "d"]


@pytest.mark.parametrize("new_ids", [False, True])
def test_a_list_comes_back_in_its_order(tmp_path, new_ids):
    rng = random.Random(7)
    for turn in range(16):
        app = App(tmp_path / str(turn))
        for sid in "efgh":
            app.add("d1", {"id": sid, "title": sid.upper()}, ids(app)[-1])
        app.new_ids = new_ids
        p = make(app, tmp_path / str(turn))
        was = [s["title"] for s in app.slides("d1")]
        pid = opened(p, session="s1")["id"]
        order = rng.sample("abcdefgh", 8) if turn % 2 else list("abcdefgh")
        run(p, "slides_order", {"deck_id": "d1", "order": order})
        for sid in rng.sample("abcdefgh", rng.randint(2, 5)):
            run(p, "slide_delete", {"slide_id": sid})
        changes = [c["id"] for c in p.get(pid)["changes"]]
        rng.shuffle(changes)
        half = len(changes) // 2 if turn % 4 > 1 else 0                 # kept at once, or in two goes
        for some in filter(None, (changes[:half], changes[half:])):
            p.decide(pid, keep=some)
        kept = [s["title"] for s in app.slides("d1")]
        if turn % 3 and half:
            p.undo(pid), p.undo(pid)
        else:
            p.undo(pid, "all")
        assert [s["title"] for s in app.slides("d1")] == was, (turn, order, kept)
        if not half:                                                    # and it still says the same
            p.decide(pid, keep="all")
            assert [s["title"] for s in app.slides("d1")] == kept, (turn, order)
        p.close()


def test_a_list_is_kept_as_it_was_left_in_the_proposal(tmp_path):
    rng = random.Random(3)
    for turn in range(20):
        app, plain = App(tmp_path / f"a{turn}"), App(tmp_path / f"b{turn}")
        for one in (app, plain):
            for sid in "efg":
                one.add("d1", {"id": sid, "title": sid.upper()}, ids(one)[-1])
        p = make(app, tmp_path / f"a{turn}")
        pid = opened(p, session="s1")["id"]
        for k in range(1 + turn % 6):
            now, what = ids(plain), rng.choice(("order", "order", "delete", "add"))
            if what == "order":
                order = rng.sample(now, len(now))
                plain.order("d1", order)
                run(p, "slides_order", {"deck_id": "d1", "order": order})
            elif what == "delete" and len(now) > 2:
                sid = rng.choice(now)
                plain.delete(sid)
                run(p, "slide_delete", {"slide_id": sid})
            else:
                item = {"id": f"k{k}", "title": f"K{k}", "after": rng.choice(now)}
                plain.add("d1", item, item["after"])
                run(p, "slide_add", {"deck_id": "d1", **item})
        assert [s["id"] for s in run(p, "deck_get", {"deck_id": "d1"})["slides"]] == ids(plain), turn
        p.decide(pid, keep="all")
        assert ids(app) == ids(plain), turn
        p.undo(pid, "all")
        assert ids(app) == list("abcdefg"), turn
        p.close()


def test_moves_written_one_by_one_leave_the_list_as_they_say(tmp_path):
    rng = random.Random(5)
    for turn in range(16):
        app, plain = App(tmp_path / f"a{turn}"), App(tmp_path / f"b{turn}")
        p = make(app, tmp_path / f"a{turn}")
        pid = opened(p, {"path": "title", "after": "T"})["id"]
        for _go in range(1 + turn % 3):                             # the second go builds on what the first one left
            order = rng.sample("abcd", 4) if turn else list("cdab")
            plain.order("d1", order)
            p.add(pid, [{"path": f"slides/{sid}/@after", "after": order[at - 1] if at else None, "reason": f"va {at}"} for at, sid in enumerate(order)])
        p.decide(pid, keep="all")
        assert ids(app) == ids(plain), turn
        p.undo(pid, "all")
        assert ids(app) == list("abcd"), turn
        p.close()


def test_one_of_two_neighbours_taken_out_comes_back_in_its_place(p, app):
    pid = opened(p, {"path": "slides/b", "op": "delete"}, {"path": "slides/c", "op": "delete"})["id"]
    p.decide(pid, keep="all")
    first, second = [c["id"] for c in p.get(pid)["changes"]]
    p.undo(pid, [second])
    assert ids(app) == ["a", "c", "d"]
    p.undo(pid, [first])
    assert ids(app) == ["a", "b", "c", "d"]


def test_order_and_delete_through_tools(p, app):
    pid = opened(p, session="s1")["id"]
    run(p, "slides_order", {"deck_id": "d1", "order": ["d", "a", "b", "c"]})
    run(p, "slide_update", {"slide_id": "c", "title": "Fuera"})
    run(p, "slide_delete", {"slide_id": "c"})
    assert [(c["op"], c["path"]) for c in p.get(pid)["changes"]] == [("set", "slides/d/@after"), ("delete", "slides/c")]
    p.decide(pid, keep="all")
    assert ids(app) == ["d", "a", "b"]
    p.undo(pid)
    assert ids(app) == ["a", "b", "c", "d"] and app.slides("d1")[2]["title"] == "Margen"


def test_a_call_that_could_never_run_is_refused_when_it_is_proposed(p, app):
    from pydantic import BaseModel, ValidationError

    class Send(BaseModel):
        deck_id: str
        to: str

    listed = [*(t for t in tools(app) if t.name != "deck_send"), Tool("deck_send", "Send the deck.", Send, ann(), lambda ctx, a: {"id": "m1"})]
    p.tools(listed, call=lambda ctx, name, args: call_tool(listed, ctx, name, args, cap=False),
            says=lambda name, args: f"Enviar a {args['to']}" if name == "deck_send" else "")
    with pytest.raises(ValidationError):
        p.plan("deck_send", {"deck_id": "d1"}, write=True, mode="propose")()
    assert p.list(status="all")["proposals"] == []
    out = p.plan("deck_send", {"deck_id": "d1", "to": "a@example.com"}, write=True, mode="propose")()
    assert out["proposed"] is True and p.get(out["proposal"]["id"])["changes"][0]["label"] == "Enviar a a@example.com"


@pytest.mark.parametrize("tool", ["audit_add", "ask_model"])
def test_a_tool_that_reaches_outside_is_stored_whole(p, app, tool):
    pid = opened(p, session="s1")["id"]
    out = run(p, tool, {"deck_id": "d1"})
    assert out["proposed"] is True and app.slides("d1")[0]["title"] == "Portada"
    assert app.db.scalar("SELECT COUNT(*) FROM audit") == 0
    assert [(c["op"], c["tool"]) for c in p.get(pid)["changes"]] == [("call", tool)]


def test_a_stored_call_runs_when_kept_and_is_undone_with_its_own_hook(p, app):
    pid = opened(p, session="s1")["id"]
    run(p, "deck_send", {"deck_id": "d1", "to": "ana"}, reason="Para Ana")
    run(p, "deck_print", {"deck_id": "d1"})
    assert app.sent == [] and p.get(pid)["changes"][0]["label"] == "Send the deck by mail."
    p.decide(pid, keep="all")
    assert app.sent == ["ana", "printer"]
    out = p.undo(pid)
    assert out["conflicts"][0]["code"] == "unsupported" and app.sent == ["ana"]        # the printer cannot; the mail hook took the last
    assert state(p, pid) == {1: "pending", 2: "kept"}


def test_which_calls_are_proposals(p, app):
    assert p.plan("slide_update", {"slide_id": "a"}, write=True, session="s1") is None
    out = run(p, "slide_add", {"deck_id": "d1", "title": "N"}, mode="propose", reason="Falta una de riesgos")
    first = out["proposal"]["id"]
    assert p.get(first)["request"] == "Falta una de riesgos"
    assert run(p, "slide_update", {"slide_id": "a", "title": "Z", "_mode": "propose"})["proposal"]["id"] == first
    assert p.plan("slide_update", {"slide_id": "a", "_mode": "apply"}, write=True, session="s1") is None
    p.ready(first)
    assert p.plan("slide_update", {"slide_id": "a"}, write=True, session="s1") is None
    assert run(p, "slide_update", {"slide_id": "b", "title": "Y", "_proposal": first})["proposal"]["id"] == first


def test_a_proposal_nobody_explained_never_shows_the_name_of_a_tool(p, app):
    p.kind("deck", load=lambda ctx, i: ctx.load(i), apply=lambda ctx, ref, v: ctx.apply(ref, v),
           label=lambda doc, path: {"a": "Portada", "b": "Ventas", "c": "Margen", "d": "Cierre"}.get(path.split("/")[1], path))
    pid = run(p, "slide_update", {"deck_id": "d1", "slide_id": "a", "title": "Uno"}, mode="propose")["proposal"]["id"]
    assert p.get(pid)["request"] == "Portada"                                          # what changes, while nobody says why
    for slide in "bcd":
        run(p, "slide_update", {"slide_id": slide, "title": "Otro", "_proposal": pid})
    assert p.get(pid)["request"] == "Portada, Ventas, Margen (+1)"
    p.withdraw(pid)
    listed = tools(app)
    p.tools(listed, call=lambda ctx, n, a: call_tool(listed, ctx, n, a, cap=False), rehearse={"slide_update"},
            says=lambda name, a: f"Cambiar el título por «{a['title']}»" if name == "slide_update" else "")
    out = p.plan("slide_update", {"deck_id": "d1", "slide_id": "a", "title": "Dos"}, write=True, mode="propose", session="s2")()
    assert p.get(out["proposal"]["id"])["request"] == "Cambiar el título por «Dos»"     # or the words the app has for that call
    out = p.plan("slide_update", {"deck_id": "d1", "slide_id": "a", "title": "Tres"}, write=True, mode="propose", session="s3", reason="Más corto")()
    assert p.get(out["proposal"]["id"])["request"] == "Más corto"


def test_an_app_may_say_what_a_call_means(p, app):
    p.tools(tools(app), call=lambda ctx, n, a: None, propose=lambda ctx, name, a: {
        "uri": URI, "changes": [{"path": f"slides/{a['slide_id']}/title", "after": a["title"]}]} if name == "slide_update" else None)
    out = run(p, "slide_update", {"slide_id": "a", "title": "Inicio"}, reason="Más corto", mode="propose")
    assert out["proposal"]["changes"] == [1] and out["proposed"] is True
    assert run(p, "deck_print", {"deck_id": "d1"})["proposal"]["changes"] == [2]
    assert [(c["op"], c["reason"]) for c in p.get(out["proposal"]["id"])["changes"]] == [("set", "Más corto"), ("call", "")]


def test_a_call_that_makes_something_new_opens_a_proposal_about_it(p, app):
    def deck(ctx, a):
        app.seq += 1
        ident = a.get("id") or f"nueva{app.seq}"
        app.db.insert("decks", {"id": ident, "title": a["title"]})
        return {"deck_id": ident}

    def apply(ctx, ref, value):
        if ref.parts:
            return ctx.apply(ref, value)
        if value is fp.MISSING:
            app.db.execute("DELETE FROM decks WHERE id = ?", (ref.id,))
            return None
        return deck(ctx, {"title": value["title"], "id": ref.id if keep_ids else None})["deck_id"]

    p.kind("deck", load=lambda ctx, i: ctx.load(i), apply=apply, whole=True)
    listed = [*tools(app), Tool("deck_new", "New deck.", None, ann(), deck)]
    p.tools(listed, call=lambda ctx, n, a: call_tool(listed, ctx, n, a, cap=False), rehearse={"deck_new", "slide_add"})
    for keep_ids in (True, False):
        out = run(p, "deck_new", {"title": "Otoño"}, mode="propose", reason="Falta la de otoño")
        run(p, "slide_add", {"deck_id": out["deck_id"], "title": "Portada"}) if keep_ids else None
        got = p.get(out["proposal"]["id"])
        assert got["title"] == "Otoño" and got["uri"] == f"hoard://demo/deck/{out['deck_id']}" and got["request"] == "Falta la de otoño"
        assert [(c["op"], c["path"], c["label"]) for c in got["changes"]] == [("insert", "", "Otoño")]
        assert not app.db.query("SELECT 1 FROM decks WHERE title = 'Otoño'")
        p.ready(got["id"])
        assert p.decide(got["id"], keep="all")["kept"], keep_ids
        made = p.get(got["id"])["uri"].rsplit("/", 1)[1]
        assert app.load(made)["title"] == "Otoño" and (made == out["deck_id"]) is keep_ids
        if not keep_ids:
            p.undo(got["id"])
            assert app.load(made) is None
        else:
            app.db.execute("DELETE FROM decks WHERE id = ?", (made,))
    with pytest.raises(AppError) as error:
        run(p, "deck_print", {}, mode="propose")
    assert error.value.code == "invalid_arguments" and app.sent == []


def test_a_failing_tool_leaves_no_trace(p, app):
    pid = opened(p, session="s1")["id"]
    with pytest.raises(AppError):
        run(p, "slide_update", {"slide_id": "a", "title": ""})
    assert p.get(pid)["changes"] == [] and not app.db.in_transaction


def test_blobs_and_common_tools(p, tmp_path):
    value = p.add_blob(b"hola", name="a.txt", mime="text/plain")
    assert p.blob_path(value).read_bytes() == b"hola" and value["bytes"] == 4
    assert {t["name"] for t in p.catalog()} == set(fp.COMMON_TOOLS) and all(t["x-common"] == "proposals" for t in p.catalog())
    out = p.call_tool("proposal_open", {"uri": URI, "request": "x"}, agent="codex", session="z")
    pid = out["id"]
    p.call_tool("proposal_add", {"proposal": pid, "changes": [{"path": "title", "after": "Uno"}]})
    p.call_tool("proposal_ready", {"proposal": pid})
    assert p.call_tool("proposal_decide", {"proposal": pid, "keep": "all"}, agent="codex")["proposal"]["status"] == "closed"
    assert p.call_tool("proposal_get", {"proposal": pid})["changes"][0]["decided_by"] == "codex"
    json.dumps(p.call_tool("proposal_undo", {"proposal": pid}))


# ------------------------------------------------------------------------------------------------ over HTTP

TOKEN = "t" * 40


@pytest.fixture
def web(p, app, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from hoard_link.agentkit import make_agent_router, tool_catalog

    listed = tools(app)
    api = FastAPI()
    api.include_router(make_agent_router(
        tools_fn=lambda: tool_catalog(listed), call_fn=lambda name, args: call_tool(listed, app, name, args), token_fn=lambda: TOKEN,
        instructions="Demo.", app_name="demo", reasons=True, data_dir=tmp_path / "data", tools=listed, ctx_fn=lambda: app, skills=False,
        proposals=p))
    api.add_route("/{rest:path}", lambda request: None)
    fp.install_fastapi(api, p)
    return TestClient(api, headers={"Authorization": f"Bearer {TOKEN}", "X-Agent-Id": "faustus", "X-Agent-Session": "s1"})


def test_the_whole_contract_over_http(web, app):
    catalogue = web.get("/api/agent/tools").json()
    common = [t for t in catalogue["tools"] if t.get("x-common") == "proposals"]
    assert len(common) == 8 and "proposal_open" in catalogue["instructions"]

    def call(name, **arguments):
        extra = arguments.pop("extra", {})
        return web.post("/api/agent/call", json={"name": name, "arguments": arguments, "reason": "Lo pide el encargo"}, headers=extra)

    pid = call("proposal_open", uri=URI, request="Ocho minutos").json()["id"]
    out = call("slide_update", slide_id="a", title="Inicio").json()
    assert out["proposal"] == {"id": pid, "changes": [1], "pending": 1, "applied": False} and app.slides("d1")[0]["title"] == "Portada"
    assert call("deck_get", deck_id="d1").json()["slides"][0]["title"] == "Inicio"
    assert web.get("/api/agent/journal").json()["entries"] == []                      # nothing was written
    call("proposal_ready", proposal=pid, summary="Cambio la portada")
    assert call("slide_update", slide_id="c", title="Directo").json() == {"slide_id": "c"} and app.slides("d1")[2]["title"] == "Directo"

    listed = web.get("/api/family/proposals", params={"uri": URI}).json()
    assert listed["proposals"][0]["status"] == "ready" and listed["counts"]["pending"] == 1
    got = web.get(f"/api/family/proposals/{pid}").json()
    assert got["changes"][0]["after"] == "Inicio" and "applied" not in got["changes"][0]
    assert web.post(f"/api/family/proposals/{pid}/decide", json={"keep": [1]}).json()["kept"] == [f"{pid}-1"]
    assert app.slides("d1")[0]["title"] == "Inicio"
    assert web.post(f"/api/family/proposals/{pid}/undo", json={}).json()["undone"] == [f"{pid}-1"]
    assert web.post(f"/api/family/proposals/{pid}/nada", json={}).status_code == 404
    assert web.get("/api/family/proposals/zz").json()["code"] == "not_found"
    assert "hoard-proposal" in web.get("/api/family/proposals.js").text
    was = web.get("/api/family/proposals/document", params={"whole": 1, "uri": URI}).json()["document"]
    assert was["title"] == "Trimestre" and web.get("/api/family/proposals/document", params={"whole": 1, "uri": "hoard://demo/deck/no"}).status_code == 404
    app.db.execute("UPDATE decks SET title = 'Otro'")
    back = web.post("/api/family/proposals/document", json={"uri": URI, "document": was, "request": "Volver"}).json()
    assert back["proposal"]["status"] == "ready" and back["proposal"]["counts"]["pending"] == 1
    web.post(f"/api/family/proposals/{back['proposal']['id']}/decide", json={"keep": "all"})
    assert app.load("d1")["title"] == "Trimestre"
    assert web.get("/api/family/proposals/blob/" + "0" * 64).status_code == 404
    direct = web.post("/api/family/proposals", json={"uri": URI, "request": "A mano", "changes": [{"path": "title", "after": "T"}]}).json()
    assert direct["counts"]["pending"] == 1

    out = call("slide_update", deck_id="d1", slide_id="d", title="Fin", extra={"X-Hoard-Mode": "propose", "X-Agent-Session": "s2"}).json()
    assert out["proposal"]["applied"] is False and app.slides("d1")[3]["title"] == "Cierre"


def test_an_app_without_proposals_does_not_apply_the_call(app):
    pytest.importorskip("fastapi")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from hoard_link.agentkit import make_agent_router, tool_catalog

    listed = tools(app)
    api = FastAPI()
    api.include_router(make_agent_router(tools_fn=lambda: tool_catalog(listed), call_fn=lambda n, a: call_tool(listed, app, n, a),
                                         token_fn=lambda: TOKEN, instructions="", app_name="demo", skills=False))
    client = TestClient(api, headers={"Authorization": f"Bearer {TOKEN}"})
    out = client.post("/api/agent/call", json={"name": "slide_update", "arguments": {"slide_id": "a", "title": "X", "_mode": "propose"}})
    assert out.status_code == 409 and out.json()["code"] == "proposals_unsupported" and app.slides("d1")[0]["title"] == "Portada"


def test_the_older_way_of_wiring_an_app_works_the_same(p, app, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from pydantic import BaseModel

    api = FastAPI()

    class Title(BaseModel):
        slide_id: str
        title: str
        deck_id: str = "d1"

    class Deck(BaseModel):
        deck_id: str

    def takes(model):                      # these classes live inside the test: say them, not their names
        return lambda fn: (fn.__annotations__.update(body=model), fn)[1]

    @api.post("/api/agent/slide_update")
    @takes(Title)
    def slide_update(body: Title):
        """Edit a slide."""
        app.patch(body.slide_id, title=body.title)
        return {"slide_id": body.slide_id}

    @api.post("/api/agent/deck_get")
    @takes(Deck)
    def deck_get(body: Deck):
        """Read a deck."""
        return app.load(body.deck_id)

    @api.post("/api/agent/deck_send")
    @takes(Deck)
    async def deck_send(body: Deck):
        """Send the deck."""
        app.sent.append(body.deck_id)
        return {"ok": True}

    p._listed, p._call = {}, None
    p.tools(rehearse={"slide_update", "deck_get", "deck_send"})
    family.install_fastapi(api, "demo", str(tmp_path / "data"), proposals=p)
    fp.install_fastapi(api, p)
    client = TestClient(api, headers={"Authorization": "Bearer " + (tmp_path / "data" / "mcp-token").read_text(), "X-Agent-Session": "s1"})
    try:
        def call(name, _headers=None, **arguments):
            return client.post("/api/agent/call", json={"name": name, "arguments": arguments, "reason": "Porque sí"}, headers=_headers or {})

        assert len([t for t in client.get("/api/agent/tools").json()["tools"] if t.get("x-common")]) == 8
        pid = call("proposal_open", uri=URI, request="Ocho minutos").json()["id"]
        assert call("slide_update", slide_id="a", title="Inicio").json()["proposal"]["applied"] is False
        assert call("deck_get", deck_id="d1").json()["slides"][0]["title"] == "Inicio" and app.slides("d1")[0]["title"] == "Portada"
        assert call("deck_send", deck_id="d1").json()["proposed"] is True and app.sent == []
        assert [c["op"] for c in p.get(pid)["changes"]] == ["set", "call"]
        call("proposal_ready", proposal=pid)
        assert len(call("proposal_decide", proposal=pid, keep="all").json()["kept"]) == 2
        assert app.slides("d1")[0]["title"] == "Inicio" and app.sent == ["d1"]
        assert call("slide_update", slide_id="b", title="Directo").json() == {"slide_id": "b"}
        assert call("proposal_get", proposal="zz").status_code == 404
    finally:
        family.configure("", enabled=False)


# ------------------------------------------------------------------------------------------------ the browser script

def test_the_browser_script_is_the_same_everywhere():
    from hoard_link.proposals_element import PROPOSALS_JS
    from tests.commons.jsrun import JS_DIR

    assert (JS_DIR / "proposals.js").read_bytes() == PROPOSALS_JS.encode("utf-8")


def test_the_page_finds_passages_like_the_server():
    from tests.commons.jsrun import run_js

    long = NOTES.index("Falta cerrar")
    anchor = fp.make_anchor(NOTES, long, long + 31)
    point = {"quote": "", "prefix": NOTES[:20], "suffix": NOTES[20:60], "start": 20}
    texts = [NOTES, "Antes. " + NOTES, NOTES.replace("Lisboa", "Oporto"), NOTES[30:], "", "un 5 % y un 5 %", NOTES + NOTES]
    anchors = [anchor, point, {"quote": "un 5 %", "prefix": "", "suffix": "", "start": 9}, {"quote": "un 5 %", "prefix": "y ", "suffix": "", "start": 0},
               {"quote": "", "prefix": "", "suffix": "", "start": 0}]
    cases = [(t, a) for t in texts for a in anchors]
    answers = run_js("proposals.js", [{"fn": "locate", "args": [t, a]} for t, a in cases])
    for (text, a), got in zip(cases, answers):
        spot, why = fp.locate(text, a)
        assert got == ({"why": why} if spot is None else {"start": spot[0], "end": spot[1]}), (text, a)


def test_what_the_page_paints():
    from tests.commons.jsrun import run_js

    first = {"id": "1", "status": "pending", "op": "set", "anchor": fp.make_anchor("Sube un 12 % hoy.", 5, 12), "before": "un 12 %", "after": "un 9 %"}
    painted, diff = run_js("proposals.js", [{"fn": "segments", "args": ["Sube un 12 % hoy.", [first]]}, {"fn": "words", "args": ["Sube un 12 % hoy", "Sube un 9 % hoy"]}])
    assert [(p["type"], p["text"]) for p in painted] == [("same", "Sube "), ("del", "un 12 %"), ("ins", "un 9 %"), ("same", " hoy.")]
    assert [(p["type"], p["text"]) for p in diff] == [("same", "Sube un "), ("del", "12"), ("ins", "9"), ("same", " % hoy")]


# ------------------------------------------------------------------------------------------------ back to another moment

def test_toward_proposes_only_the_differences_and_keeping_them_restores_the_thing(app, p):
    before = p.document(URI)
    app.patch("b", title="Ventas del trimestre", notes=NOTES.replace("12 %", "9 %"))
    app.delete("d")
    app.add("d1", {"id": "z", "title": "Anexo"}, "a")
    made = p.toward(URI, json.loads(json.dumps(before)), "Volver a como estaba el 18/12")
    found = p.get(made["proposal"]["id"])
    assert found["status"] == "ready" and app.load("d1") != before
    assert {(c["op"], c["path"]) for c in found["changes"]} == {("set", "slides/b/title"), ("set", "slides/b/notes"), ("insert", "slides/d"), ("delete", "slides/z")}
    p.decide(made["proposal"]["id"], keep="all")
    assert p.document(URI) == before
    assert p.toward(URI, before, "Otra vez") == {"ok": True, "empty": True, "proposal": None}


class Cut(BaseException):
    """The app dies here: nothing after it runs."""


@pytest.mark.parametrize("new_ids", [False, True])
@pytest.mark.parametrize("when", ["before", "after"])
def test_a_cut_while_keeping_leaves_each_change_done_or_waiting_and_undo_works(tmp_path, when, new_ids):
    app, at = App(tmp_path, new_ids), {"cut": None, "n": 0}

    def stop(moment):
        if at["cut"] == moment:
            at["n"] -= 1
            if at["n"] < 0:
                at["cut"] = None
                raise Cut

    def write(a, ref, value):
        stop("before")
        made = a.apply(ref, value)
        stop("after")
        return made

    def start():
        p = fp.Proposals(tmp_path, app="demo", ctx=lambda: app)
        p.kind("deck", load=lambda a, i: a.load(i), apply=write)
        return p
    first, uri = app.load("d1"), "hoard://demo/deck/d1"
    todo = [{"path": "title", "after": "Año"}, {"path": "slides/b/notes", "after": NOTES.replace("12 %", "9 %").replace("Falta cerrar el dato de Lisboa. ", "")},
            {"op": "insert", "path": "slides/x", "after": {"id": "x", "title": "Nueva", "notes": ""}, "position": {"after": "b"}},
            {"path": "slides/c", "op": "delete"}, {"path": "slides/d/title", "after": "Fin"}]
    ids = lambda: [s["title"] for s in app.slides("d1")]
    for n in range(6):
        p = start()
        pid = p.open(uri, "Cinco cosas", changes=todo)["id"]
        p.ready(pid)
        at.update(cut=when, n=n)
        try:
            p.decide(pid, keep="all")
        except Cut:
            pass
        p.close()
        p = start()                                                # it starts again
        seen = {c["n"]: c["status"] for c in p.get(pid)["changes"]}
        assert set(seen.values()) <= {"kept", "pending"}, (n, seen)
        if at["cut"] is None:
            assert list(seen.values()).count("kept") == n + (when == "after") + (n + (when == "after") > 1), (n, seen)       # two passages go in one write
        at["cut"] = None
        if "pending" in seen.values():
            p.decide(pid, keep="all")
        assert p.get(pid)["status"] == "closed" and ids() == ["Portada", "Ventas", "Nueva", "Fin"] and app.load("d1")["title"] == "Año", n
        for _ in range(2):
            try:
                p.undo(pid)
            except AppError as error:
                assert error.code == "not_found"
        assert app.load("d1")["title"] == "Trimestre" and [s["title"] for s in app.load("d1")["slides"]] == [s["title"] for s in first["slides"]], n
        assert app.load("d1")["slides"][1]["notes"] == NOTES
        for row in app.db.query("SELECT id FROM slides WHERE title = 'Margen' AND id <> 'c'"):
            app.db.execute("UPDATE slides SET id = 'c' WHERE id = ?", (row["id"],))
        p.withdraw(pid)
        p.close()


def test_a_call_cut_halfway_is_not_run_again_by_itself(tmp_path):
    app = App(tmp_path)

    def start(cut):
        p = fp.Proposals(tmp_path, app="demo", ctx=lambda: app)
        p.kind("deck", load=lambda a, i: a.load(i), apply=lambda a, ref, v: a.apply(ref, v))
        listed = tools(app)

        def call(ctx, name, args):
            out = call_tool(listed, ctx, name, args, cap=False)
            if cut:
                raise Cut
            return out
        p.tools(listed, call=call)
        return p
    p = start(True)
    pid = p.open(URI, "Mándalo", session="s1")["id"]
    run(p, "deck_send", {"to": "ana"})
    p.ready(pid)
    with pytest.raises(Cut):
        p.decide(pid, keep="all")
    p.close()
    p = start(False)
    assert [(c["status"], c["stale_reason"]) for c in p.get(pid)["changes"]] == [("stale", "already")]
    p.decide(pid, keep="all")
    assert app.sent == ["ana"]
    p.decide(pid, keep=[1])                                        # said by hand, it is run again
    assert app.sent == ["ana", "ana"] and p.get(pid)["changes"][0]["status"] == "kept"
    p.close()


def test_a_cut_while_undoing_is_finished_by_undoing_again(tmp_path):
    app, cut = App(tmp_path), {"on": False}

    def write(a, ref, value):
        made = a.apply(ref, value)
        if cut["on"]:
            cut["on"] = False
            raise Cut
        return made
    first = app.load("d1")
    for change in ({"path": "title", "after": "Año"}, {"path": "slides/b/notes", "after": NOTES.replace("12 %", "9 %")}, {"path": "slides/c", "op": "delete"},
                   {"op": "insert", "path": "slides/x", "after": {"id": "x", "title": "Nueva", "notes": ""}, "position": {"after": "b"}}):
        p = fp.Proposals(tmp_path, app="demo", ctx=lambda: app)
        p.kind("deck", load=lambda a, i: a.load(i), apply=write)
        pid = p.open("hoard://demo/deck/d1", "Una", changes=[change])["id"]
        p.ready(pid)
        p.decide(pid, keep="all")
        cut["on"] = True
        with pytest.raises(Cut):
            p.undo(pid)
        assert p.undo(pid)["undone"] and app.load("d1") == first, change
        p.withdraw(pid)
        p.close()
