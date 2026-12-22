"""Undoing what agents changed: later edits, two undos in a row, an undo that is cut half way, and redoing."""

from __future__ import annotations

import json
import random
import time
from dataclasses import replace

import pytest

from hoard_link import agent_journal
from hoard_link import fam_proposals as fp
from hoard_link import fam_undo as fu
from hoard_link.agentkit import AppError, Tool, ann, call_tool, make_agent_router, tool_catalog
from hoard_link.ids import new_ulid
from hoard_link.sqlkit import Database

NOTES = ("Las ventas suben un 12 % en el trimestre. El margen se mantiene en el 31 %. Falta cerrar el dato de Lisboa. "
         "Hay que dar las gracias al equipo de campo. La siguiente revisión es en marzo.")
D1 = "01KD0000000000000000000001"
URI = f"hoard://demo/deck/{D1}"


class Cut(BaseException):
    """The computer went off."""


class App:
    """Decks with slides, and a mailbox that cannot be unsent."""

    def __init__(self, folder, new_ids=False):
        self.db = Database(folder / "app.db", migrations=[
            "CREATE TABLE decks(id TEXT PRIMARY KEY, title TEXT, theme TEXT);"
            "CREATE TABLE slides(id TEXT PRIMARY KEY, deck TEXT, position INTEGER, title TEXT, notes TEXT);"])
        self.new_ids, self.sent, self.seq, self.writes = new_ids, [], 0, 0
        self.db.insert("decks", {"id": D1, "title": "Trimestre", "theme": None})
        for i, (sid, title) in enumerate((("a", "Portada"), ("b", "Ventas"), ("c", "Margen"), ("d", "Cierre")), 1):
            self.db.insert("slides", {"id": sid, "deck": D1, "position": i, "title": title, "notes": NOTES if sid == "b" else ""})

    def slides(self, deck):
        return [dict(r) for r in self.db.query("SELECT * FROM slides WHERE deck = ? ORDER BY position", (deck,))]

    def load(self, deck):
        row = self.db.one("SELECT * FROM decks WHERE id = ?", (deck,))
        return row and {"title": row["title"], "theme": row["theme"], "slides": [{"id": s["id"], "title": s["title"], "notes": s["notes"]} for s in self.slides(deck)]}

    def patch(self, sid, **values):
        for key, value in values.items():
            if key == "title" and not value:
                raise AppError("invalid", "A slide needs a title.")
            self.db.execute(f"UPDATE slides SET {key} = ? WHERE id = ?", (value, sid))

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

    def make(self, title, ident=None, slides=()):
        ident = ident or new_ulid()
        self.db.insert("decks", {"id": ident, "title": title, "theme": None})
        last = None
        for item in slides:
            last = self.add(ident, item, last)
        return ident

    def delete(self, sid):
        self.db.execute("DELETE FROM slides WHERE id = ?", (sid,))

    def drop(self, deck):
        self.db.execute("DELETE FROM slides WHERE deck = ?", (deck,))
        self.db.execute("DELETE FROM decks WHERE id = ?", (deck,))

    def apply(self, ref, value):
        self.writes += 1
        if not ref.parts:
            return self.drop(ref.id) if value is fp.MISSING else self.make(value["title"], ref.id, value["slides"])
        if ref.parts[0] in ("title", "theme"):
            self.db.execute(f"UPDATE decks SET {ref.parts[0]} = ? WHERE id = ?", (value or None, ref.id))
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
    pick = lambda a, *keys: {k: a[k] for k in keys if k in a}  # noqa: E731
    return [
        Tool("slide_update", "Edit a slide.", None, w, lambda ctx, a: (app.patch(a["slide_id"], **pick(a, "title", "notes")), {"slide_id": a["slide_id"]})[1]),
        Tool("slide_add", "Add a slide.", None, w, lambda ctx, a: {"slide_id": app.add(a["deck_id"], a, a.get("after"))}),
        Tool("slide_delete", "Delete a slide.", None, w, lambda ctx, a: (app.delete(a["slide_id"]), {"ok": True})[1]),
        Tool("slides_order", "Order the slides.", None, w, lambda ctx, a: (app.order(a["deck_id"], a["order"]), {"ok": True})[1]),
        Tool("deck_create", "Make a deck.", None, w, lambda ctx, a: {"deck_id": app.make(a["title"])}),
        Tool("deck_delete", "Delete a deck.", None, w, lambda ctx, a: (app.drop(a["deck_id"]), {"ok": True})[1]),
        Tool("deck_open", "Open a deck: it changes nothing of it.", None, w, lambda ctx, a: {"deck_id": D1}),
        Tool("deck_get", "Read a deck.", None, r, lambda ctx, a: app.load(a["deck_id"])),
        Tool("deck_send", "Send the deck by mail.", None, ann(open_world=True), lambda ctx, a: (app.sent.append(a["to"]), {"id": "m1"})[1]),
        Tool("theme_set", "Paint the deck.", None, w, lambda ctx, a: (app.db.execute("UPDATE decks SET theme = ? WHERE id = ?", (a["theme"], a["deck_id"])), {"ok": True})[1],
             capture=lambda ctx, a: {"theme": app.load(a["deck_id"])["theme"]},
             undo=lambda ctx, record: app.db.execute("UPDATE decks SET theme = ? WHERE id = ?", (record["before"]["theme"], D1)) and {"ok": True}),
    ]


