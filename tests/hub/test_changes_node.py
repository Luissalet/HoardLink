"""What agents changed in a Node app, and undoing it: the app keeps the record (``js/hoard-commons/fam-undo.js``) and the Hub
works it out over a real process, which can be slow, be killed half way and come back."""

from __future__ import annotations

import json
import random
import subprocess
from types import SimpleNamespace

import pytest

from hoard_link import fam_undo as fu
from hoard_link.hub.changes_remote import RemoteChanges, Unreachable, asker
from tests.commons.jsrun import JS_DIR, ROOT, node

from ._hub_fakes import http, make_hub, serve
from .conftest import free_port
from .test_changes import ask

NOTES = ("Las ventas suben un 12 % en el trimestre. El margen se mantiene en el 31 %. Falta cerrar el dato de Lisboa. "
         "Hay que dar las gracias al equipo de campo. La siguiente revisión es en marzo.")
D1, URI, TOKEN = "d1", "hoard://demo/deck/d1", "token-demo".ljust(40, "x")
START = {"title": "Trimestre", "slides": [{"id": i, "title": t, "notes": n} for i, t, n in
                                          (("a", "Portada", ""), ("b", "Ventas", NOTES), ("c", "Margen", "El margen bruto queda en el 31 %."), ("d", "Cierre", ""))]}


class NodeApp:
    app_id, token = "demo", TOKEN

    def __init__(self, folder, **settings):
        self.folder, self.port, self.process = folder, free_port(), None
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "mcp-token").write_text(TOKEN)
        self.settings = settings
        self.open()
        self.call("deck_save", deck_id=D1, document=START)
        for path in folder.glob("agent_journal.jsonl*"):           # that was not an agent's work but how the test begins
            path.unlink()
        self.engine = self.fresh()

    def open(self, **settings):
        self.close()
        self.process = subprocess.Popen([node(), str(ROOT / "tests" / "commons" / "undo_demo.mjs"), str(self.folder), str(self.port), TOKEN, json.dumps({**self.settings, **settings})],
                                        stdout=subprocess.PIPE, text=True)
        assert self.process.stdout.readline().strip() == "ready"

    def close(self):
        if self.process is not None:
            self.process.kill()
            self.process.wait(5)
            self.process.stdout.close()
            self.process = None

    def fresh(self):
        """The Hub's side of it, remembering nothing."""
        there = SimpleNamespace(url=f"http://127.0.0.1:{self.port}", token_file=self.folder / "mcp-token")
        return RemoteChanges(asker(there, 20.0), "demo", self.folder, {"deck": {"whole": True}})

    def call(self, tool, *, agent="cursor", session="run-1", reason="Porque sí", status=200, **args):
        code, body = http(f"http://127.0.0.1:{self.port}/api/agent/call", {"name": tool, "arguments": args, "reason": reason},
                          headers={"Authorization": f"Bearer {TOKEN}", "X-Agent-Id": agent, "X-Agent-Session": session})
        assert code == status, body
        return body

    def doc(self, uri=URI):
        found = self.engine.ask("GET", f"/thing?uri={uri}")
        return found.get("document")

    def slide(self, sid):
        return next(s for s in self.doc()["slides"] if s["id"] == sid)

    def by_hand(self, change):
        """The person writes, outside every record."""
        doc = self.doc()
        change(doc)
        self.engine.ask("POST", "/put", {"uri": URI, "path": "", "op": "delete"})
        self.engine.ask("POST", "/put", {"uri": URI, "path": "", "op": "insert", "value": doc})

    def last(self):
        return self.engine.lines()[-1]


@pytest.fixture
def app(tmp_path):
    made = []

    def make(name="demo", **settings):
        made.append(NodeApp(tmp_path / name, **settings))
        return made[-1]

    yield make
    for one in made:
        one.close()


def edit(sid, **values):
    def change(doc):
        next(s for s in doc["slides"] if s["id"] == sid).update(values)
    return change


