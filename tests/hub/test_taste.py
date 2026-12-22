"""What the person keeps and discards: found in made-up histories with hidden preferences, told, measured and corrected.

The histories go through the real stores of the apps (:mod:`hoard_link.fam_proposals`): opened, decided, taken back.
"""

from __future__ import annotations

import random
import time

import pytest

from hoard_link import fam_proposals as fp
from hoard_link.hub import taste_learn as learner
from hoard_link.hub import taste_traits as reader

from . import _taste_world as made_up
from ._hub_fakes import http, make_hub, serve, ui_headers

APPS = list(made_up.AGENTS)
KINDS = {"writer": "chapter", "cicero": "deck", "ledger": "account", "cook": "recipe", "kafka": "document", "vitruvius": "page"}


class Family:
    """A Hub with the stores of six stopped apps."""

    def __init__(self, tmp_path):
        self.hub = make_hub(tmp_path, [], extra_apps=APPS)
        self.docs, self.at, self.stores, self.n = {}, [time.time()], {}, 0
        for app in APPS:
            p = fp.Proposals(self.hub.get(app).data_dir, app=app, emit=lambda t, d: None, clock=lambda: self.at[0])
            p.kind(KINDS[app], load=lambda _c, i: self.docs.get(i), apply=self.apply, label=self.label)
            self.stores[app] = p
        self.taste = self.hub.facet("taste")

    def apply(self, _ctx, ref, value):
        self.docs[ref.id] = fp.place_in(self.docs[ref.id], ref.parts, value, ref.after)

    @staticmethod
    def label(_doc, path):
        parts = fp.split_path(path)
        return f"Diapositiva 3 · {parts[-1]}" if parts[0] == "slides" and len(parts) == 3 else ""

    def close(self):
        for p in self.stores.values():
            p.close()
        self.hub.close()

    def prepare(self, batch):
        """The thing a proposal is about, with the values its changes start from, and those changes as an agent sends them."""
        doc, sent, sure = {}, [], []
        for e in batch:
            c, parts = e.change, e.change["path"].split("/")
            if c["before"] == c["after"]:
                continue
            if c.get("anchor"):
                text, holder = c["before"], doc
                if len(parts) == 3:
                    holder = next((s for s in doc.setdefault("slides", []) if s["id"] == parts[1]), None)
                    if holder is None:
                        holder = {"id": parts[1]}
                        doc["slides"].append(holder)
                if text in holder.get(parts[-1], ""):
                    continue
                holder[parts[-1]] = (holder.get(parts[-1], "") + "\n" + text).strip()
                sent.append({"path": c["path"], "quote": text, "after": c["after"]})
            elif len(parts) == 1:
                if parts[0] in doc:
                    continue
                doc[parts[0]] = c["before"]
                sent.append({"path": c["path"], "after": c["after"]})
            elif c["op"] == "insert":
                doc.setdefault("slides", [])
                sent.append({"path": c["path"], "op": "insert", "after": {**c["after"], "id": parts[-1]}, "position": {"after": None}})
            elif c["op"] == "delete":
                doc.setdefault("slides", []).append({**c["before"], "id": parts[-1]})
                sent.append({"path": c["path"], "op": "delete"})
            elif parts[-1] == "@after":
                continue
            else:
                rows = doc.setdefault(parts[0], [])
                if any(r["id"] == parts[1] for r in rows):
                    continue
                rows.append({"id": parts[1], parts[-1]: c["before"]})
                sent.append({"path": c["path"], "after": c["after"], "split": False})
            sure.append(e)
        return doc, sent, sure

    def play(self, edits):
        """Put a history through the stores, as agents and the person would have."""
        groups = {}
        for e in edits:
            groups.setdefault(e.proposal, []).append(e)
        for batch in groups.values():
            doc, sent, batch = self.prepare(batch)
            if not sent:
                continue
            self.n += 1
            p, self.at[0] = self.stores[batch[0].app], batch[0].ts
            self.docs[str(self.n)] = doc
            made = p.open(f"hoard://{batch[0].app}/{KINDS[batch[0].app]}/{self.n}", "Mejóralo", agent="faustus", changes=sent)
            p.ready(made["id"])
            ids = [c["id"] for c in made["changes"]]
            assert len(ids) == len(batch)
            p.decide(made["id"], keep=[i for i, e in zip(ids, batch) if e.kept], discard=[i for i, e in zip(ids, batch) if not e.kept])
        self.at[0] = time.time()


