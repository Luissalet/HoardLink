"""Finding things: how a phrase is read, the index, and the facet with an app that answers and then stops."""

from __future__ import annotations

import hashlib
import re
import time
from datetime import date

import pytest

from hoard_link import encoder
from hoard_link.hub import find_memory as fmem, find_words as fw, procs
from hoard_link.hub.find_index import FindIndex, passages, plain

from ._hub_fakes import http, serve, ui_headers
from .test_materials import App, READER, SLIDES

TODAY = date(2026, 12, 21)


# ---- reading a phrase ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("said, since, until", [
    ("el pdf del seguro que me mandaron en otoño", "2026-09-22", "2026-12-20"), ("fotos del verano pasado", "2026-06-21", "2026-09-22"),
    ("la multa de agosto", "2026-08-01", "2026-08-31"), ("factura de marzo de 2024", "2024-03-01", "2024-03-31"), ("lo de ayer", "2026-12-20", "2026-12-20"),
    ("notas de la semana pasada", "2026-12-14", "2026-12-20"), ("hace dos meses", "2026-10-10", "2026-11-03"), ("a finales de noviembre", "2026-11-20", "2026-11-30"),
    ("el mes pasado", "2026-11-01", "2026-11-30"), ("reunión del 3 de diciembre", "2026-12-02", "2026-12-04"), ("the photos from last week", "2026-12-14", "2026-12-20"),
    ("contrato de 2025", "2025-01-01", "2025-12-31"), ("lo que hablamos el martes", "2026-12-15", "2026-12-15"), ("two weeks ago", "2026-12-04", "2026-12-10"),
])
def test_dates_said_any_way(said, since, until):
    when = fw.read(said, TODAY).when
    assert when is not None and (when.since.isoformat(), when.until.isoformat()) == (since, until)


def test_a_phrase_without_dates_has_none():
    for said in ("la escena donde Inés miente", "esa web de faros", "mayonesa casera", "abrigo rojo", "un segundo intento"):
        assert fw.read(said, TODAY).when is None, said


def test_words_types_and_apps_apart():
    asked = fw.read("la foto de los perros en Daguerre", TODAY, apps={"daguerre": ["daguerre", "Daguerre"]})
    assert "perros" in [t.word for t in asked.terms if t.weight == 1.0]
    assert "image" in asked.types and asked.apps == {"daguerre": 1.0}
    assert "auricular" in fw.read("cascos", TODAY).terms[0].ways
    assert fw.stem("mandaron") == fw.stem("mandado") and fw.stem("miente") == fw.stem("mentir") and fw.stem("facturas") == fw.stem("factura")
    assert set(fw.read("cumpleaños", TODAY).terms[0].ways) == {fw.stem("cumpleanos")} < set(fw.read("cumple", TODAY).terms[0].ways)
    for one, many in (("historia", "historias"), ("precio", "precios"), ("librería", "librerías"), ("noticia", "noticias")):
        assert fw.stem(fw.low(one)) == fw.stem(fw.low(many))
    assert fw.stem("libreria") != fw.stem("libro") and fw.stem("panaderia") != fw.stem("pan")


# ---- the index ----------------------------------------------------------------------------------------------------------------

def _row(uri, title, summary="", **more):
    app, kind = re.match(r"hoard://([^/]+)/([^/]+)/", uri).groups()
    return {"uri": uri, "app": app, "kind": kind, "type": "text", "title": title, "summary": summary, "updated": "2026-12-01T10:00:00Z", "revision": "1", **more}


@pytest.fixture
def index(tmp_path):
    made = FindIndex(str(tmp_path / "find.db"))
    made.settle_s = 0.0
    yield made
    made.close()


def _find(index, q, **more):
    return [h["uri"].rsplit("/", 1)[-1] for h in index.search(fw.read(q, TODAY), today=TODAY, **more)["hits"]]