class World:
    """The app with its proposals, an agent that writes through the common call and a person who uses the app's own screen."""

    def __init__(self, folder, new_ids=False):
        self.folder, self.now = folder, time.time() - 86400
        self.app = App(folder, new_ids)
        self.start()

    def start(self):
        self.p = p = fp.Proposals(self.folder / "data", app="demo", ctx=lambda: self.app, sandbox=lambda a: a.db.tx(), emit=lambda t, d: None, clock=lambda: self.now)
        p.kind("deck", load=lambda ctx, i: ctx.load(i), apply=lambda ctx, ref, v: ctx.apply(ref, v), whole=True,
               label=lambda doc, path: "Título" if path == "title" else "")
        self.listed = tools(self.app)
        p.tools(self.listed, call=lambda ctx, n, a: call_tool(self.listed, ctx, n, a, cap=False), covers={"decks", "slides"},
                things=lambda name, a, result: [f"hoard://demo/deck/{x}" for x in ((result or {}).get("deck_id"), a.get("deck_id"), D1 if "slide_id" in a else None) if x],
                rehearse={"slide_update", "slide_add", "slide_delete", "slides_order", "deck_get", "deck_create", "deck_delete"})
        self.e = p.changes.attach(tools={t.name: t for t in self.listed}, ctx=lambda: self.app)
        self.e.clock = lambda: self.now

    def reopen(self):
        """The app starts again after dying."""
        self.p.close()
        self.start()

    def write(self, tool, agent="cursor", session="run-1", reason="porque sí", **args):
        self.now += 60
        spec = self.e.tools[tool]
        before = spec.capture(self.app, args) if spec.capture else None
        watch = self.e.begin(tool, args, session=session)
        result = call_tool(self.listed, self.app, tool, args, cap=False)
        seen = self.e.end(watch, tool, args, result)
        return self.e.append({"kind": "write", "ts": self.now, "tool": tool, "agent": agent, "session": session, "reason": reason, "ok": True,
                              "objects": agent_journal.default_objects(args, result), "undoable": spec.undo is not None, **({"before": before} if before else {}), **seen})["id"]

    def undo(self, *ids, op=None, choices=None, **select):
        self.now += 60
        return self.e.apply(op or new_ulid(), {**({"ids": list(ids)} if ids else {}), **select}, choices)

    def doc(self, uri=None):
        found = self.p.document(uri or f"hoard://{self.p.app}/deck/{D1}")
        return None if found is fp.MISSING else found

    def slide(self, sid):
        return next((s for s in self.doc()["slides"] if s["id"] == sid), None)

    def states(self):
        return {line["id"]: line["state"] for line in self.e.lines()}


@pytest.fixture
def w(tmp_path):
    made = World(tmp_path)
    yield made
    made.p.close()


# ------------------------------------------------------------------------------------------------ the record

def test_a_write_keeps_what_it_changed_and_undoing_leaves_everything_as_it_was(w):
    was = w.doc()
    one = w.write("slide_update", slide_id="b", title="Ventas del trimestre", notes=NOTES.replace("12 %", "9 %").replace("en marzo", "en abril"))
    [line] = w.e.list()["changes"]
    assert (line["id"], line["undo"], line["agent"], line["state"], line["count"]) == (one, "yes", "cursor", "active", 3)
    assert line["things"] == [{"uri": URI, "title": "Trimestre"}]
    assert {(s["path"], s["before"], s["after"]) for s in line["steps"]} == {
        ("slides/b/title", "Ventas", "Ventas del trimestre"),
        ("slides/b/notes", "Las ventas suben un 12 % en el trimestre.", "Las ventas suben un 9 % en el trimestre."),
        ("slides/b/notes", "La siguiente revisión es en marzo.", "La siguiente revisión es en abril.")}
    done = w.undo(one)
    assert done["complete"] and done["redo"] and w.doc() == was
    assert w.states()[one] == "undone"


def test_what_was_already_there_is_never_told_as_made_by_the_call(w):
    w.p.tools(w.listed, things=lambda name, a, result: [f"hoard://demo/deck/{result['deck_id']}"] if result else [], rehearse={"deck_open", "deck_create"},
              creates={"deck_open": lambda result, arguments: "" if quiet else None, "deck_create": lambda result, arguments: "deck"})
    quiet = True
    w.write("deck_open")
    assert w.e.lines() == []                                       # it says that it wrote nothing
    quiet = False
    w.write("deck_open")
    [line] = w.e.lines()
    assert (line["can"], line["why"]) == ("no", "no_record")       # it wrote on something nobody had read: that is said
    w.undo(w.write("deck_create", title="Otra"))
    assert w.doc()["title"] == "Trimestre" and len(w.app.db.query("SELECT * FROM decks")) == 1


def test_when_a_thing_was_made_tells_who_made_it_and_what_is_near_is_read_before(w):
    made = {D1: 0.0}
    w.p.kinds["deck"] = replace(w.p.kinds["deck"], made=lambda ctx, ident: made.get(ident))
    w.p.tools(w.listed, things=lambda name, a, result: [f"hoard://demo/deck/{result['deck_id']}"] if result else [], near=lambda name, a: [URI] if name == "slide_update" else [])
    w.write("deck_open")
    assert [(x["steps"], x["why"]) for x in w.e.lines()] == [([], "no_record")]                     # it was made long before
    was, w.app.make = w.app.make, lambda title: made.setdefault(was(title, "d9"), w.now) and "d9"
    w.undo(w.write("deck_create", title="Otra"))
    assert len(w.app.db.query("SELECT * FROM decks")) == 1
    one = w.write("slide_update", slide_id="b", title="Uno", agent="otro", session="run-2")
    assert [s["path"] for s in w.e.one(one)["change"]["steps"]] == ["slides/b/title"]               # the call names a slide, and the deck was near