@pytest.fixture
def family(tmp_path, monkeypatch):
    count = iter(range(1, 10**6))                                           # the same proposals go without preferences every time
    monkeypatch.setattr(fp, "new_ulid", lambda: f"P{next(count):06d}")
    f = Family(tmp_path)
    yield f
    f.close()


def world(seed, **more):
    return made_up.make_world(seed, now=time.time() - 3600, **more)


def test_it_finds_what_was_hidden_in_the_stores_and_makes_nothing_up(family):
    names = ["adverbios fuera en la novela", "no añadir diapositivas", "no subir cantidades en recetas", "sin sombras"]
    w = world(7, names=names, proposals=260)
    family.play(w.edits)
    family.taste.gather()                                                   # some may have been read already, on its own: what counts is that all are in
    assert family.taste.db.one("SELECT COUNT(DISTINCT app || '/' || proposal) AS n FROM cases")["n"] > 200
    family.taste.learn()
    told = [p for p in family.taste.list()["preferences"] if p["state"] == "active"]
    assert len(told) >= 3
    scopes = [(p["trait"], p["lean"], tuple(x for x in (p["app"], p["kind"], p["field"]) if x)) for p in told]
    for trait, lean, scope in scopes:
        assert any(made_up.matches(t, trait, lean, scope) or made_up.near(t, trait, lean, scope) for t in w.tastes), scopes
    found = {t.name for t in w.tastes if any(made_up.matches(t, *s) for s in scopes)}
    assert len(found) >= 3, (found, scopes)
    one = next(p for p in told if p["trait"] == "mente+")
    assert one["say"]["es"] == "No añadir adverbios en -mente" and one["place"] == {"es": "Writer, capítulo, texto", "en": "Writer, chapter, text"}
    whole = family.taste.preference(one["id"])
    assert len(whole["cases"]) >= 8 and all("mente" in str(c["after"]) for c in whole["cases"]) and whole["cases"][0]["open"].startswith("hoard://writer/chapter/")
    assert sum(not c["accepted"] for c in whole["cases"]) > 0.7 * len(whole["cases"])
    assert family.taste.gather() == 0                                       # nothing new: the stores are not read again


def test_someone_without_preferences_gets_none(family):
    family.play(world(11, tastes=0, proposals=220).edits)
    family.taste.gather()
    family.taste.learn()
    assert [p for p in family.taste.list()["preferences"] if p["state"] == "active"] == []


def test_many_histories(request):
    """Over many people: most of what can be seen is found, and one with no preferences is told he has some very rarely."""
    def cases(w):
        out = []
        for i, e in enumerate(w.edits):
            t = frozenset(reader.traits(e.change))
            out.append(learner.Case(str(i), e.app, e.kind, reader.field_of(e.change["path"], e.change["op"]), e.proposal, e.ts, e.kept,
                                    t if e.kept else frozenset(), frozenset() if e.kept else t))
        return out

    clear = found = told = invented = 0
    for seed in range(3000, 3012):
        w = world(seed)
        got = learner.learn(cases(w), now=w.now)
        told += len(got)
        invented += sum(1 for f in got if not any(made_up.near(t, f.trait, f.lean, f.scope) or made_up.matches(t, f.trait, f.lean, f.scope) for t in w.tastes)
                        and not f.trait.startswith("word"))
        for t in w.tastes:
            if t.seen and sum(t.applies(e) for e in w.edits) >= 40:
                clear += 1
                found += any(made_up.matches(t, f.trait, f.lean, f.scope) for f in got)
    assert found >= 0.6 * clear > 0 and invented <= 2, (found, clear, invented, told)
    nobody = sum(len(learner.learn(cases(world(s, tastes=0)), now=time.time())) for s in range(4000, 4012))
    assert nobody <= 1