def test_words_slips_and_the_piece_that_answers(index):
    index.put([_row("hoard://kafka/document/1", "Garantía de la lavadora", "Tres años", type="document"), _row("hoard://writers/chapter/2", "Capítulo 7", "1.940 palabras"),
               _row("hoard://kafka/document/3", "Factura de la luz", "86,42 €", type="document")])
    text = "Subió despacio. " * 40 + "Inés dobló la carta en cuatro y la escondió bajo la tabla suelta. " + "Después no pasó nada. " * 40
    assert index.read("hoard://writers/chapter/2", "1", text)
    assert _find(index, "garantia labadora")[0] == "1"
    assert _find(index, "la carta escondida")[0] == "2"
    piece = index.search(fw.read("la carta escondida", TODAY), today=TODAY)["hits"][0]["shown"]
    assert "escondió" in piece["text"] and len(piece["text"]) <= 215
    assert {piece["text"][a:b] for a, b in piece["marks"]} == {"carta", "escondió"}
    assert text[piece["at"]:].startswith(piece["text"][:20])
    assert _find(index, "factu")[0] == "3"                                 # still being typed
    index.put([_row("hoard://vulcan/model/4", "Carcasa de Phidias", type="mesh")])
    assert _find(index, "la cacasa de Fidias")[0] == "4" and _find(index, "capítulo siete")[0] == "2"      # said aloud and misheard


def test_dates_lean_and_filters_cut(index):
    index.put([_row(f"hoard://kafka/document/{m}", "Factura de la luz", updated=f"2026-{m:02}-05T10:00:00Z", type="document") for m in (6, 8, 10, 12)])
    assert _find(index, "factura luz de agosto")[0] == "8"
    assert _find(index, "última factura de la luz")[0] == "12"
    assert set(_find(index, "factura", since="2026-09-01")) == {"10", "12"}
    assert _find(index, "factura", types=("image",)) == [] and len(_find(index, "factura", apps=("kafka",))) == 4


def test_what_changes_and_what_goes(index):
    row = _row("hoard://mopple/note/1", "Receta de lentejas")
    assert index.put([row]) == 1 and index.put([row]) == 0
    index.read(row["uri"], "1", "Con chorizo y laurel.")
    assert index.unread(5, ["mopple"]) == []
    index.put([{**row, "title": "Receta de garbanzos", "revision": "2"}])
    assert _find(index, "lentejas") == [] and _find(index, "garbanzos") == ["1"] and _find(index, "laurel") == ["1"]
    assert [r["uri"] for r in index.unread(5, ["mopple"])] == [row["uri"]] and index.unread(5, ["kafka"]) == []
    index.put([{**row, "title": "Lo que dice la memoria", "source": "memory"}])       # the app knows better
    assert _find(index, "garbanzos") == ["1"]
    assert index.drop([row["uri"]]) == 1 and _find(index, "garbanzos") == [] and index.counts()["passages"] == 0


def test_an_index_of_another_shape_is_made_again(tmp_path):
    path = str(tmp_path / "old.db")
    old = FindIndex(path)
    old.put([_row("hoard://mopple/note/1", "Lentejas")])
    old.picked("lentejas", "hoard://mopple/note/1")
    old._db.execute("PRAGMA user_version=1")
    old.close()
    new = FindIndex(path)
    assert new.counts()["things"] == 0 and new._db.execute("SELECT count(*) FROM picks").fetchone()[0] == 1
    new.put([_row("hoard://mopple/note/1", "Lentejas")])
    assert _find(new, "lentejas") == ["1"]
    new.close()


def test_a_thing_is_of_the_day_it_says(index):
    index.put([_row("hoard://kafka/document/1", "Recibo de la luz", "66,90 €, 3 nov 2025"), _row("hoard://kafka/document/2", "Recibo de la luz", "83,12 €, 2 mar 2026"),
               _row("hoard://kafka/document/3", "Recibo de la luz", "71,00 €")])
    assert _find(index, "recibo de la luz de noviembre de 2025")[0] == "1" and _find(index, "recibo luz marzo")[0] == "2"