def test_an_app_with_its_own_server_records_and_serves(w):
    who = {"agent": "cursor", "session": "run-9", "reason": "porque sí"}
    run = lambda tool, **args: w.e.around(tool, args, lambda: call_tool(w.listed, w.app, tool, args, cap=False), read_only=tool == "deck_get", **who)  # noqa: E731
    assert run("deck_get", deck_id=D1)["title"] == "Trimestre" and w.e.lines() == []
    assert run("slide_update", slide_id="b", title="Uno") == {"slide_id": "b"}
    with pytest.raises(AppError):
        run("slide_update", slide_id="b", title="")
    assert [(r["tool"], r["ok"], r["session"]) for r in w.e.rows()] == [("slide_update", True, "run-9"), ("slide_update", False, "run-9")]
    ask = lambda method, path, query="", body=None: fu.serve(w.e, method, "/api/agent/changes" + path, query, b"" if body is None else json.dumps(body).encode())  # noqa: E731
    listed, status = ask("GET", "", "session=run-9")
    assert status == 200 and [c["undo"] for c in listed["changes"]] == ["yes"]
    select = {"session": "run-9"}
    plan, _ = ask("POST", "/plan", body={"select": select})
    done, status = ask("POST", "/apply", body={"op": "x", "select": select, "digest": plan["digest"]})
    assert status == 200 and done["complete"] and w.slide("b")["title"] == "Ventas"
    assert ask("POST", "/plan", body=[1])[1] == 400 and ask("GET", "/plan") is None and fu.serve(w.e, "GET", "/api/agent/changesets") is None


def test_only_a_part_of_a_write(w):
    one = w.write("slide_update", slide_id="b", title="Otro título", notes=NOTES.replace("12 %", "9 %"))
    steps = w.e.one(one)["change"]["steps"]
    title = next(s["n"] for s in steps if s["path"].endswith("title"))
    w.undo(f"{one}#{title}")
    assert w.slide("b")["title"] == "Ventas" and "9 %" in w.slide("b")["notes"]
    assert w.states()[one] == "partly"
    w.undo(one)
    assert w.slide("b")["notes"] == NOTES and w.states()[one] == "undone"


@pytest.mark.parametrize("new_ids", [False, True])
def test_items_added_deleted_and_moved_come_back_where_they_were(tmp_path, new_ids):
    w = World(tmp_path, new_ids)
    was = w.doc()
    first = w.write("slide_update", slide_id="c", title="El margen")
    w.write("slide_delete", slide_id="c")
    w.write("slide_add", deck_id=D1, title="Nueva", after="a")
    w.write("slides_order", deck_id=D1, order=["d", "b", "a", *[s["id"] for s in w.doc()["slides"] if s["id"] not in "abd"]])
    w.undo(session="run-1")
    strip = lambda d: [(s["title"], s["notes"]) for s in d["slides"]]  # noqa: E731
    assert strip(w.doc()) == strip(was)
    assert new_ids or w.doc() == was
    assert w.states()[first] == "undone"


def test_two_undos_in_a_row_when_the_item_comes_back_with_another_id(tmp_path):
    w = World(tmp_path, new_ids=True)
    first = w.write("slide_update", slide_id="c", title="El margen")
    second = w.write("slide_delete", slide_id="c")
    w.undo(second)
    assert [s["title"] for s in w.doc()["slides"]] == ["Portada", "Ventas", "El margen", "Cierre"] and w.slide("c") is None
    assert w.undo(first)["complete"]                               # it finds the slide under the id it has now
    assert [s["title"] for s in w.doc()["slides"]] == ["Portada", "Ventas", "Margen", "Cierre"]


def test_a_thing_an_agent_made_goes_and_one_it_deleted_comes_back(w):
    made = w.write("deck_create", title="Borrador")
    uri = w.e.one(made)["change"]["things"][0]["uri"]
    w.write("deck_delete", deck_id=D1)
    assert w.doc() is None and w.doc(uri)
    w.undo(session="run-1")
    assert [s["id"] for s in w.doc()["slides"]] == ["a", "b", "c", "d"] and w.doc(uri) is None


def test_a_tool_that_only_names_a_thing_never_takes_it_away(w):
    """``deck_open`` answers with the id of a deck that was there: that is not having made it."""
    old = w.app.make("Vieja", "42")
    opened = w.write("deck_open")
    assert w.e.one(opened)["change"]["undo"] == "no"
    assert w.undo(opened)["left"] and w.doc() and w.app.load(old)


# ------------------------------------------------------------------------------------------------ what somebody did later

def test_a_later_edit_elsewhere_in_the_text_stays(w):
    one = w.write("slide_update", slide_id="b", notes=NOTES.replace("12 %", "9 %"))
    w.app.patch("b", notes=w.slide("b")["notes"].replace("Lisboa", "Oporto"))
    plan = w.e.plan({"ids": [one]})
    assert plan["counts"] == {"things": 1, "changes": 1, "back": 1, "conflicts": 0, "cannot": 0, "already": 0}
    w.undo(one)
    assert w.slide("b")["notes"] == NOTES.replace("Lisboa", "Oporto")