def _writer_history(family, seed=21, proposals=120):
    w = world(seed, names=["adverbios fuera en la novela"], proposals=proposals)
    family.play([e for e in w.edits if e.app in ("writer", "ledger")])
    family.taste.gather()
    family.taste.learn()
    return next(p for p in family.taste.list()["preferences"] if p["trait"] == "mente+")


def test_an_agent_is_told_before_and_warned_while_it_can_still_change_it(family):
    one = _writer_history(family)
    got = family.taste.brief({"uri": "hoard://writer/chapter/9"})
    lines = got["text"].splitlines()
    assert one["id"] in got["preferences"] and lines[0].startswith("Lo que la persona conserva") and any(line.startswith("- No añadas adverbios en -mente (descartó ") for line in lines)
    assert len(got["text"]) < 900
    assert family.taste.brief({"uri": "hoard://ledger/account/a1"})["text"] == ""       # not its business
    assert "do not add adverbs" in family.taste.brief({"app": "writer", "kind": "chapter", "lang": "en"})["text"].lower()
    seen = family.taste.look({"uri": "hoard://writer/chapter/9", "changes": [
        {"n": 1, "path": "text", "before": "La casa olía a pan.", "after": "La casa olía intensamente a pan.", "anchor": {"quote": "x"}},
        {"n": 2, "path": "text", "before": "La casa olía a pan.", "after": "La casa huele a pan.", "anchor": {"quote": "x"}}]})
    assert [n["changes"] for n in seen["notes"]] == [[1]] and "que añaden adverbios en -mente" in seen["notes"][0]["text"]


def test_the_person_corrects_pauses_deletes_and_writes(family):
    one = _writer_history(family)
    taste = family.taste
    assert taste.edit(one["id"], {"text": "Ni un adverbio en -mente fuera del diálogo"})["say"]["es"].startswith("Ni un adverbio")
    assert "Ni un adverbio" in taste.brief({"uri": "hoard://writer/chapter/9"})["text"]
    taste.edit(one["id"], {"state": "paused"})
    assert "adverbio" not in taste.brief({"uri": "hoard://writer/chapter/9"})["text"]
    taste.edit(one["id"], {"state": "deleted"})
    taste.learn()                                                           # the cases are still there and it does not come back
    assert taste.preference(one["id"])["state"] == "deleted" and sum(p["trait"] == "mente+" and p["state"] == "active" for p in taste.list()["preferences"]) == 0
    mine = taste.write({"text": "  Una idea por   diapositiva ", "app": "cicero", "kind": "deck"})
    assert mine["text"] == "Una idea por diapositiva" and mine["expires_at"] is None
    assert taste.brief({"uri": "hoard://cicero/deck/1"})["text"].endswith("- Una idea por diapositiva")
    assert taste.write({"text": "Una idea por diapositiva", "app": "cicero", "kind": "deck"})["id"] == mine["id"]
    assert taste.write({"text": " "})["ok"] is False and taste.edit("zz", {})["status"] == 404


def test_what_is_taken_back_counts_and_what_an_agent_decides_does_not(family):
    p = family.stores["writer"]
    family.docs["1"] = {"text": "La casa olía a pan. Marta cerró la puerta."}
    made = p.open("hoard://writer/chapter/1", "Mejora", changes=[{"path": "text", "quote": "La casa olía a pan.", "after": "La casa olía claramente a pan."},
                                                                 {"path": "text", "quote": "Marta cerró la puerta.", "after": "Marta cerró la puerta despacio."}])
    pid = made["id"]
    p.ready(pid)
    p.decide(pid, keep=[1])
    p.decide(pid, keep=[2], by="un agente")
    p.undo(pid, [1])
    family.taste.gather()
    rows = family.taste.db.query("SELECT id, verdict, against FROM cases")
    assert [(r["id"], r["verdict"]) for r in rows] == [(f"{pid}-1", "undone")] and "mente+" in rows[0]["against"]