@pytest.mark.parametrize("slow", [False, True])
def test_a_write_is_kept_place_by_place_and_taken_back_over_a_later_edit(app, slow):
    a = app(slow=slow)
    a.call("slide_update", slide_id="b", title="Suben las ventas", notes=NOTES.replace("12 %", "9 %").replace("en marzo", "en abril"))
    line = a.last()
    assert (line["tool"], line["agent"], line["session"], line["reason"], line["seen"], line["titles"]) == ("slide_update", "cursor", "run-1", "Porque sí", "all", {URI: "Trimestre"})
    assert [(s["path"], s["before"]) for s in line["steps"]] == [
        ("slides/b/title", "Ventas"), ("slides/b/notes", "Las ventas suben un 12 % en el trimestre."), ("slides/b/notes", "La siguiente revisión es en marzo.")]
    a.by_hand(edit("b", title="Lo mío", notes=a.slide("b")["notes"].replace("Lisboa", "Oporto")))
    plan = a.engine.plan({"ids": [line["id"]]})
    [clash] = plan["things"][0]["conflicts"]
    assert (clash["before"], clash["after"], clash["now"], clash["options"]) == ("Ventas", "Suben las ventas", "Lo mío", ["leave", "force"]) and plan["counts"]["back"] == 2
    done = a.engine.apply("uno", {"ids": [line["id"]]}, digest=plan["digest"])
    assert len(done["undone"]) == 2 and [x["why"] for x in done["left"]] == ["changed"]
    assert a.slide("b") == {"id": "b", "title": "Lo mío", "notes": NOTES.replace("Lisboa", "Oporto")}
    a.engine.apply("dos", {"ids": [next(x["id"] for x in a.engine.lines() if x["kind"] == "undo")]})      # and the undo is undone
    assert "9 %" in a.slide("b")["notes"] and "Oporto" in a.slide("b")["notes"]


def test_a_whole_thing_made_or_removed_and_what_left_the_computer(app):
    a = app()
    made = a.call("deck_create", title="Borrador")["deck_id"]
    uri = f"hoard://demo/deck/{made}"
    assert a.last()["steps"][0]["op"] == "insert" and a.doc(uri)
    a.engine.apply("x", {"ids": [a.last()["id"]]})
    assert a.doc(uri) is None
    a.call("deck_send", deck_id=D1)
    assert [(c["why"], c["tool"]) for c in a.engine.plan({"ids": [a.last()["id"]]})["cannot"]] == [("sent", "deck_send")]
    code, listed = http(f"http://127.0.0.1:{a.port}/api/agent/tools")
    assert code == 200 and {t["name"]: t.get("x-undo") for t in listed["tools"] if t["name"] in ("deck_get", "deck_send", "slide_update", "deck_save")} == {
        "deck_get": None, "deck_send": "no", "slide_update": "yes", "deck_save": "partly"}
    a.call("slide_update", slide_id="a", title="", status=400)
    assert a.engine.rows()[-1]["ok"] is False and a.last()["tool"] == "deck_send"       # it is written down, and it changed nothing


def test_what_was_already_there_is_never_told_as_made_by_the_call(app):
    a = app()
    a.call("deck_keep", title="Trimestre")
    assert a.engine.lines() == []                                                       # it was there, and nothing was written
    a.call("deck_keep", title="Trimestre", rename="Primer trimestre", session="run-2")
    line = a.last()
    assert (line["steps"], line["can"], line["why"]) == ([], "no", "no_record") and a.doc()["title"] == "Primer trimestre"
    made = a.call("deck_keep", title="Otra")["deck_id"]
    a.engine.apply("uno", {"ids": [a.last()["id"]]})
    assert a.doc(f"hoard://demo/deck/{made}") is None and a.doc()["title"] == "Primer trimestre"