def test_a_clash_is_shown_and_left_alone_and_the_rest_goes_back(w):
    one = w.write("slide_update", slide_id="b", title="Título del agente", notes=NOTES.replace("12 %", "9 %"))
    w.app.patch("b", title="Título mío")
    plan = w.e.plan({"ids": [one]})
    [clash] = plan["things"][0]["conflicts"]
    assert (clash["before"], clash["after"], clash["now"], clash["by"]) == ("Ventas", "Título del agente", "Título mío", {"who": "person"})
    assert clash["options"] == ["leave", "force"]
    assert [r["then"] for r in plan["things"][0]["result"]] == ["Las ventas suben un 12 % en el trimestre."]
    done = w.undo(one)
    assert w.slide("b") == {"id": "b", "title": "Título mío", "notes": NOTES}
    assert [x["why"] for x in done["left"]] == ["changed"] and not done["complete"]
    assert w.states()[one] == "partly"


def test_merging_takes_out_only_what_the_agent_wrote(w):
    one = w.write("slide_update", slide_id="b", notes=NOTES.replace("suben un 12 %", "suben un 9 %"))
    w.app.patch("b", notes=w.slide("b")["notes"].replace("Las ventas suben un 9 % en el trimestre.", "Las ventas netas suben un 9 % en el trimestre."))
    [clash] = w.e.plan({"ids": [one]})["things"][0]["conflicts"]
    assert clash["merged"] == "Las ventas netas suben un 12 % en el trimestre." and "merge" in clash["options"]
    w.undo(one, choices={clash["id"]: "merge"})
    assert w.slide("b")["notes"] == NOTES.replace("Las ventas", "Las ventas netas")


def test_forcing_loses_the_later_edit_and_redoing_brings_it_back(w):
    one = w.write("slide_update", slide_id="b", title="Título del agente")
    w.app.patch("b", title="Título mío")
    key = w.e.plan({"ids": [one]})["things"][0]["conflicts"][0]["id"]
    done = w.undo(one, choices={key: "force"})
    assert w.slide("b")["title"] == "Ventas"
    [back] = [line["id"] for line in w.e.lines() if line.get("op") == done["op"]]
    w.undo(back)
    assert w.slide("b")["title"] == "Título mío"


def test_a_settled_clash_is_still_shown_with_what_was_chosen(w):
    one = w.write("slide_update", agent="codex", session="s1", slide_id="b", title="Uno")
    w.write("slide_update", agent="cursor", session="s2", slide_id="b", title="Dos")
    [clash] = w.e.plan({"ids": [one]})["things"][0]["conflicts"]
    for choice, then in (("force", ["Ventas"]), ("leave", []), ("also", ["Ventas"])):
        [thing] = w.e.plan({"ids": [one]}, {clash["id"]: choice})["things"]
        seen = thing["conflicts"] if choice == "leave" else thing["settled"]
        assert [{k: v for k, v in c.items() if k != "choice"} for c in seen] == [clash], choice
        assert [r["then"] for r in thing["result"]] == then and len(thing["conflicts"]) + len(thing["settled"]) == 1


def test_the_edit_of_another_agent_on_top_is_named_and_can_go_too(w):
    one = w.write("slide_update", agent="codex", session="s1", slide_id="b", title="Uno")
    two = w.write("slide_update", agent="cursor", session="s2", slide_id="b", title="Dos")
    [clash] = w.e.plan({"ids": [one]})["things"][0]["conflicts"]
    assert clash["by"]["agent"] == "cursor" and clash["by"]["id"] == two and "also" in clash["options"]
    plan = w.e.plan({"ids": [one]}, {clash["id"]: "also"})
    assert plan["counts"]["back"] == 2 and not plan["things"][0]["conflicts"]
    w.undo(one, choices={clash["id"]: "also"})
    assert w.slide("b")["title"] == "Ventas" and set(w.states()[i] for i in (one, two)) == {"undone"}


def test_undoing_the_newer_one_first_and_then_the_older(w):
    one = w.write("slide_update", session="s1", slide_id="b", title="Uno")
    two = w.write("slide_update", session="s2", slide_id="b", title="Dos")
    w.undo(two)
    assert w.slide("b")["title"] == "Uno"
    w.undo(one)
    assert w.slide("b")["title"] == "Ventas"


def test_what_is_no_longer_there_is_nothing_to_undo(w):
    one = w.write("slide_update", slide_id="b", title="Uno")
    w.app.delete("b")
    was = w.doc()
    plan = w.e.plan({"ids": [one]})
    assert plan["counts"]["already"] == 1 and plan["things"][0]["gone"]
    assert w.undo(one)["complete"] and w.doc() == was


def test_the_same_undo_asked_twice_happens_once(w):
    one = w.write("slide_update", slide_id="b", title="Uno")
    first = w.undo(one, op="click")
    w.app.patch("b", title="Uno")                                  # the person writes the very same words again
    again = w.undo(one, op="click")
    assert again["repeated"] and again["undone"] == first["undone"] and w.slide("b")["title"] == "Uno"
    other = w.undo(one)                                            # and another undo of what is already undone does nothing
    assert not other["undone"] and w.slide("b")["title"] == "Uno"


def test_a_preview_that_is_out_of_date_touches_nothing(w):
    one = w.write("slide_update", slide_id="b", title="Uno")
    plan = w.e.plan({"ids": [one]})
    w.app.patch("c", title="Cambiado mientras")
    with pytest.raises(AppError) as error:
        w.e.apply("x", {"ids": [one]}, digest=plan["digest"])
    assert error.value.code == "changed" and w.slide("b")["title"] == "Uno"
    assert w.e.apply("x", {"ids": [one]}, digest=error.value.details["plan"]["digest"])["complete"]


