"""A writer's voice: worked out from their texts, told apart from another's, and asked for."""

from __future__ import annotations

import json

import pytest

from hoard_link import fam_prose, fam_voice
from tests.commons.jsrun import run_js

DRY = ("El hombre llegó con barro en las botas|Mi padre apagó la radio|Nadie dijo nada|La mula estaba suelta otra vez|Contó los sacos y faltaba uno|Se fue antes de comer|Hacía viento|El perro no ladró|"
       "Ella cerró la puerta con la cadera porque traía las manos ocupadas|Sacó del cajón la escritura y la puso encima del hule|Preguntó por el pozo|No quiso café|Aquel invierno se helaron las tuberías y "
       "hubo que traer el agua de casa de mi tía|El cura vendió el burro|Tardaron dos días en encontrarlo|Estaba detrás del horno").split("|")
TALK = ("Siéntese|De pie oigo igual|¿Y la encina?|Ya no está|Pues mal vamos|Eso dígaselo a su hermano|No me toque los papeles|Mañana vuelvo|Aquí nadie ha firmado nada").split("|")
WIDE = ("Considérese, por otra parte, que la inquietud de aquellos años no nacía de la escasez, sino de una abundancia mal repartida que cada cual, a su manera, procuraba disimular|Era, en suma, una casa de muchas "
        "ventanas; pero ninguna daba al sitio que importaba|Mi tía, que había leído demasiadas novelas francesas, atribuía al clima lo que solo era pereza|Yo escuchaba; yo callaba; yo tomaba nota de cada gesto con una "
        "devoción que hoy me parece ridícula|¡Cuántas tardes perdidas en aquel salón, entre retratos de antepasados que, bien mirado, tampoco habían hecho gran cosa!|Se hablaba de política; se hablaba, sobre todo, de "
        "los que hablaban de política").split("|")


def dry(seed: int, paragraphs: int = 26) -> str:
    out, k = [], seed
    for p in range(paragraphs):
        if p % 3 == 2:
            out.append("—" + TALK[k % len(TALK)].rstrip("?") + ("?" if TALK[k % len(TALK)].endswith("?") else ".") + (" —dijo." if k % 5 == 0 else ""))
            k += 7
            continue
        size = 3 + (k + p) % 4
        out.append(" ".join(DRY[(k * 5 + i * 3 + p) % len(DRY)] + "." for i in range(size)))
        k += 3
    return "\n\n".join(out)


def wide(seed: int, paragraphs: int = 9) -> str:
    return "\n\n".join(" ".join((s := WIDE[(seed + p * 2 + i * 5) % len(WIDE)]) + ("" if s.endswith("!") else ".") for i in range(4)) for p in range(paragraphs))


@pytest.fixture(scope="module")
def mine():
    return fam_voice.profile([{"text": dry(i), "title": f"Capítulo {i}"} for i in range(1, 13)], name="Novela", genre="novela")


def test_the_profile_says_how_they_write(mine):
    assert mine["lang"] == "es" and mine["genre"] == "novel" and mine["enough"] and mine["texts"] == 12
    assert mine["traits"]["sentence"]["mean"] < 9 and mine["traits"]["semicolon"]["mean"] == 0 and mine["marks"] == {"—": mine["marks"]["—"]}
    assert mine["examples"] and all(40 <= e["words"] <= 190 for e in mine["examples"]) and mine["examples"][0]["title"].startswith("Capítulo")
    told = fam_voice.brief(mine, about="una discusión con el vecino")["text"]
    for piece in ("con la voz de Novela", "Sin punto y coma.", "Sin exclamaciones.", "Abre los diálogos con raya.", "<<<", "no copies sus frases"):
        assert piece in told
    assert len(fam_voice.brief(mine, max=1500)["text"]) <= 1500


def test_their_own_pages_are_near_and_another_writers_are_far(mine):
    own, other = fam_voice.distance(dry(40), mine), fam_voice.distance(wide(3), mine)
    assert own["verdict"] == "near" and other["verdict"] == "far" and own["total"] < 1 < other["total"]
    assert {"sentence", "semicolon"} <= {t["id"] for t in other["traits"]} and "Sus frases tienen" in next(t["why"] for t in other["traits"] if t["id"] == "sentence")
    places = {s["id"] for s in other["sites"]}
    assert {"longer", "semicolon", "exclaim"} <= places
    for s in other["sites"]:
        assert wide(3)[s["start"]:s["end"]] == s["quote"]
    assert fam_voice.distance("Hola.", mine)["verdict"] == "short"