def test_a_change_of_mind_is_noticed(family):
    w = world(31, names=["adverbios fuera en la novela"], proposals=200, days=300)
    for e in w.edits:
        if "adverb" in e.did and e.app == "writer" and e.ts > w.now - 60 * 86400:
            e.kept = True
    family.play([e for e in w.edits if e.app == "writer"])
    family.taste.gather()
    family.taste.learn()
    assert [p for p in family.taste.list()["preferences"] if p["trait"] == "mente+" and p["lean"] == "discard" and p["state"] == "active"] == []


@pytest.mark.parametrize("listens", [True, False])
def test_it_measures_whether_it_helps(family, listens):
    """An agent that listens gets more kept, and the difference shows against the proposals that went without; with one that does
    not listen it does not claim any."""
    _writer_history(family, seed=41, proposals=160)
    rng, taste, hidden = random.Random(5), family.taste, [t for t in made_up.TASTES if t.name == "adverbios fuera en la novela"]
    p = family.stores["writer"]
    for i in range(110):
        batch = made_up.writer(rng)
        family.at[0] = time.time()
        for e in batch:
            made_up.decide(e, hidden, 0.65, rng.gauss(0, 0.5), 0.95, rng)
        doc, sent, batch = family.prepare(batch)
        if len(batch) < 2:
            continue
        family.docs[f"n{i}"] = doc
        made = p.open(f"hoard://writer/chapter/n{i}", "Otra pasada", changes=sent)
        said = taste.brief({"uri": made["uri"], "proposal": made["id"]})
        notes = taste.look({"uri": made["uri"], "proposal": made["id"], "changes": made["changes"]})["notes"]
        against = {n for note in notes for n in note["changes"]}
        assert bool(said["preferences"]) or not against                     # nothing is said to those that go without
        ids = {c["n"]: c["id"] for c in made["changes"]}
        if listens:
            for n in against:
                p.db.execute("DELETE FROM changes WHERE id = ?", (ids[n],))
        left = [(ids[n], e) for n, e in enumerate(batch, 1) if not (listens and n in against)]
        if left:
            p.decide(made["id"], keep=[i for i, e in left if e.kept], discard=[i for i, e in left if not e.kept])
    taste.gather()
    got = taste.measure()
    assert got["against"] == "without" and got["without"]["proposals"] >= 10 and got["told"]["proposals"] > 2 * got["without"]["proposals"]
    if listens:
        assert got["told"]["share"] > got["without"]["share"] + 0.05 and got["better"] is not False
        effect = next(p["effect"] for p in taste.list()["preferences"] if p["trait"] == "mente+")
        assert effect["with_it"] == 0 and effect["before_with_it"] > 10
    else:
        assert got["better"] is None