def test_who_somebody_is_and_what_was_picked(index):
    index.put([_row("hoard://people/person/1", "Lucía Ferrer", "Hermana", type="contact"), _row("hoard://daguerre/album/2", "Cumpleaños de Lucía", "63 fotos", type="image"),
               _row("hoard://daguerre/album/3", "Cumpleaños de Pablo", "12 fotos", type="image")])
    people = index.people()
    assert people[fw.stem("hermana")] == [fw.stem("lucia"), fw.stem("ferrer")]
    assert _find(index, "fotos del cumple de mi hermana", people=people)[0] == "2"
    before = _find(index, "cumpleaños")
    other = "3" if before[0] == "2" else "2"
    index.picked("cumpleaños", f"hoard://daguerre/album/{other}")
    index.picked("Cumpleaños", f"hoard://daguerre/album/{other}")
    assert _find(index, "cumpleaños")[0] == other


def test_passages_keep_their_place():
    text = plain("# Título\n\nUna frase **corta**. " + "Otra frase que sigue sin prisa. " * 60)
    cut = passages(text)
    assert len(cut) > 2 and all(text[at:].startswith(t[:15]) for at, t in cut) and all(len(t) <= 960 for _, t in cut)
    assert "**" not in text and "Título" in text


class Toy:
    """An encoder for the tests: a word is a direction, and a few words share theirs."""
    id, dims = "toy", 384
    same = {"seguro": "poliza", "coche": "automovil"}

    def encode(self, texts, kind="document", threads=1, batch=8):
        import numpy as np
        out = np.zeros((len(texts), self.dims), np.float32)
        for i, t in enumerate(texts):
            for w in fw.words(t):
                w = self.same.get(w, w)
                seed = int(hashlib.sha1(w.encode()).hexdigest()[:8], 16)
                out[i] += np.random.default_rng(seed).normal(size=self.dims)
            out[i] /= max(1e-6, float(np.linalg.norm(out[i])))
        return out


def test_meaning_finds_what_words_do_not(index):
    pytest.importorskip("numpy")
    toy = Toy()
    index.put([_row(f"hoard://kafka/document/{i}", f"Papel número {i}", f"asunto {i * 7}") for i in range(900)] + [_row("hoard://kafka/document/x", "Automovil verde")])
    index.use_model(toy.id)
    while some := index.bare(256):
        index.set_vectors(some, toy.encode([t for _, _, t in some]))
    asked = fw.read("coche", TODAY)
    asked.terms[0].ways = {asked.terms[0].root: 1.0}                                  # without the list of alike words
    assert index.search(asked, None, today=TODAY)["hits"] == []
    got = index.search(asked, toy.encode(["coche"])[0], today=TODAY)["hits"]
    assert got[0]["uri"].endswith("/x") and got[0]["meaning"] > 0.9
    index.put([_row("hoard://kafka/document/x", "Tractor verde")])                    # its old meaning goes with its old title
    assert not any(h["uri"].endswith("/x") for h in index.search(asked, toy.encode(["coche"])[0], today=TODAY)["hits"][:1])


def test_what_words_found_is_measured_by_its_meaning_too(index):
    """However far down it is among the nearest: without its closeness it would lose to anything vaguely alike."""
    np = pytest.importorskip("numpy")
    toy = Toy()
    index.put([_row(f"hoard://daguerre/photo/{i}", "coche rojo", f"n{i}") for i in range(300)] + [_row("hoard://kafka/document/x", "coche automovil itv taller seguro papeles revisión")])
    index.use_model(toy.id)
    while some := index.bare(256):
        index.set_vectors(some, toy.encode([t for _, _, t in some]))
    vector = toy.encode(["coche rojo"])[0]
    far = index._reader.execute("SELECT id FROM docs WHERE uri LIKE '%/x'").fetchone()[0]
    near, usual = index.near(vector, 20)
    assert far not in near and len(near) == 20
    with_it, _ = index.near(vector, 20, also=[far])
    assert 0 < with_it[far][0] < min(c for c, _ in near.values()) and usual <= max(c for c, _ in near.values())
    exact = [float(np.dot(toy.encode([t])[0], vector)) for t in ("coche rojo. n7",)]
    got = [c for d, (c, _) in index.near(vector, 400)[0].items() if index._reader.execute("SELECT summary FROM docs WHERE id=?", (d,)).fetchone()[0] == "n7"]
    assert abs(got[0] - exact[0]) < 0.02