# ------------------------------------------------------------------------------------------------ going back to an hour

def test_as_it_was_at_an_hour(w):
    early = w.write("slide_update", slide_id="b", title="A las cinco")
    hour = w.now + 30
    w.write("slide_update", slide_id="b", title="A las siete")
    w.write("slide_add", deck_id=D1, title="Nueva", after="a")
    w.undo(early, choices={})                                      # a clash: nothing happens to it
    then = {"title": "A las cinco"}
    done = w.undo(to=hour)
    assert w.slide("b")["title"] == then["title"] and len(w.doc()["slides"]) == 4 and done["complete"]


def test_going_back_to_an_hour_over_an_undo_brings_back_what_it_took(w):
    one = w.write("slide_update", slide_id="b", title="Uno")
    hour = w.now + 30
    w.undo(one)
    assert w.slide("b")["title"] == "Ventas"
    w.write("slide_update", slide_id="c", title="Después")
    w.undo(to=hour)
    assert w.slide("b")["title"] == "Uno" and w.slide("c")["title"] == "Margen"
    assert w.states()[one] == "active"


def test_an_undo_inside_the_span_does_not_bring_back_what_came_after_the_hour(w):
    hour = w.now + 1
    one = w.write("slide_update", slide_id="b", title="Uno")
    w.undo(one)
    w.undo(to=hour)
    assert w.slide("b")["title"] == "Ventas"


# ------------------------------------------------------------------------------------------------ redo

def test_undo_redo_undo(w):
    one = w.write("slide_update", slide_id="b", title="Uno", notes=NOTES.replace("12 %", "9 %"))
    w.write("slide_delete", slide_id="d")
    changed = w.doc()
    a = w.undo(session="run-1", op="u1")
    was = w.doc()
    [line] = [x["id"] for x in w.e.lines() if x.get("op") == a["op"]]
    w.undo(line)
    assert w.doc() == changed and w.states()[one] == "active"
    w.undo(session="run-1")
    assert w.doc() == was and w.states()[one] == "undone"


# ------------------------------------------------------------------------------------------------ what cannot be undone

def test_it_is_said_before(w):
    assert w.e.promise("deck_send") == "no" and w.e.promise("slide_update") == "yes" and w.e.promise("theme_set") == "yes" and w.e.promise("deck_open") == "partly"
    sent = w.write("deck_send", deck_id=D1, to="gestoria")
    [line] = w.e.list()["changes"]
    assert (line["undo"], line["why"], line["outside"]) == ("no", "sent", True)
    plan = w.e.plan({"session": "run-1"})
    assert plan["cannot"][0]["id"] == sent and plan["cannot"][0]["why"] == "sent"
    w.write("slide_update", slide_id="b", title="Uno")
    done = w.undo(session="run-1")
    assert w.slide("b")["title"] == "Ventas" and [x["why"] for x in done["left"]] == ["sent"] and w.app.sent == ["gestoria"]


def test_the_handler_of_a_tool_still_works_and_can_be_redone(w):
    one = w.write("theme_set", deck_id=D1, theme="azul")
    done = w.undo(one)
    assert w.doc()["theme"] is None and done["redo"] and w.states()[one] == "undone"
    [line] = [x["id"] for x in w.e.lines() if x.get("op") == done["op"]]
    w.undo(line)
    assert w.doc()["theme"] == "azul" and w.states()[one] == "active"


def test_a_rehearsed_tool_can_keep_its_own_undo(w):
    """Its steps are seen and it is still proposed place by place, but what goes back is what its own undo knows."""
    asked = []
    w.e.tools["slide_update"] = replace(w.e.tools["slide_update"], undo=lambda ctx, record: asked.append(record["tool"]) or ctx.patch("b", title="Ventas") or {"ok": True})
    w.p._own_undo = frozenset({"slide_update"})
    one = w.write("slide_update", slide_id="b", title="Uno")
    [line] = [x for x in w.e.lines() if x["id"] == one]
    assert line["count"] == 1 and line["seen"] == "part"
    done = w.undo(one)
    assert asked == ["slide_update"] and w.slide("b")["title"] == "Ventas" and done["redo"] and w.states()[one] == "undone"


def test_a_handler_does_not_step_on_a_later_write_of_another(w):
    one = w.write("theme_set", session="s1", deck_id=D1, theme="azul")
    w.write("theme_set", session="s2", agent="codex", deck_id=D1, theme="rojo")
    done = w.undo(one)
    assert w.doc()["theme"] == "rojo" and done["left"][0]["state"] == "conflict"
    w.undo(one, choices={one: "also"})
    assert w.doc()["theme"] is None


def test_a_handler_that_refuses_when_its_turn_comes_is_told_in_the_session(w):
    """Two writes on the same thing: the newer goes back, and then the older finds what the person did meanwhile."""
    def refuses(ctx, record):
        if ctx.load(D1)["title"] != "Trimestre":
            raise AppError("conflict", "The person changed the title.")
        return {"ok": True}
    w.e.tools["theme_set"] = replace(w.e.tools["theme_set"], undo=refuses)
    one = w.write("theme_set", deck_id=D1, theme="azul")
    two = w.write("slide_update", slide_id="b", title="Uno")
    w.e.append({"kind": "write", "ts": w.now + 1, "tool": "slide_update", "agent": "cursor", "session": "run-1", "ok": True, "undoable": False,
                "objects": [f"deck:{D1}"], "seen": "none"})
    w.app.db.execute("UPDATE decks SET title = 'Mío' WHERE id = ?", (D1,))
    done = w.e.undo_session("run-1")
    assert [x["id"] for x in done["undone"]] == [two] and [x["id"] for x in done["conflicts"]] == [one]
    assert done["complete"] is False and done["conflicts"][0]["message"] == "The person changed the title."
    assert all(line["session"] == "run-1" for line in w.e.lines() if line["kind"] == "undo")                 # the diary of the session tells it too