def test_decisions_from_elsewhere_and_the_routes(family):
    server = serve(family.hub)
    try:
        url, page = family.hub.config.url, ui_headers(family.hub)
        assert http(url + "/api/taste")[0] == 401
        body = {"app": "faustus", "proposal": "p_1", "title": "Memoria", "cases": [
            {"id": 1, "uri": "hoard://faustus/document/9", "path": "text", "before": "Uno.", "after": "Uno, además.", "verdict": "discarded", "why": "sobra"}]}
        assert http(url + "/api/taste/cases", body, page)[1] == {"ok": True, "cases": 1}
        assert http(url + "/api/taste/cases", {**body, "cases": [{"verdict": "quizá"}]}, page)[0] == 400
        told = http(url + "/api/taste/brief?uri=hoard://faustus/document/9", headers=page)[1]
        assert told["text"].endswith("- Al descartar dijo: «sobra»")
        made = http(url + "/api/taste", {"text": "Sin emojis"}, page)[1]
        assert http(url + f"/api/taste/{made['id']}", headers=page)[1]["place"]["es"] == "Todas las apps"
        assert http(url + f"/api/taste/{made['id']}", {"state": "deleted"}, page)[1]["state"] == "deleted"
        assert http(url + "/api/taste/settings", {"compare": False}, page)[1]["settings"] == {"learn": True, "tell": True, "compare": False}
        assert http(url + "/api/taste/cases", {**body, "cases": []}, page)[1]["cases"] == 0
        assert http(url + "/api/taste", headers=page)[1]["cases"]["total"] == 0
        from hoard_link.hub import tools
        assert tools.call(family.hub, "hub_taste_edit", {"text": "Frases cortas", "uri": "hoard://writer/chapter/3"})["kind"] == "chapter"
        assert tools.call(family.hub, "hub_taste", {"uri": "hoard://writer/chapter/8"})["text"].endswith("- Frases cortas")
        assert tools.call(family.hub, "hub_taste", {})["preferences"][0]["do"]["es"] == "Frases cortas"
    finally:
        server.shutdown()


@pytest.mark.parametrize("change, has, not_", [
    ({"path": "text", "before": "La casa olía a pan.", "after": "La casa olía claramente a pan.", "anchor": {}}, {"mente+"}, {"word_in", "longer"}),
    ({"path": "text", "before": "He walked home.", "after": "He walked home slowly.", "anchor": {}}, {"mente+"}, set()),
    ({"path": "text", "before": "La mente de Ana.", "after": "La mente clara de Ana.", "anchor": {}}, {"word_in"}, {"mente+"}),
    ({"path": "text", "before": "Paró el tren y bajó.", "after": "Paró el tren. Bajó.", "anchor": {}}, {"splits"}, {"shorter"}),
    ({"path": "text", "before": "Se fue andando, sin más.", "after": "Se fue, sin más, andando como un viejo.", "anchor": {}}, {"simile+"}, set()),
    ({"path": "text", "before": "Comio en casa.", "after": "Comió en casa.", "anchor": {}}, {"spelling"}, {"swap", "rewrite"}),
    ({"path": "text", "before": "Se fue.", "after": "¡Se fue!", "anchor": {}}, {"exclam+"}, {"spelling"}),
    ({"path": "slides/01AB/body", "before": "Uno\nDos\nTres\nCuatro", "after": "Uno"}, {"lines<=1"}, {"lines>=4"}),
    ({"path": "rows/12/amount", "before": 19.99, "after": 20}, {"up", "round"}, {"far"}),
    ({"path": "rows/12/category", "before": None, "after": "Ocio"}, {"fills", "sets:Ocio"}, {"overwrites"}),
    ({"path": "due", "before": "2026-12-01", "after": "2026-12-20"}, {"later"}, {"earlier"}),
    ({"path": "color", "before": "#3b6ea5", "after": "#0a7cff"}, {"vivid"}, {"muted"}),
    ({"path": "html", "before": '<a style="border-radius: 4px">Ver</a>', "after": '<a style="border-radius: 16px; box-shadow: 0 8px 30px #0005">Ver</a>', "anchor": {}},
     {"rounder", "shadow+"}, {"figures+", "longer", "squarer"}),
    ({"op": "insert", "path": "slides/n1", "after": {"id": "n1", "title": "Uno"}}, {"op:insert"}, set()),
    ({"op": "call", "tool": "slide_generate"}, {"tool:slide_generate"}, set()),
])
def test_traits_are_what_can_be_seen(change, has, not_):
    got = set(reader.traits(change))
    assert has <= got and not not_ & got, got
    for key in got:
        said = reader.words(key)
        assert said["es"]["do"] != key and said["en"]["dont"].startswith("do not")