# ---- the facet --------------------------------------------------------------------------------------------------------------------

@pytest.fixture
def family(tmp_path, monkeypatch):
    from hoard_link.hub.config import HubConfig
    from hoard_link.hub.core import Hub
    from .conftest import free_port
    monkeypatch.setattr(procs, "_LISTENERS_TTL_S", 0.0)                    # who listens, as it is now
    monkeypatch.setattr(encoder, "installed", lambda which=None: False)
    monkeypatch.setattr(encoder, "load", lambda which=None: None)
    folder = tmp_path / "apps"
    reader, slides = App("reader", folder / "reader", READER), App("slides", folder / "slides", SLIDES)
    hub = Hub(HubConfig(data_dir=str(tmp_path / "hub"), port=free_port(), roots=[str(folder)], jobs_enabled=False))
    server = serve(hub)
    yield hub, reader, slides
    server.shutdown()
    server.server_close()
    hub.close()
    for app in (reader, slides):
        app.down()


def _fill(hub):
    find = hub.facet("find")
    find.busy = lambda: False
    hub.facet("materials").refresh_all()
    for _ in range(80):
        if not find.step():
            break
    return find


def test_a_thing_is_found_by_its_content_also_with_its_app_stopped(family):
    hub, reader, _ = family
    reader.put("article", "7", "Una tarde en el cabo", "El último farero sube ciento doce escalones con el candil encendido.")
    find = _fill(hub)
    status, body = http(hub.config.url + "/api/find?q=farero%20candil", headers=ui_headers(hub))
    assert status == 200 and body["meaning"] == "off"
    thing = body["things"][0]
    assert find.index._reader.execute("SELECT formats FROM docs").fetchone()[0] == "text/markdown link/url"
    assert thing["title"] == "Una tarde en el cabo" and thing["running"] and "text/markdown" in thing["formats"]
    assert "farero" in thing["found"]["text"] and thing["found"]["by"] == ["words"]
    reader.down()
    hub.facet("materials").read_ports()
    status, body = http(hub.config.url + "/api/find", {"q": "candil"}, ui_headers(hub))
    assert body["things"][0]["uri"] == thing["uri"] and not body["things"][0]["running"]
    assert http(hub.config.url + "/api/find?q=candil")[0] == 401
    assert find.status()["unread"] == 0


def test_a_thing_that_cannot_be_kept_does_not_stop_the_others(family, monkeypatch):
    hub, reader, _ = family
    for n in range(4):
        reader.put("article", str(n), f"Uno {n}", f"Texto del número {n}")
    find = hub.facet("find")
    kept = find.index.read
    monkeypatch.setattr(find.index, "read", lambda uri, *rest: 1 / 0 if uri.endswith("/2") else kept(uri, *rest))
    find.busy = lambda: False
    hub.facet("materials").refresh_all()
    for _ in range(40):
        try:
            if not find.step():
                break
        except ZeroDivisionError:
            pass
    assert find.status()["unread"] == 1


def test_an_app_that_sleeps_is_read_now_and_then(family, monkeypatch):
    hub, reader, slides = family
    reader.put("article", "1", "Uno", "Texto que lee alguien")
    slides.put("deck", "1", "Dos", "12 diapositivas")
    find, host = hub.facet("find"), hub.facet("app_host")
    monkeypatch.setattr(host, "row", lambda app, fresh=False: {"state": "asleep"} if app == "slides" else None)
    _fill(hub)
    assert find.awake() == ["reader"] and find.awake(True) == ["reader", "slides"]
    assert find.status()["unread"] == find.status()["unread_stopped"] == 1
    find._visit_at = 0.0
    _fill(hub)
    assert find._visiting[0] == "slides" and find.status()["unread"] == 0