# ------------------------------------------------------------------------------------------------ proposals that were kept

def test_a_kept_proposal_is_in_the_same_list_and_goes_back(w):
    pid = w.p.open(URI, "Corrige las cifras", agent="faustus", session="run-9", changes=[
        {"path": "slides/b/notes", "quote": "12 %", "after": "9 %", "reason": "La tabla dice 9"}, {"path": "slides/c/title", "after": "Otro"}])["id"]
    w.p.ready(pid)
    w.now += 60
    w.p.decide(pid, keep="all")
    [line] = w.e.list()["changes"]
    assert (line["what"], line["agent"], line["proposal"], line["undo"], line["count"]) == ("kept", "faustus", pid, "yes", 2)
    done = w.undo(f"{line['id']}#0")
    assert w.slide("b")["notes"] == NOTES and w.slide("c")["title"] == "Otro"
    assert [c["status"] for c in w.p.get(pid)["changes"]] == ["discarded", "kept"]
    [back] = [x["id"] for x in w.e.lines() if x.get("op") == done["op"]]
    w.undo(back)
    assert "9 %" in w.slide("b")["notes"] and [c["status"] for c in w.p.get(pid)["changes"]] == ["kept", "kept"]
    w.p.undo(pid, [1])                                             # and its own undo still knows where the passage is
    assert w.slide("b")["notes"] == NOTES


# ------------------------------------------------------------------------------------------------ cut half way

def cutting(w, after):
    """The app dies when it is about to write for the ``after``-th time (or just after it, with the write done and not noted)."""
    real, count = w.app.apply, [0]

    def apply(ref, value):
        count[0] += 1
        if count[0] > after:
            raise Cut()
        return real(ref, value)

    w.app.apply = apply
    return lambda: setattr(w.app, "apply", real)


@pytest.mark.parametrize("new_ids", [False, True])
@pytest.mark.parametrize("after", range(6))
def test_an_undo_that_is_cut_finishes_when_asked_again(tmp_path, after, new_ids):
    w = World(tmp_path, new_ids)
    was = w.doc()
    w.write("slide_update", slide_id="b", title="Uno", notes=NOTES.replace("12 %", "9 %"))
    w.write("slide_delete", slide_id="c")
    w.write("slide_add", deck_id=D1, title="Nueva", after="a")
    w.write("slides_order", deck_id=D1, order=["d", "b", "a", *[s["id"] for s in w.doc()["slides"] if s["id"] not in "abd"]])
    heal = cutting(w, after)
    try:
        w.undo(session="run-1", op="x")
    except Cut:
        pass
    heal()
    w.reopen()
    half = w.doc()
    w.e.recover()
    assert w.doc() == half                                         # looking does not touch anything
    done = w.undo(session="run-1", op="x")
    strip = lambda d: [(s["title"], s["notes"]) for s in d["slides"]]  # noqa: E731
    assert strip(w.doc()) == strip(was) and done["complete"], w.doc()
    assert set(s for i, s in w.states().items() if any(x["id"] == i and x["kind"] == "write" for x in w.e.lines())) == {"undone"}


def test_a_cut_undo_that_is_left_says_what_it_did(w):
    one = w.write("slide_update", slide_id="b", title="Uno")
    two = w.write("slide_update", slide_id="c", title="Dos")
    heal = cutting(w, 1)
    with pytest.raises(Cut):
        w.undo(session="run-1", op="x")
    heal()
    w.reopen()
    w.e.recover()
    went, stayed = (one, two) if w.slide("b")["title"] == "Ventas" else (two, one)
    assert (w.states()[went], w.states()[stayed]) == ("undone", "active")
    line = next(x for x in w.e.lines() if x["kind"] == "undo")
    assert line["cut"] and w.undo(line["id"])["complete"]          # and that half can be redone
    assert w.states()[went] == "active"


def test_the_journal_is_cut_in_the_middle_of_a_line(w):
    one = w.write("slide_update", slide_id="b", title="Uno")
    with open(w.e.journal.path, "ab") as fh:
        fh.write(b'{"v":1,"id":"01KX","kind":"undoing","op":"y","uri":"hoa')
    w.reopen()
    assert w.states()[one] == "active"
    assert w.undo(one)["complete"] and w.slide("b")["title"] == "Ventas" and w.states()[one] == "undone"


# ------------------------------------------------------------------------------------------------ long things, many hands

def test_a_long_text_lives_beside_the_journal(w):
    long = "\n\n".join(f"Párrafo {i}. " + " ".join(f"palabra{i}-{j}" for j in range(60)) for i in range(400))
    w.app.patch("b", notes=long)
    one = w.write("slide_update", slide_id="b", notes=long.replace("palabra", "vocablo"))
    line = next(x for x in w.e.lines() if x["id"] == one)
    assert line["changes_file"] and len(json.dumps(line["changes"])) < 200_000
    w.undo(one)
    assert w.slide("b")["notes"] == long