@pytest.mark.parametrize("slow", [False, True])
def test_an_app_can_say_how_a_thing_was_when_it_writes(app, slow):
    a = app(slow=slow)
    other = a.call("deck_create", title="Borrador")["deck_id"]
    a.call("decks_tidy")
    line = a.last()
    assert {(s["uri"], s["path"], s["before"], s["after"]) for s in line["steps"]} == {
        (URI, "title", "Trimestre", "TRIMESTRE"), (f"hoard://demo/deck/{other}", "title", "Borrador", "BORRADOR")}
    a.engine.apply("uno", {"ids": [line["id"]]})
    assert (a.doc()["title"], a.doc(f"hoard://demo/deck/{other}")["title"]) == ("Trimestre", "Borrador")


def test_a_long_document_goes_through_and_its_steps_live_beside_the_journal(app):
    a = app()
    long = " ".join(f"Frase número {i} del capítulo, con su cola propia." for i in range(6000))
    a.engine.ask("POST", "/put", {"uri": URI, "path": "slides/d/notes", "op": "set", "was": "", "check": True, "value": long})
    a.engine.ask("POST", "/put", {"uri": URI, "path": "slides/d/notes", "op": "set", "was": long, "check": True, "value": long.upper()})
    before = a.doc()
    line = a.engine.append({"kind": "undo", "ok": True, "op": "z", "links": [], "changes": fu.steps_between({"n": long}, {"n": long[:9]}, URI)})
    assert line["changes_file"] and len(fu.whole_steps(a.folder, line)[0]["before"]) == len(long)
    assert a.doc() == before


def test_a_place_that_changed_under_the_hub_is_not_written(app):
    a = app()
    with pytest.raises(fu.AppError) as error:
        a.engine.ask("POST", "/put", {"uri": URI, "path": "title", "op": "set", "was": "Otra cosa", "check": True, "value": "X"})
    assert error.value.code == "conflict" and a.doc()["title"] == "Trimestre"
    with pytest.raises(fu.AppError):
        a.engine.ask("POST", "/note", {"row": {"kind": "write", "tool": "x"}})
    assert http(f"http://127.0.0.1:{a.port}/api/agent/changes")[0] == 401


def at_random(a, rnd, session):
    doc = a.doc()
    slides, what = doc["slides"], rnd.choice(["title", "text", "text", "add", "delete", "order", "several"])
    if what in ("title", "several"):
        rnd.choice(slides)["title"] = f"Título {rnd.randrange(99)}"
    if what in ("text", "several"):
        one = rnd.choice(slides)
        text = fu.sentences(one["notes"]) or [""]
        text[rnd.randrange(len(text))] = rnd.choice(["", f"Frase nueva {rnd.randrange(99)}. ", "Otra más. Y otra. "])
        one["notes"] = "".join(text)
    if what == "add":
        slides.insert(rnd.randrange(len(slides) + 1), {"id": f"n{rnd.randrange(10**6)}", "title": "Nueva", "notes": ""})
    if what in ("delete", "several") and len(slides) > 2:
        slides.pop(rnd.randrange(len(slides)))
    if what in ("order", "several"):
        rnd.shuffle(slides)
    a.call("deck_save", deck_id=D1, document=doc, session=session, agent=session)


def words(doc):
    return doc["title"], [(s["title"], s["notes"]) for s in doc["slides"]]


@pytest.mark.parametrize("seed", range(10))
def test_any_history_goes_back_and_forth_even_when_the_app_dies(app, seed):
    rnd = random.Random(seed)
    a = app(renames=bool(seed % 2))
    was = a.doc()
    for _ in range(rnd.randrange(2, 6)):
        at_random(a, rnd, "s")
    end = a.doc()
    a.open(cut=rnd.randrange(1, 5), when=rnd.choice(["before", "after"]))
    try:
        a.engine.apply("todo", {"session": "s"})
    except Unreachable:
        a.open()
        a.engine = a.fresh()
    done = a.engine.apply("todo", {"session": "s"})
    assert words(a.doc()) == words(was) and not done["failed"], done
    a.open()
    for line in [x["id"] for x in reversed(a.engine.lines()) if x["kind"] == "undo" and x["state"] != "undone"]:
        a.engine.apply(f"r{line}", {"ids": [line]})
    assert words(a.doc()) == words(end)


