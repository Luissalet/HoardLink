"""Prose and voices through the Hub (facet ``prose``)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoard_link.hub import prose
from hoard_link.hub.facets import FACET_MODULES, Request

PAGE = ("Llegó el lunes con barro en las botas y no se las quitó. Mi padre le señaló la silla, pero el hombre no se sentó. Venía por lo de la linde, dijo, y no tenía toda la tarde.\n\n"
        "—De pie oigo igual.\n\nMi padre apagó la radio, sacó del cajón la escritura y la abrió sobre el hule, con la lata del café encima para que no se cerrase. Hacía viento. La ventana no ajustaba "
        "bien desde la reforma y el papel se movía por las esquinas.\n\n—Ahí lo tiene. De la encina al pozo.\n\nEl hombre no miró el papel. Miró la lata.\n\n—La encina ya no está —dijo.\n\n")


@pytest.fixture
def facet(tmp_path):
    asked = []

    def take(uri, wanted):
        asked.append((uri, wanted))
        return {"ok": True, "type": "text", "text": PAGE * 6} if uri == "hoard://writer/chapter/7" else {"ok": False, "status": 404, "error": "no such thing"}
    hub = SimpleNamespace(config=SimpleNamespace(data_dir=str(tmp_path)), facet=lambda id: SimpleNamespace(take=take) if id == "materials" else None)
    made = prose.ProseFacet(hub)
    made.asked = asked
    return made


def ask(facet, method, path, body=None, query=None, caller="hub"):
    req = Request(method=method, path=path, query=query or {}, body=body or {}, caller=lambda: caller, agent=lambda: True)
    return (facet.get if method == "GET" else facet.post)(req)


def test_a_text_or_a_thing_is_checked_and_fixed(facet):
    seen = ask(facet, "POST", "/api/prose/check", {"text": "Espero que este correo te encuentre bien. Te mando la factura.", "genre": "mail"})
    assert seen["counts"]["fault"] == 1 and seen["findings"][0]["id"] == "open-mail"
    assert ask(facet, "POST", "/api/prose/fix", {"text": "Espero que este correo te encuentre bien. Te mando la factura.", "genre": "mail"})["text"] == "Te mando la factura."
    run = facet.handlers()
    assert run["hub_prose_check"]({"uri": "hoard://writer/chapter/7", "genre": "novel"})["verdict"] == "clean" and facet.asked[0][0] == "hoard://writer/chapter/7"
    assert "«" in run["hub_prose_check"]({"text": "No es una casa, es un hogar. Es crucial recordar que no es solo una técnica, es una forma de vida.", "lang": "es", "do": "advice"})["advice"]
    assert run["hub_prose_check"]({"uri": "hoard://writer/chapter/9"})["ok"] is False
    assert run["hub_prose_check"]({})["ok"] is False and run["hub_prose_check"]({"text": "x", "voice": "nadie"})["status"] == 404
    assert len(ask(facet, "GET", "/api/prose/rules")["rules"]) > 40


def test_a_voice_is_made_kept_asked_for_and_put_aside(facet, tmp_path):
    run = facet.handlers()["hub_voice"]
    assert run({}) == {"ok": True, "voices": []}
    made = run({"do": "make", "name": "Mi novela", "genre": "novel", "uris": ["hoard://writer/chapter/7", "hoard://writer/chapter/9"]})
    assert made["ok"] and made["id"] == "mi-novela" and [f["uri"] for f in made["failed"]] == ["hoard://writer/chapter/9"]
    assert (tmp_path / "voices" / "mi-novela.json").is_file()
    assert run({"do": "list"})["voices"][0]["name"] == "Mi novela"
    told = run({"voice": "Mi novela", "about": "una discusión"})
    assert told["ok"] and "Mi novela" in told["text"] and told["examples"]
    near = ask(facet, "POST", "/api/prose/voices/mi-novela/compare", {"text": PAGE})
    far = ask(facet, "POST", "/api/prose/voices/mi-novela/compare", {"text": "La innovación transforma el ecosistema empresarial; por consiguiente, las organizaciones optimizan sus procesos de manera integral. " * 9})
    assert near["total"] < far["total"]
    whole = ask(facet, "GET", "/api/prose/voices/mi-novela")["voice"]
    assert ask(facet, "POST", "/api/prose/voices", {"profile": whole, "id": "copia", "source": "writer"})["id"] == "copia"
    assert ask(facet, "POST", "/api/prose/voices", {"profile": {"name": "nada"}})["ok"] is False
    assert run({"do": "delete", "voice": "copia"})["ok"] and [v["id"] for v in run({})["voices"]] == ["mi-novela"]
    assert list((tmp_path / "voices" / "deleted").glob("copia-*.json"))
    assert ask(facet, "GET", "/api/prose/voices/..%2Fhub")["ok"] is False and facet.voice("../hub") is None


def test_the_model_writes_it_again_twice_at_most_and_a_bad_version_is_thrown_away(facet):
    text = ("Espero que este correo te encuentre bien. Te mando la factura 114 de marzo, que vence el 12.\n\nNo es solo un cambio de fechas, es una nueva forma de trabajar. "
            "El jueves paso por el taller y recojo las dos cajas que quedaron en la entrada.")
    good = "Te mando la factura 114 de marzo, que vence el 12.\n\nCambian las fechas. El jueves paso por el taller y recojo las dos cajas que quedaron en la entrada."
    said, asked = [], []

    def chat(app, body):
        asked.append(body["messages"])
        return 200, {"ok": True, "text": said[min(len(asked), len(said)) - 1]}
    facet.hub.link = SimpleNamespace(chat=chat)
    run = facet.handlers()["hub_prose_rewrite"]
    said[:] = ["<think>a ver</think><<<\n" + good + "\n>>>"]
    got = run({"text": text, "genre": "mail"})
    assert got["ok"] and got["text"] == good and got["changed"] and got["after"]["fault"] == 0 and len(asked) == 1
    assert "factura 114" in asked[0][1]["content"] and "«" in asked[0][1]["content"]
    said[:], asked[:] = ["Te mando la factura."], []                                 # the number is gone, and most of the text
    got = run({"text": text, "genre": "mail"})
    assert "114" in got["text"] and "recojo las dos cajas" in got["text"] and len(asked) <= 2
    facet.keep(facet.make({"name": "Correo", "genre": "mail", "texts": [PAGE * 6]}) and facet.find("correo")[1], id="correo")
    said[:], asked[:] = [good], []
    assert run({"text": good, "voice": "correo", "ask": "más corto"})["ok"] and "más corto" in asked[0][1]["content"] and "Correo" in asked[0][0]["content"]
    facet.hub.link = SimpleNamespace(chat=lambda app, body: (503, {"ok": False, "error": "unavailable", "detail": "no hay modelo"}))
    assert run({"text": good, "voice": "correo"}) == {"ok": False, "status": 503, "error": "no hay modelo", "code": "unavailable"} and run({"text": text, "genre": "mail"})["ok"] is False
    assert run({"text": "a" * 30_000})["status"] == 413 and run({"text": good, "voice": "nadie"})["status"] == 404
    assert ask(facet, "POST", "/api/prose/text", {"uri": "hoard://writer/chapter/7"})["lang"] == "es"


def test_only_the_family_reads_it_and_the_tools_have_who_runs_them(facet):
    assert ask(facet, "GET", "/api/prose/voices", caller=None)["status"] == 401 and ask(facet, "POST", "/api/prose/check", {"text": "x"}, caller=None)["status"] == 401
    assert ask(facet, "GET", "/api/other") is None
    assert {t["name"] for t in facet.tools()} == set(facet.handlers()) and "prose" in FACET_MODULES