def test_another_call_on_the_same_thing_is_not_taken_for_ones_own(w):
    slow = w.e.begin("slide_update", {"slide_id": "b"}, session="s1")
    w.write("slide_update", session="s2", agent="codex", slide_id="c", title="De otro")
    w.app.patch("b", title="Mío")
    seen = w.e.end(slow, "slide_update", {"slide_id": "b"}, {"slide_id": "b"})
    assert [s["path"] for s in seen["changes"]] == ["slides/b/title"]


def test_a_background_job_is_recorded_too(w):
    with w.p.changes.recording(tool="slides_generate", agent="faustus", session="job", reason="Genera", uris=[URI]):
        w.app.patch("b", title="Generada")
    [line] = w.e.list()["changes"]
    assert line["tool"] == "slides_generate" and w.undo(line["id"])["complete"] and w.slide("b")["title"] == "Ventas"


# ------------------------------------------------------------------------------------------------ anything, in any order

def at_random(w, rnd, session):
    """One write of an agent, of any kind."""
    words = "ventas margen lisboa oporto equipo campo marzo abril netas brutas".split()
    ids = [s["id"] for s in w.doc()["slides"]]
    what = rnd.choice(["title", "notes", "notes", "add", "delete", "order"])
    if what == "title" and ids:
        w.write("slide_update", session=session, agent=session, slide_id=rnd.choice(ids), title=rnd.choice(words))
    elif what == "notes" and ids:
        sid = rnd.choice(ids)
        text = fp.sentences(w.slide(sid)["notes"]) or [""]
        text[rnd.randrange(len(text))] = "" if rnd.random() < 0.2 else " ".join(rnd.choices(words, k=6)).capitalize() + ". "
        w.write("slide_update", session=session, agent=session, slide_id=sid, notes="".join(text))
    elif what == "add":
        w.write("slide_add", session=session, agent=session, deck_id=D1, title=rnd.choice(words), notes=" ".join(rnd.choices(words, k=4)), after=rnd.choice([None, *ids]))
    elif what == "delete" and len(ids) > 1:
        w.write("slide_delete", session=session, agent=session, slide_id=rnd.choice(ids))
    elif what == "order":
        rnd.shuffle(ids)
        w.write("slides_order", session=session, agent=session, deck_id=D1, order=ids)


def plain(doc):
    """A deck without the ids of its slides, for an app that gives new ones to what comes back."""
    return doc["title"], [(s["title"], s["notes"]) for s in doc["slides"]]


@pytest.mark.parametrize("new_ids", [False, True])
@pytest.mark.parametrize("seed", range(60))
def test_any_history_goes_back_and_forth(tmp_path, seed, new_ids):
    """Agents write at random; undoing all of it leaves the start, redoing the end, and a cut anywhere changes neither."""
    rnd = random.Random(seed)
    w = World(tmp_path, new_ids)
    was = w.doc()
    for _ in range(rnd.randrange(2, 9)):
        at_random(w, rnd, "s")
    end = w.doc()
    if rnd.random() < 0.6:
        heal = cutting(w, rnd.randrange(0, 6))
        try:
            w.undo(session="s", op="all")
        except Cut:
            pass
        heal()
        w.reopen()
    w.undo(session="s", op="all")
    assert plain(w.doc()) == plain(was) and (new_ids or w.doc() == was)
    for line in [x["id"] for x in reversed(w.e.lines()) if x["kind"] == "undo" and x["state"] != "undone"]:
        w.undo(line)
    assert plain(w.doc()) == plain(end) and (new_ids or w.doc() == end)


@pytest.mark.parametrize("new_ids", [False, True])
@pytest.mark.parametrize("seed", range(40))
def test_several_agents_undone_one_after_another_in_any_order(tmp_path, seed, new_ids):
    """What clashes waits for the one on top; once every agent is undone, whatever the order, no word of them is left and none
    of the person's is missing (where an item goes back to may depend on who went first)."""
    rnd = random.Random(5000 + seed)
    w = World(tmp_path, new_ids)
    was, who = w.doc(), ["codex", "cursor", "faustus"]
    for _ in range(rnd.randrange(3, 12)):
        at_random(w, rnd, rnd.choice(who))
    for _round in range(12):
        rnd.shuffle(who)
        for one in who:
            before = w.doc()
            plan = w.e.plan({"session": one})
            done = w.undo(session=one)
            assert plan["counts"]["back"] or plan["counts"]["already"] or w.doc() == before
            assert not done["failed"], done
        if all(line["state"] == "undone" for line in w.e.lines() if line["kind"] == "write" and line["tool"] != "slides_order"):
            break
    assert sorted(plain(w.doc())[1]) == sorted(plain(was)[1]), [(x["id"][-4:], x["state"], x.get("tool")) for x in w.e.lines()]


@pytest.mark.parametrize("seed", range(60))
def test_what_the_person_wrote_is_never_lost_without_asking(tmp_path, seed):
    rnd = random.Random(1000 + seed)
    w = World(tmp_path)
    mine = {}
    for i in range(rnd.randrange(3, 10)):
        ids = [s["id"] for s in w.doc()["slides"]]
        sid = rnd.choice(ids)
        if rnd.random() < 0.4:
            mark = f"mío{seed}x{i}"
            text = fp.sentences(w.slide(sid)["notes"])
            text.insert(rnd.randrange(len(text) + 1), f"{mark} escrito a mano. ")
            w.app.patch(sid, notes="".join(text))
            mine[mark] = sid
        elif rnd.random() < 0.7:
            text = fp.sentences(w.slide(sid)["notes"]) or [""]
            keep = [k for k, t in enumerate(text) if "mío" not in t] or [None]
            at = rnd.choice(keep)
            if at is not None:
                text[at] = f"El agente dice {i}. "
                w.write("slide_update", slide_id=sid, notes="".join(text))
        else:
            w.write("slide_update", slide_id=sid, title=f"Agente {i}")
    w.undo(session="run-1")
    notes = {s["id"]: s["notes"] for s in w.doc()["slides"]}
    for mark, sid in mine.items():
        assert mark in notes[sid]


