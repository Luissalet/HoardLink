"""What is the person's work, what a robot gathers or a machine logs, and the words that name nothing (own_things.py)."""

from __future__ import annotations

import pytest

from hoard_link.hub import own_things as own
from hoard_link.hub.desk_ideas import groups


def test_what_a_robot_gathers_and_what_a_machine_logs_are_told_by_their_titles():
    assert own.kind_apart(500, 500, 460) == "found" and own.kind_apart(4, 4, 4) == "" and own.kind_apart(3, 3, 0, gathered=True) == "found"
    assert own.kind_apart(89, 9, 0, type_="text") == "log" and own.kind_apart(56, 5, 0, type_="deadline") == "" and own.kind_apart(145, 120, 0) == ""


@pytest.mark.parametrize("title, summary, said", [
    ("https://x.example/someone/status/211", "Leído en Chrome (09-11). Craft Anything (github.example/a/craft-anything), a tool.", "Craft Anything, a tool"),
    ("https://x.example/someone/status/211", "", "someone, x.example"), ("https://www.site.example/", "", "site.example"), ("A chapter", "Read it.", "A chapter")])
def test_an_address_is_called_by_what_is_said_of_it(title, summary, said):
    assert own.title_of(title, summary) == said


def test_a_label_a_network_or_a_shop_names_nothing():
    billed = own.issuers([{"type": "document", "title": "Vadillo Pets S.L.U., Factura, 26A11", "summary": ""}, {"type": "expense", "title": "Frutas Olmo", "summary": "12 €"},
                          {"type": "document", "title": "Luz, más luz", "summary": "Ensayo"}])
    assert billed == {"vadillo pets s l u", "frutas olmo"}
    for bad in ("Fin de la garantía", "Instagram", "X", "Vadillo Pets S", "Frutas Olmo", "tienda.com", "Factura", "Otra Casa S.L.", "2026"):
        assert own.names_nothing(bad, billed), bad
    for good in ("La sal y el faro", "Reforma de la cocina", "Exámenes de julio", "Luz"):
        assert not own.names_nothing(good, billed), good


def _papers(titles, app="study", kind="document"):
    return [{"uri": f"hoard://{app}/{kind}/{i}", "app": app, "kind": kind, "type": "document", "title": t, "made_from": None} for i, t in enumerate(titles)]


def test_a_project_is_named_by_what_its_things_are():
    exams = _papers([f"examen {d} julio modelo {m} {how}" for d in (13, 14, 15) for m in "ABCDE" for how in ("resuelto", "en blanco", "resuelto Ana")])
    others = _papers([f"Apunte suelto {w}" for w in "uno dos tres cuatro cinco seis siete".split()], app="notes")
    found = groups(exams + others)
    assert [f["title"] for f in found][:1] == ["Exámenes de julio"] and len(found[0]["uris"]) == 45
    assert not {"Resuelto", "Blanco", "Modelo"} & {f["title"] for f in found}
    rain = _papers(["La cartógrafa bajo la lluvia · Montaje 1", "La cartógrafa bajo la lluvia · plano 2", "Letra de la cartógrafa bajo la lluvia", "La cartógrafa bajo la lluvia, voz", "Retrato de la cartógrafa"])
    assert [f["title"] for f in groups(rain)] == ["La cartógrafa bajo la lluvia"]
    assert groups(_papers([f"Pablo vs {w}" for w in "Ana Eva Leo Noa Pau Sol".split()])) == [] == groups(_papers([f"Draw the person shown, {w}" for w in "uno dos seis diez once doce".split()]))
    assert groups(_papers([f"background removed: Leo Paz {w}" for w in "uno dos seis diez once doce".split()], "film", "asset")) == []
    assert groups(_papers([f"Somebody and the left hand {w}" for w in "uno dos seis diez once doce".split()], "film", "asset")) == []
    assert groups(_papers([f"Tienda Olmo S.L., Factura, {n}" for n in ("AB", "CD", "EF", "GH", "IJ")])) == []


def test_only_what_is_being_worked_on_is_a_matter(hub, monkeypatch):
    import json
    back = hub.facet("coming_back")
    now, day = back.clock(), 86400
    rows = {f"hoard://{a}/{k}/{i}": {"uri": f"hoard://{a}/{k}/{i}", "app": a, "kind": k, "type": t, "title": title, "summary": "", "project": None, "apart": apart, "updated": None}
            for i, (a, k, t, title, apart) in enumerate([("writer", "chapter", "text", "La sal y el faro, 1", ""), ("daguerre", "photo", "image", "El faro", ""), ("kafka", "paper", "document", "Olmo S.L., Factura, 1", ""),
                                                        ("kafka", "paper", "document", "Olmo S.L., Factura, 2", ""), ("darwin", "source", "link", "Alguien en Instagram", "found"), ("writer", "chapter", "text", "Reforma", "")])}
    u = list(rows)
    monkeypatch.setattr(back, "things", lambda: rows)
    back._edited = {u[5]: {int(now // day), int(now // day) - 3}}
    for key, name, named, members in (("a", "La sal y el faro", 0, u[:2]), ("b", "Olmo", 0, u[2:4]), ("c", "Instagram", 0, [u[4], u[0]]), ("d", "Reforma de casa", 0, [u[5]]), ("e", "Capítulos sueltos", 0, [u[0]]), ("f", "Olmo", 1, u[2:4])):
        back.db.execute("INSERT INTO matters(id, name, named, created, heat, last, members, words) VALUES (?,?,?,?,?,?,?,?)", (key, name, named, now, 5, now, json.dumps({m: [1, "words"] for m in members}), "{}"))
    back._live = None
    assert {m["id"] for m in back.matters(limit=9)["matters"]} == {"a", "d", "f"}                 # two apps, gone back to on two days, named by hand