def test_on_a_busy_computer_it_works_a_little_now_and_then(family, monkeypatch):
    psutil = pytest.importorskip("psutil")
    find = family[0].facet("find")
    monkeypatch.setattr(psutil, "cpu_percent", lambda *_: 99.0)
    assert not find.busy() and not find.busy()                             # a few seconds of steps
    find._go_on = 0.0
    assert find.busy()                                                     # and then it stands aside
    monkeypatch.setattr(psutil, "cpu_percent", lambda *_: 5.0)
    assert not find.busy()
    find._last_search = time.monotonic()
    assert find.busy()


def test_which_thing_is_it(family):
    hub, reader, slides = family
    slides.put("deck", "1", "Consejo de enero", "Resultados")
    slides.put("deck", "2", "Consejo de abril", "Resultados")
    reader.put("article", "9", "Faros de la costa", "Fresnel")
    _fill(hub)

    def ask(text):
        return http(hub.config.url + "/api/find/which", {"text": text}, ui_headers(hub))[1]
    assert ask("faros costa")["sure"] and ask("faros costa")["thing"]["title"] == "Faros de la costa"
    both = ask("consejo")
    assert not both["sure"] and {both["thing"]["title"], both["others"][0]["title"]} == {"Consejo de enero", "Consejo de abril"}
    named = lambda q: http(hub.config.url + "/api/find", {"q": q}, ui_headers(hub))[1]["named"]  # noqa: E731
    assert named("los faros de la costa") and not named("convierte los faros de la costa en un mapa") and not named("consejo") and not named("zzzz")
    nothing = ask("zzzz qqqq")
    assert nothing["ok"] and nothing["thing"] is None and not nothing["sure"]
    assert http(hub.config.url + "/api/find/which", {}, ui_headers(hub))[0] == 400


def test_tools_and_a_missing_encoder(family):
    from hoard_link.hub import tools
    hub, reader, _ = family
    reader.put("article", "9", "Faros de la costa", "Fresnel inventó la lente.")
    _fill(hub)
    got = tools.call(hub, "hub_find", {"q": "lente fresnel"})
    got = got if "things" in got else got.get("result", got)
    assert got["things"][0]["title"] == "Faros de la costa" and "Fresnel" in got["things"][0]["found"]
    status, body = http(hub.config.url + "/api/embed", {"texts": ["hola"]}, ui_headers(hub))
    assert status == 503 and body["reason"] == "not_installed"
    assert http(hub.config.url + "/api/find/index", {"action": "pause"}, ui_headers(hub))[1]["paused"] is True
    reader.put("article", "10", "Otra cosa", "Texto")
    hub.facet("materials").refresh_all()
    assert hub.facet("find").step() and not hub.facet("find").step()                 # what is new is listed; its content waits


def test_the_encoder_without_files_or_network(tmp_path, monkeypatch):
    monkeypatch.setenv("HOARD_ENCODERS", str(tmp_path))
    assert encoder.load() is None and encoder.status()["files"] is False
    assert encoder.folder_of(str(tmp_path / "other")) is None


def test_the_packages_also_in_an_environment_without_pip(tmp_path, monkeypatch):
    from types import SimpleNamespace
    ran, answers = [], []
    monkeypatch.setenv("HOARD_ENCODERS", str(tmp_path))
    monkeypatch.setattr(encoder, "missing_packages", lambda: ["tokenizers"])
    monkeypatch.setattr(encoder, "fetch", lambda which, say: None)
    monkeypatch.setattr(encoder, "run_hidden", lambda args, **_: ran.append(args) or SimpleNamespace(returncode=answers.pop(0) if answers else 0, stdout=b"no"))
    monkeypatch.setattr(encoder.importlib.util, "find_spec", lambda name, *_: None)
    monkeypatch.setattr(encoder.shutil, "which", lambda name: None)
    assert encoder.install()["ok"] and [("ensurepip" in a, "install" in a) for a in ran] == [(True, False), (False, True)]
    monkeypatch.setattr(encoder.shutil, "which", lambda name: "/bin/uv")
    ran.clear()
    assert encoder.install()["ok"] and len(ran) == 1 and ran[0][0] == "/bin/uv" and ran[0][-1].startswith("tokenizers")
    answers.append(1)
    assert encoder.install() == {"ok": False, "error": "no"}