def test_the_hub_lists_and_undoes_it_like_any_other_app(app, tmp_path, monkeypatch):
    a = app("apps/Demo's Hoard/data")
    hub = make_hub(tmp_path, [a])
    monkeypatch.setattr(hub, "_listening", lambda _app: a.process is not None)
    monkeypatch.setattr(hub, "start", lambda *_a, **_k: a.open() or {"ok": True})
    server = serve(hub)
    try:
        a.call("slide_update", slide_id="b", title="Uno")
        a.call("slide_update", slide_id="c", title="Dos", session="run-2", agent="codex")
        a.close()                                                   # read from its files; undoing starts it
        [two, one] = ask(hub, "/api/changes?since=hoy")[1]["changes"]
        assert (one["steps"][0]["before"], one["steps"][0]["after"], two["agent"]) == ("Ventas", "Uno", "codex")
        code, plan = ask(hub, "/api/changes/plan", {"agent": "cursor", "since": "hoy"})
        assert code == 200 and plan["counts"]["back"] == 1 and plan["things"][0]["title"] == "Trimestre", plan
        code, done = ask(hub, "/api/changes/undo", {"plan": plan["plan"], "op": "u"})
        assert done["state"] == "done" and [a.slide(s)["title"] for s in "bc"] == ["Ventas", "Dos"], done
        a.close()                                                   # and when it dies in the middle it is cut, and goes on
        plan = ask(hub, "/api/changes/plan", {"agent": "codex"})[1]
        a.open(cut=1, when="after")
        monkeypatch.setattr(hub, "_listening", lambda _app: True)
        code, done = ask(hub, "/api/changes/undo", {"plan": plan["plan"], "op": "v"})
        assert done["state"] == "cut", done
        a.open()
        code, done = ask(hub, "/api/changes/op", {"id": "v", "action": "resume"})
        assert done["state"] == "done" and a.slide("c")["title"] == "Margen" and len(done["undone"]) == 1, done
    finally:
        server.shutdown()
        hub.facet("changes").close()


def test_node_and_python_write_steps_that_go_back(tmp_path):
    """The steps Node writes, read by the Python engine, take any document back to what it was."""
    rnd, pairs = random.Random(7), []
    for _ in range(150):
        old = json.loads(json.dumps(START))
        new = json.loads(json.dumps(old))
        for _n in range(rnd.randrange(1, 4)):
            slides = new["slides"]
            which = rnd.randrange(5)
            if which == 0 and slides:
                slides.pop(rnd.randrange(len(slides)))
            elif which == 1:
                slides.insert(rnd.randrange(len(slides) + 1), {"id": f"x{rnd.randrange(10**6)}", "title": "Nueva", "notes": rnd.choice(["", "Añadida. Con dos frases."])})
            elif which == 2:
                rnd.shuffle(slides)
            elif slides:
                one = rnd.choice(slides)
                text = fu.sentences(one["notes"]) or [""]
                text[rnd.randrange(len(text))] = rnd.choice(["", "Cambia 😀 esto. ", "Uno.\n\nDos. "])
                one["notes"] = "".join(text)
        pairs.append((old, new))
    script = tmp_path / "s.mjs"
    script.write_text(f'import {{ stepsBetween }} from "{(JS_DIR / "fam-undo.js").as_uri()}"; import fs from "node:fs";\n'
                      'console.log(JSON.stringify(JSON.parse(fs.readFileSync(0, "utf8")).map(([a, b]) => stepsBetween(a, b, "hoard://demo/deck/d1"))));')
    out = json.loads(subprocess.run([node(), str(script)], input=json.dumps(pairs), capture_output=True, text=True, encoding="utf-8", check=True, timeout=60).stdout)
    for (old, new), steps in zip(pairs, out):
        doc = new
        for _n, step in fu.way_back(list(enumerate(steps))):
            verdict = fu.take_back(doc, step)
            assert verdict.state == "back", (step, verdict.reason)
            doc = verdict.doc
        assert doc == old