def test_a_check_with_a_voice_marks_where_it_leaves_it(mine):
    seen = fam_prose.check(wide(3), genre="novel", voice=mine)
    assert any(f["group"] == "voice" and f["id"] == "voice-semicolon" and f["hint"] for f in seen["findings"])
    assert not any(f["group"] == "voice" for f in fam_prose.check(dry(40), genre="novel", voice=mine)["findings"])


def test_a_letter_keeps_its_greeting_and_its_goodbye():
    letters = [f"Hola, Marta:\n\nTe mando el presupuesto {i}. Son {i * 37} euros con la instalación, y el técnico puede ir el jueves por la mañana o el lunes siguiente. Si os viene mejor el lunes, dímelo antes del "
               "miércoles, que es cuando cierra la agenda del taller y luego no hay quien lo mueva. Lo del grifo lo dejo fuera porque no me han contestado del almacén, que esta semana andan de inventario y no cogen el "
               "teléfono ni a la de tres.\n\nUn abrazo,\nTomás" for i in range(1, 15)]
    voice = fam_voice.profile(letters, name="Correo", genre="correo")
    told = fam_voice.brief(voice)["text"]
    assert voice["greetings"] == ["Hola, …:"] and voice["farewells"] == ["Un abrazo,"] and "Saluda así: Hola, …:" in told and "Se despide así: Un abrazo," in told
    assert "tomás" not in [w for w, *_ in voice["favourites"]]


def same(ours, theirs, at=""):
    if isinstance(ours, (int, float)) and not isinstance(ours, bool):
        assert abs(ours - theirs) <= 2e-3 * max(1, abs(ours)), (at, ours, theirs)
    elif isinstance(ours, dict):
        assert list(ours) == list(theirs), at
        for k in ours:
            same(ours[k], theirs[k], f"{at}.{k}")
    elif isinstance(ours, list):
        assert len(ours) == len(theirs), at
        for i, (a, b) in enumerate(zip(ours, theirs)):
            same(a, b, f"{at}[{i}]")
    else:
        assert ours == theirs, at


def test_node_works_out_the_same_voice(mine):
    texts = [{"text": dry(i), "title": f"Capítulo {i}"} for i in range(1, 13)]
    page = wide(3)
    theirs, far, told = run_js("prose-voice.js", [{"fn": "profile", "args": [texts, {"name": "Novela", "genre": "novela"}]}, {"fn": "distance", "args": [page, mine]},
                                                  {"fn": "brief", "args": [mine, {"about": "una discusión con el vecino"}]}])
    same(json.loads(json.dumps(mine)), theirs, "profile")
    same(json.loads(json.dumps(fam_voice.distance(page, mine))), far, "distance")
    assert told["text"] == fam_voice.brief(mine, about="una discusión con el vecino")["text"]


def test_short_messages_are_read_together():
    names, things = ("Ana", "Pedro", "Lola", "Nuria"), ("el presupuesto", "las fotos", "la factura", "el plano", "las llaves")
    mails = [f"Hola, {names[n % 4]}:\n\nTe paso {things[n % 5]} de la semana {n}. Falta una firma, la pido mañana. Si te viene mal, lo dejamos para el jueves.\n\nUn abrazo,\nMarta" for n in range(40)]
    voice = fam_voice.profile(mails, name="Correo", genre="mail", examples=0)
    assert voice["texts"] == 40 and voice["words"] > 800 and voice["enough"] and voice["examples"] == []
    assert voice["farewells"] == ["Un abrazo,"] and voice["greetings"] == ["Hola, …:"]
    theirs, = run_js("prose-voice.js", [{"fn": "profile", "args": [mails, {"name": "Correo", "genre": "mail", "examples": 0}]}])
    same(json.loads(json.dumps(voice)), theirs, "mail")


def test_a_character_is_not_a_word_of_whoever_writes():
    page = ("La puerta se abrió despacio y entró Concha con la bandeja. Nadie dijo nada durante un rato. Dejó las tazas en la mesa del comedor, y el perro levantó la cabeza. "
            "Don Julián miró a Concha sin prisa. Luego hablaron del pozo, de la lluvia y de lo que costaba arreglar el tejado antes del invierno. En la playa había una concha rota. "
            "Concha volvió a la cocina y fregó los platos. Concha cantaba bajito. Por la tarde fueron a ver a Concha y a su hermana.\n\n")
    voice = fam_voice.profile([page * 12], genre="novel", lang="es")
    assert "concha" not in [w for w, *_ in voice["favourites"]] and not [k for k, _ in voice["openings"] if "concha" in k.split() or "julián" in k.split()]
    assert voice["openings"] and voice["never"] == []                    # 1,000 words: what is missing says nothing yet