# ---- what the memory answers ---------------------------------------------------------------------------------------------------

def _card(kind, title, snippet, key, app="faustus", **more):
    return {"app": app, "kind": kind, "title": title, "snippet": snippet, "ref": f"hoard://{app}/{kind}/{key}", "date": "2026-12-09T00:15:18+00:00", **more}


EVENT = "… d_7abcdefgh123 Enlaces: [[Avisos Tren]] Origen: kafka · kafka.document.archived · 2026-11-21 06:50 ([[identity Avisos Tren d_7abcdefgh123]]) ## Relations *(nada por ahora …"
MEMORY = [
    _card("entity", "Avisos Tren", "Avisos Tren", "2b" * 32),
    _card("note", "Avisos Tren", EVENT, "0f" * 32),
    _card("note", "identity Avisos Tren d_7abcdefgh123", EVENT, "81" * 32),
    _card("document", "capture", "71. **[uno/dos](https://example.org/uno/dos)** · ⭐ — 📌 — Capa propia de avisos.", "capture-71", "darwin", locator="capture:text"),
    _card("source", "uno/dos", "Capa propia de avisos", "71", "darwin"),
    _card("note", "Acuerdo con la gestoría", "Los avisos los manda [[Inés|Inés Robledo]] los lunes. Ver legacy-brain-0555aa", "aa" * 32, open={"ok": False}),
    _card("note", "Otra cosa", "Nada que ver con lo que se pregunta", "bb" * 32),
]


def test_the_memory_says_each_thing_once_and_in_words():
    asked = fw.read("avisos", TODAY)
    paper = {"uri": "hoard://kafka/document/d_7abcdefgh123", "app": "kafka", "title": "Aviso del tren"}
    told = fmem.tell(MEMORY, asked, [paper], limit=9)
    assert [(t["app"], t["title"]) for t in told] == [("darwin", "uno/dos"), ("faustus", "Acuerdo con la gestoría")]
    note = told[1]["found"]
    assert told[0]["found"]["text"] == "Capa propia de avisos."
    assert note["text"] == "Los avisos los manda Inés Robledo los lunes. Ver" and [note["text"][a:b] for a, b in note["marks"]] == ["avisos"]
    head = _card("note", "Compromisos", '… 49ad-a36e-7c4fb8c38611" --- - 2026-12-10 19:33 · Inés revisará los avisos antes del jueves', "cc" * 32)
    dated = _card("note", "Prueba de avisos", "Fecha: 2026-12 …", "dd" * 32)
    twin = _card("document", "Enlace: uno/dos", "003 | uno/dos | ➖ | Solo un patrón de avisos", "9", "darwin")
    assert [t["found"]["text"] for t in fmem.tell([head, dated, twin], asked, [{"uri": "hoard://darwin/x/1", "app": "darwin", "title": "uno/dos"}])] == \
        ["2026-12-10 19:33 · Inés revisará los avisos antes del jueves"]
    alone = fmem.tell(MEMORY, asked, [], limit=9)                          # the paper is not in sight: its card stands for it, once
    assert [t["uri"] for t in alone if t.get("of")] == [paper["uri"]]
    assert not re.search(r"identity|legacy|d_7abc|\[\[|##|Origen", " ".join(t["title"] + t["found"]["text"] for t in alone))


def test_the_index_keeps_what_the_memory_has_and_nobody_else():
    assert fmem.keeps({"title": "identity Avisos Tren d_7abcdefgh123", "text": EVENT}, "faustus") is None
    assert fmem.keeps({"title": "Avisos Tren", "text": "Avisos Tren"}, "faustus") is None
    assert fmem.keeps({"title": "Pan", "text": "El de [[Lola]] sube mejor con masa madre"}, "faustus") == ("Pan", "El de Lola sube mejor con masa madre")
    assert fmem.keeps({"title": "capture", "text": "d_7abcdefgh123"}, "darwin") == ("capture", "d_7abcdefgh123")