# ------------------------------------------------------------------------------------------------ over HTTP

def test_the_routes_and_the_catalogue(tmp_path):
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    w = World(tmp_path)
    app = fastapi.FastAPI()
    app.include_router(make_agent_router(
        tools_fn=lambda: tool_catalog(w.listed), instructions="", app_name="demo", token_fn=lambda: "t", tools=w.listed, proposals=lambda: w.p,
        ctx_fn=lambda: w.app, call_fn=lambda name, args: call_tool(w.listed, w.app, name, args)))
    http = TestClient(app, headers={"Authorization": "Bearer t", "X-Agent-Id": "cursor", "X-Agent-Session": "run-1"})
    said = {t["name"]: t.get("x-undo") for t in http.get("/api/agent/tools").json()["tools"]}
    assert (said["slide_update"], said["deck_send"], said["deck_get"]) == ("yes", "no", None)
    assert http.post("/api/agent/call", json={"name": "slide_update", "arguments": {"slide_id": "b", "title": "Uno"}, "reason": "Más claro"}).status_code == 200
    [line] = http.get("/api/agent/changes").json()["changes"]
    assert line["reason"] == "Más claro" and line["steps"][0]["after"] == "Uno"
    plan = http.post("/api/agent/changes/plan", json={"select": {"ids": [line["id"]]}}).json()
    assert plan["things"][0]["result"] == [{"op": "set", "path": "slides/b/title", "label": "slides, b, title", "now": "Uno", "then": "Ventas"}]
    w.app.patch("b", title="Dos")
    stale = http.post("/api/agent/changes/apply", json={"select": {"ids": [line["id"]]}, "digest": plan["digest"], "op": "o"})
    assert stale.status_code == 409 and stale.json()["code"] == "changed" and stale.json()["plan"]["counts"]["conflicts"] == 1
    w.app.patch("b", title="Uno")
    assert http.post("/api/agent/changes/apply", json={"select": {"ids": [line["id"]]}, "digest": plan["digest"], "op": "o"}).json()["complete"]
    assert w.slide("b")["title"] == "Ventas"
    old = http.post("/api/agent/undo", json={"session": "run-1", "dry_run": True}).json()
    assert old["counts"]["already_undone"] == 1 and old["complete"]
    assert TestClient(app).get("/api/agent/changes").status_code == 401


def test_an_app_with_a_route_per_tool_records_and_undoes_too(tmp_path):
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from pydantic import BaseModel

    from hoard_link import family

    w = World(tmp_path)
    api = fastapi.FastAPI()

    class Title(BaseModel):
        slide_id: str
        title: str

    class Deck(BaseModel):
        deck_id: str

    def takes(model):
        return lambda fn: (fn.__annotations__.update(body=model), fn)[1]

    @api.post("/api/agent/slide_update")
    @takes(Title)
    def slide_update(body):
        """Edit a slide."""
        w.app.patch(body.slide_id, title=body.title)
        return {"slide_id": body.slide_id}

    @api.post("/api/agent/deck_get")
    @takes(Deck)
    def deck_get(body):
        """Read a deck."""
        return w.app.load(body.deck_id)

    @api.get("/{path:path}")
    def page(path: str):
        return {"page": path}

    w.p._listed, w.p._call = {}, None
    w.p.tools(rehearse={"slide_update", "deck_get"})
    family.install_fastapi(api, "demo", str(tmp_path / "data"), proposals=w.p)
    http = TestClient(api, headers={"Authorization": "Bearer " + (tmp_path / "data" / "mcp-token").read_text(), "X-Agent-Session": "s1", "X-Agent-Id": "codex"})
    try:
        call = lambda name, **args: http.post("/api/agent/call", json={"name": name, "arguments": args, "reason": "Porque sí"})  # noqa: E731
        assert {t["name"]: t.get("x-undo") for t in http.get("/api/agent/tools").json()["tools"] if not t.get("x-common")} == {"slide_update": "yes", "deck_get": None}
        call("deck_get", deck_id=D1)                               # what it read tells which deck the slide belongs to
        call("slide_update", slide_id="b", title="Uno")
        call("slide_update", slide_id="", title="")
        [line] = http.get("/api/agent/changes").json()["changes"]
        assert (line["agent"], line["reason"], line["steps"][0]["before"], line["undo"]) == ("codex", "Porque sí", "Ventas", "yes")
        plan = http.post("/api/agent/changes/plan", json={"select": {"session": "s1"}}).json()
        assert plan["counts"]["back"] == 1
        assert http.post("/api/agent/changes/apply", json={"select": {"session": "s1"}, "digest": plan["digest"], "op": "o"}).json()["complete"]
        assert w.slide("b")["title"] == "Ventas"
        assert http.get("/api/agent/changes", params={"id": "nada"}).status_code == 404
        assert http.get("/cualquier/cosa").json() == {"page": "cualquier/cosa"}
    finally:
        family.configure("", enabled=False)
