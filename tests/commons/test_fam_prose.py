"""«Does this text read as if a machine had written it?»: the rules, their Node twin and what is done with the answer."""

from __future__ import annotations

import importlib.util
import json
import sys
import time

import pytest

from hoard_link import fam_prose
from tests.commons.jsrun import ROOT, load_vectors, run_js

CASES = load_vectors("prose")
NAMES = [c["name"] for c in CASES]


def seen(case):
    return fam_prose.check(case["text"], genre=case["genre"], lang=case["lang"])


@pytest.mark.parametrize("case", CASES, ids=NAMES)
def test_each_text_gets_the_answer_it_should(case):
    got = seen(case)
    ids = {f["id"] for f in got["findings"]}
    assert set(case.get("ids", ())) <= ids
    assert not ids & set(case.get("lacks", ()))
    if case.get("clean"):
        assert [f["quote"] for f in got["findings"] if f["grade"] != "note"] == []
    if "verdict" in case:
        assert got["verdict"] == case["verdict"]
    if "fixed" in case:
        assert fam_prose.fix(case["text"], got)["text"] == case["fixed"]
    for f in got["findings"]:
        assert case["text"][f["start"]:f["end"]] == f["quote"] and f["why"] and f["hint"]


def test_node_gives_the_same_answers():
    calls = [{"fn": "check", "args": [c["text"]], "opts": {"genre": c["genre"], "lang": c["lang"]}} for c in CASES]
    for case, theirs in zip(CASES, run_js("prose.js", calls)):
        ours = seen(case)
        ours.pop("ms"), theirs.pop("ms")
        if any(ord(c) > 0xFFFF for c in case["text"]):       # a JavaScript string counts these characters twice
            for f in ours["findings"] + theirs["findings"]:
                f.pop("start"), f.pop("end"), f.pop("fix", None)
        assert json.loads(json.dumps(ours)) == theirs, case["name"]
    fixes = run_js("prose.js", [{"fn": "fix", "args": [c["text"], None, {"genre": c["genre"], "lang": c["lang"]}]} for c in CASES if c["genre"] not in ("line", "gesture")])
    wanted = [fam_prose.fix(c["text"], genre=c["genre"], lang=c["lang"])["text"] for c in CASES if c["genre"] not in ("line", "gesture")]
    assert [f["text"] for f in fixes] == wanted


def test_fixing_twice_changes_nothing_more():
    for case in CASES:
        once = fam_prose.fix(case["text"], genre=case["genre"], lang=case["lang"])["text"]
        assert fam_prose.fix(once, genre=case["genre"], lang=case["lang"])["text"] == once


def test_the_same_words_weigh_differently_in_a_report_and_in_a_novel():
    text = "El valle se cerraba al fondo, permitiendo apenas el paso de un carro. " * 3
    grade = lambda genre: {f["grade"] for f in fam_prose.check(text, genre=genre, lang="es")["findings"] if f["id"] == "gerund-tail"}  # noqa: E731
    assert grade("report") == {"check"} and grade("novel") <= {"note", "check"}
    assert fam_prose.check("—No es una casa, es una ruina —dijo Marta.", genre="novel", lang="es")["counts"]["check"] <= 1
    assert fam_prose.genre_of("Novela") == "novel" and fam_prose.genre_of("README") == "docs" and fam_prose.genre_of("algo") == "general"


def test_an_agent_corrects_itself_at_most_twice_and_never_loses_a_figure():
    text = next(c for c in CASES if c["name"] == "assistant answer")["text"] + "\n\nCuesta 120 euros."
    asked = []

    def worse(now, advice):
        asked.append(advice)
        return now + "\n\nEn conclusión, no es solo una técnica, es un viaje."
    done = fam_prose.polish(text, worse, genre="essay", lang="es")
    assert len(asked) == 2 and "«" in asked[0] and not any(r.get("kept") for r in done["rounds"])

    def loses(now, advice):
        return now.replace("120 euros", "poco dinero")
    assert "120" in fam_prose.polish(text, loses, genre="essay", lang="es")["text"]

    def good(now, advice):
        return ("La meditación baja el pulso y mejora el sueño en dos de cada tres estudios. Los que la dejan antes de un mes no notan nada. Hace falta un cuarto de hora al día, una silla y que no suene el teléfono.\n\n"
                "Quien la practica duerme antes y se despierta menos veces, según los diarios que llevaron los pacientes durante el invierno. No quita el dolor de espalda, aunque tres de ellos dijeron que lo llevaban mejor.\n\n"
                "El grupo de los martes se junta en la biblioteca, a las siete, con una profesora que viene de Teruel. Se apunta uno en el mostrador. Hay ocho plazas y casi siempre sobra alguna en enero, cuando la gente deja lo que empezó en Año Nuevo. Cuesta 120 euros.")
    done = fam_prose.polish(text, good, genre="essay", lang="es")
    assert done["seen"]["verdict"] == "clean" and done["changed"] and len(done["rounds"]) == 2
    broken = fam_prose.polish(text, lambda *_: 1 / 0, genre="essay", lang="es")
    assert "ZeroDivisionError" in broken["rounds"][-1]["error"] and broken["text"]


def test_a_chapter_takes_milliseconds():
    text = "\n\n".join(c["text"] for c in CASES if c["genre"] == "novel" and c["lang"] == "es") * 6
    fam_prose.check(text, genre="novel", lang="es")
    began = time.perf_counter()
    assert fam_prose.check(text, genre="novel", lang="es")["words"] > 2500
    assert time.perf_counter() - began < 0.6


def test_the_generated_files_are_fresh_and_every_rule_explains_itself():
    spec = importlib.util.spec_from_file_location("build_prose_data", ROOT / "scripts" / "build_prose_data.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        assert module.main(["--check"]) == 0, "run python scripts/build_prose_data.py"
    finally:
        sys.modules.pop(spec.name, None)
    for r in fam_prose.rules():
        assert all(r["why"].values()) and all(r["hint"].values()) and r["grades"]


def test_the_command_line(tmp_path, capsys):
    page = tmp_path / "carta.md"
    page.write_text("Espero que este correo te encuentre bien. Te mando la factura.", encoding="utf-8")
    assert fam_prose.main([str(page), "-g", "mail"]) == 1
    assert "FALTA open-mail" in capsys.readouterr().out
    fam_prose.main([str(page), "-g", "mail", "--fix"])
    assert capsys.readouterr().out == "Te mando la factura."


def test_a_mark_stays_inside_its_paragraph():
    text = "El cartero no era solo un cartero, sino un puente entre dos orillas.\n\nEs tarde. Era martes.\n\nNo es un río.\n\nEs un camino."
    for found in fam_prose.check(text, genre="novel", lang="es")["findings"]:
        assert "\n" not in found["quote"], found
    assert any(f["id"] == "contrast" for f in fam_prose.check(text, genre="novel", lang="es")["findings"])


def test_a_verb_of_saying_counts_only_beside_what_is_said():
    text = ("Nora soltó el aire y abrió la carpeta.\n\n—Son tres recibos —susurró—. El último está sin pagar.\n\n—Ya —murmuró él.\n\n—Pues págalo —espetó Nora.\n\n"
            "Él exclamó: «¡No me hables así, por favor!»\n\nDespués soltó la carpeta. Nadie había declarado el piso.")
    said = [f["quote"] for f in fam_prose.check(text, genre="novel", lang="es", min="note")["findings"] if f["id"] == "said"]
    assert said == ["susurró", "murmuró", "espetó", "exclamó"]
