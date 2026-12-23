"""The yearbook: what the editor chooses and says, the stretch of time asked for, and the facet with apps that answer."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import threading
import urllib.request
from datetime import date
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qsl, urlsplit

import pytest

from hoard_link import fam_materials as fm
from hoard_link import fam_milestones as ms
from hoard_link.hub import facets, yearbook_print
from hoard_link.hub import yearbook_when as when
from hoard_link.hub import yearbook_words as words
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub
from hoard_link.hub.yearbook_edit import Editor, edit
from hoard_link.hub.yearbook_gather import picture_size, private_of

from . import yearbook_year as invented
from ._hub_fakes import _QuietServer, http, serve, ui_headers, wait_for
from .conftest import free_port, write_manifest

TODAY = date(2026, 12, 22)


def _chapter(book, key):
    return next(c for c in book["chapters"] if c["key"] == key)


# ---- the editor ------------------------------------------------------------------------------------------------------------

def test_each_month_opens_with_what_set_it_apart():
    book = edit(invented.raw(), None, "es")
    assert [c["name"] for c in book["chapters"]][:3] == ["Enero", "Febrero", "Marzo"] and len(book["chapters"]) == 12
    assert _chapter(book, "2026-01")["lead"]["text"] == "La primera receta, el 11: «Pan de masa madre»."
    assert _chapter(book, "2026-03")["lead"]["text"].startswith("«La casa de los relojes parados»: 21.450 palabras, más que en los dos meses anteriores juntos.")
    assert _chapter(book, "2026-04")["lead"]["text"] == "Seis días de viaje: Lisboa, del 3 al 8."
    assert "que no se tocaba desde junio: 3.940 palabras" in _chapter(book, "2026-11")["lead"]["text"]
    leads = [c["lead"]["text"] for c in book["chapters"]]
    assert len(set(leads)) == 12 and not any("!" in x or "¡" in x for x in leads)


def test_stories_are_what_shows_when_apps_are_put_together():
    book = edit(invented.raw(), None, "es")
    told = {s["title"]["text"]: s for s in book["stories"]}
    assert set(told) == {"Lisboa", "Faros", "Veleta", "La casa de los relojes parados y la impresora"}
    novel = told["La casa de los relojes parados y la impresora"]["text"]["text"]
    assert "En junio llegó la impresora, y el 6 salió la primera pieza, «Cubo de calibración»." in novel
    assert "hasta octubre, el libro sumó 610 palabras. En noviembre volvió: 9.140 palabras más." in novel
    assert "porque" not in novel                                                      # dates side by side, no cause
    assert all(len({i["app"] for i in s["items"]}) >= 2 for s in book["stories"])
    assert told["Veleta"]["items"][0]["title"] == "Una estación meteorológica con tres sensores"


def test_everything_opens_its_thing_and_no_figure_is_made_up():
    raw = invented.raw()
    book = edit(raw, None, "es")
    known = {r["uri"] for r in [*raw["threads"], *raw["milestones"]]}
    shown = [i for c in book["chapters"] for i in [c["hero"], *c["items"], *(r for a in c["also"] for r in a["rows"])] if i] + [i for s in book["stories"] for i in s["items"]] + book["open"]
    assert shown and {i["uri"] for i in shown} <= known
    assert {r["uri"] for r in book["index"]} >= {i["uri"] for i in shown}
    assert "9.140" in json.dumps(book, ensure_ascii=False) and 3940 + 5200 == 9140


def test_first_and_last_and_what_stays_open():
    book = edit(invented.raw(), None, "es")
    pair = next(p for p in book["pairs"] if p["title"] == invented.NOVEL)
    assert pair["first"]["text"] == invented.OPENING_1 and pair["last"]["when"] == "18 de diciembre de 2026"
    still = {o["title"]: o["text"] for o in book["open"]}
    assert still["Norte magnético"] == "Empezó el 2 de mayo. Segundo acto. Lo último es del 8 de junio."
    assert "El archivo de la marea" not in still                                       # it ended


def test_an_almost_empty_year_is_short():
    book = edit(invented.raw({"cookhoard": ("Cook", invented.empty)}, edges=[]), None, "es")
    assert [c["name"] for c in book["chapters"]] == ["Enero", "Febrero", "Marzo a agosto", "Septiembre", "Octubre a diciembre"]
    assert book["chapters"][2]["lead"]["text"] == "De marzo a agosto no hay nada guardado."
    assert not book["stories"] and not book["ribbon"] and not book["pairs"] and not book["open"]
    nothing = edit(invented.raw({}, edges=[]), None, "en")
    assert [c["lead"]["text"] for c in nothing["chapters"]] == ["Nothing was kept from January to December."]


def test_money_health_and_mail_are_caught_even_unmarked():
    assert private_of("kafka", {"type": "document", "title": "Factura de la luz"}) == "money"
    assert private_of("kafka", {"type": "document", "title": "Cita con el dentista"}) == "health"
    assert private_of("ledger", {"type": "table", "title": "Agosto"}) == "money" and private_of("hermes", {"kind": "mail", "type": "text", "title": "Hola"}) == "mail"
    assert private_of("writer", {"type": "text", "title": "La clínica del doctor Vela"}) == ""       # a chapter is not a medical record
    assert private_of("cookhoard", {"type": "recipe", "title": "Receta de la abuela"}) == ""
    assert "Impresora 3D" not in json.dumps(edit(invented.raw(), None, "es"), ensure_ascii=False)


def test_what_is_taken_out_goes_from_the_whole_book_and_comes_back():
    raw = invented.raw()
    lisbon = "hoard://hermes/trip/lisboa"
    assert lisbon in json.dumps(edit(raw, None, "es"))
    without = edit(raw, {"out": [{"key": lisbon, "name": "Lisboa"}]}, "es")
    assert lisbon not in json.dumps(without) and _chapter(without, "2026-04")["lead"]["text"] != "Seis días de viaje: Lisboa, del 3 al 8."
    novel = edit(raw, {"out": [{"key": "hoard://writer/book/casa"}]}, "es")
    assert "El desván" not in json.dumps(novel, ensure_ascii=False)                    # a thread takes what hangs from it
    story = edit(raw, {"out": [{"key": "story:subject:lisboa"}]}, "es")
    assert "Lisboa" not in [s["title"]["text"] for s in story["stories"]] and lisbon in json.dumps(story)
    front = edit(raw, {"front": {"2026-06": "hoard://vulcan/print/maceta"}, "texts": {"cover:title": "El año del faro"}, "added": ["hoard://cookhoard/recipe/a7"]}, "es")
    assert "Maceta con desagüe" in _chapter(front, "2026-06")["lead"]["text"] and front["cover"]["title"]["text"] == "El año del faro"
    assert "hoard://cookhoard/recipe/a7" in [i["uri"] for i in _chapter(front, "2026-08")["items"]]
    assert "Vulcan" not in edit(raw, {"out": [{"key": "app:vulcan"}]}, "es")["colophon"]["text"]


def test_a_month_is_told_by_weeks_and_in_english_too():
    book = edit(invented.raw(first="2026-04-01", last="2026-04-30", kind="month"), None, "en")
    assert [c["name"] for c in book["chapters"]] == ["From the 1st to the 5th of April", "From the 6th to the 12th of April", "From the 13th to the 19th of April", "From the 20th to the 26th of April",
                                                     "From the 27th to the 30th of April"]
    assert book["chapters"][0]["lead"]["text"] == "Six days away: Lisboa, from the 3rd to the 8th."
    assert "Money, health, and mail are not here. Nothing left this computer." in book["colophon"]["text"]
    assert not any(p["title"] == invented.NOVEL for p in book["pairs"]), "a page from December has no place in April's book"


def test_more_of_a_month_is_what_was_left_out():
    editor = Editor(invented.raw(), None, "es")
    assert "Salmorejo" in [m["title"] for m in editor.more("2026-08")]


def test_words():
    assert words.number(21450, "es") == "21.450" and words.number(1.5, "es") == "1,5"
    assert words.amount(1, ms.unit_of("recipes"), "es") == "una receta" and words.amount(14, ms.unit_of("recipes"), "es") == "catorce recetas"
    assert words.listed(["pan", "higos"], "es") == "pan e higos" and words.listed(["agua", "hielo"], "es") == "agua y hielo"
    assert words.span(date(2026, 3, 30), date(2026, 4, 2), "es") == "del 30 de marzo al 2 de abril"


# ---- when --------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("said, first, last", [
    ("2026", "2026-01-01", "2026-12-31"), ("este año", "2026-01-01", "2026-12-31"), ("last year", "2025-01-01", "2025-12-31"), ("marzo", "2026-03-01", "2026-03-31"),
    ("febrero de 2024", "2024-02-01", "2024-02-29"), ("verano de 2025", "2025-06-21", "2025-09-22"), ("los últimos 90 días", "2026-09-24", "2026-12-22"),
    ("del 3 al 7 de abril", "2026-04-03", "2026-04-07"), ("del 28 de diciembre al 2 de enero de 2026", "2025-12-28", "2026-01-02"), ("desde marzo", "2026-03-01", "2026-12-22"),
    ("2026-03-01 a 2026-05-31", "2026-03-01", "2026-05-31")])
def test_a_stretch_in_words(said, first, last):
    got = when.read(said, TODAY)
    assert (got["from"], got["to"]) == (first, last) and got["label"]["es"] and got["label"]["en"]


def test_what_names_a_thing_is_left_to_who_knows_the_things():
    assert when.read("desde que empecé la novela", TODAY) == {"since": "novela"} and when.read("since I started the novel", TODAY) == {"since": "novel"}
    assert when.read("el proyecto Veleta", TODAY) == {"about": "veleta"} and when.read("  ", TODAY) is None


def test_picture_size_out_of_the_first_bytes():
    from io import BytesIO
    Image = pytest.importorskip("PIL.Image")
    for kind in ("PNG", "JPEG", "GIF", "WEBP"):
        out = BytesIO()
        Image.new("RGB", (321, 123), "red").save(out, kind)
        assert picture_size(out.getvalue()) == (321, 123), kind
    assert picture_size(b"nothing") == (0, 0)


# ---- the facet, with apps that answer -------------------------------------------------------------------------------------------

def _app(folder, app_id, milestones=None, things=()):
    """A running app: the common helpers' own providers behind a small server."""
    port, token = free_port(), f"token-{app_id}"
    declared = {"materials": {"v": 1, "things": [{"kind": "document", "type": "document", "label": {"es": "Papel", "en": "Paper"}, "formats": ["text/plain"]}]}}
    write_manifest(folder / app_id, app_id, port, name=app_id.title(), extra={"x-family": {**declared, **({"milestones": {"v": 1}} if milestones else {})}})
    (folder / app_id / "data").mkdir()
    (folder / app_id / "data" / "mcp-token").write_text(token, encoding="utf-8")
    manifest = str(folder / app_id / "faustus-plugin.json")
    asked = ms.Provider(app_id, milestones or (lambda q: []), manifest)
    listed = fm.Provider(app_id, lambda q: things, manifest=manifest)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            url = urlsplit(self.path)
            query, kind = dict(parse_qsl(url.query)), "application/json"
            if url.path == "/api/health":
                status, body = 200, {"ok": True, "service": f"{app_id}-hoard"}
            elif self.headers.get("Authorization") != "Bearer " + token:
                status, body = 401, {"error": "no"}
            elif url.path == ms.PATH and milestones:
                status, body = asyncio.run(asked.answer(query))
            elif url.path == ms.PICTURE_PATH and asked.picture(query.get("k", "")):
                status, body, kind = 200, open(asked.picture(query["k"]), "rb").read(), "image/png"
            elif url.path == fm.THINGS_PATH:
                status, body = asyncio.run(listed.things(query))
            else:
                status, body = 404, {"ok": False, "reason": "not_found"}
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    from ._hub_fakes import _QuietServer
    import threading
    server = _QuietServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def family(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    shot = tmp_path / "cube.png"
    Image.new("RGB", (640, 480), "white").save(shot)

    def prints(q):
        return [{**m, "picture": shot} if m["row"] == "milestone" else m for m in invented.vulcan() if m["row"] == "milestone"]
    roots = tmp_path / "apps"
    papers = [fm.thing("document", i, t, created=d, updated=d) for i, t, d in (("1", "Carné de la biblioteca", "2026-01-20"), ("2", "Factura de la luz", "2026-02-20"), ("3", "Análisis: hospital", "2026-03-20"))]
    servers = [_app(roots, "writer", lambda q: invented.writer()), _app(roots, "vulcan", prints), _app(roots, "papers", None, papers)]
    repo = roots / "veleta-del-tejado"
    repo.mkdir()
    for args, at in ((["init", "-q", "-b", "main"], ""), *((["commit", "-q", "--allow-empty", "-m", "x"], f"2026-0{m}-0{d}T12:00:00") for m in (5, 6, 7) for d in range(1, 8)), (["tag", "v1.0"], "2026-07-08T12:00:00")):
        env = {"GIT_AUTHOR_NAME": "x", "GIT_AUTHOR_EMAIL": "x@example.org", "GIT_COMMITTER_NAME": "x", "GIT_COMMITTER_EMAIL": "x@example.org", **({"GIT_AUTHOR_DATE": at, "GIT_COMMITTER_DATE": at} if at else {})}
        import os
        subprocess.run(["git", "-C", str(repo), *args], check=True, env={**os.environ, **env})
    hub = Hub(HubConfig(roots=[str(roots)], data_dir=str(tmp_path / "hub"), port=free_port(), faustus_urls=[], agent_watch={"enabled": False}))
    hub.facet("materials").refresh("papers", full=True)
    yield hub
    hub.close()
    for s in servers:
        s.shutdown()
        s.server_close()


def _made(hub, **asked):
    facet = hub.facet("yearbook")
    got = facet.make(asked)
    assert got["ok"], got
    assert wait_for(lambda: facet.book(got["id"])["state"] != "working", timeout=30)
    return facet, got["id"], facet.book(got["id"])


def test_made_with_the_chosen_apps_and_nothing_else(family):
    offered = {a["id"]: a for a in family.facet("yearbook").gatherer.sources(date(2026, 1, 1), date(2026, 12, 31))}
    assert set(offered) == {"writer", "vulcan", "papers", "repos"} and "Cubo" not in json.dumps(list(offered.values()))
    facet, book_id, got = _made(family, when="2026", apps=["writer", "vulcan", "papers", "repos"])
    text, book = json.dumps(got["book"], ensure_ascii=False), got["book"]
    assert got["state"] == "ready" and {s["id"]: s["how"] for s in got["sources"]} == {"writer": "milestones", "vulcan": "milestones", "papers": "things", "repos": "git"}
    assert "Carné de la biblioteca" in text and "Factura" not in text and "hospital" not in text and "Veleta del tejado" in text and "Versión 1.0" in text
    hero = _chapter(book, "2026-06")["hero"]
    assert hero["title"] == "Cubo de calibración" and hero["picture"]["w"] == 640
    assert facet._file(facet.folder(book_id) + "/pics/" + hero["picture"]["file"], "image/png", {}).body[:4] == b"\x89PNG"
    only, _, less = _made(family, when="2026", apps=["writer"])
    assert "Cubo" not in json.dumps(less["book"], ensure_ascii=False) and len(facet.books()) == 2
    with_money = _made(family, when="2026", apps=["papers"], about=["money"])[2]
    assert "Factura de la luz" in json.dumps(with_money["book"], ensure_ascii=False)


def test_the_decisions_stay_when_the_apps_are_asked_again(family):
    facet, book_id, _ = _made(family, when="2026", apps=["writer", "vulcan"])
    cube = "hoard://vulcan/print/cubo"
    got = facet.change(book_id, {"out": {"key": cube, "name": "Cubo"}})
    assert got["ok"] and cube not in json.dumps(got["book"]) and got["out"] == [{"key": cube, "name": "Cubo"}]
    facet.change(book_id, {"text": {"key": "cover:title", "value": "El año del faro"}})
    assert facet.again(book_id)["ok"] and wait_for(lambda: facet.book(book_id)["state"] == "ready", timeout=30)
    again = facet.book(book_id)
    assert cube not in json.dumps(again["book"]) and again["title"]["es"] == "El año del faro"
    assert cube in json.dumps(facet.change(book_id, {"back": cube})["book"])
    assert not facet.change(book_id, {"cloth": "red"})["ok"] and not facet.change(book_id, {})["ok"]
    assert facet.delete(book_id)["ok"] and facet.books() == [] and not facet.book(book_id)["ok"] and not facet.book("../../etc")["ok"]


def test_since_i_began_the_novel_and_a_project(family):
    facet = family.facet("yearbook")
    since = facet.when("desde que empecé la novela", TODAY)
    assert (since["from"], since["to"]) == ("2025-10-05", "2026-12-22") and since["label"]["es"] == f"Desde que empezó «{invented.NOVEL}»"
    assert facet.when("desde que llegó la impresora", TODAY)["from"] == "2026-06-06"
    assert "error" in facet.when("algo que no existe", TODAY)
    _, _, got = _made(family, when="la casa de los relojes", apps=["writer", "vulcan"])
    assert got["range"]["kind"] == "project" and {i["app"] for i in got["book"]["index"]} == {"writer"}


def test_an_app_that_is_stopped_is_woken_and_left_as_it_was(family, monkeypatch):
    facet, materials, calls = family.facet("yearbook"), family.facet("materials"), []
    running = {"vulcan": False}
    real = materials.status
    monkeypatch.setattr(materials, "status", lambda app: {**real(app), "running": running.get(app, real(app)["running"]), "can_start": True})
    monkeypatch.setattr(materials.runner, "_ensure_running", lambda app: (calls.append(("start", app)), running.update({app: True}))[0])
    monkeypatch.setattr(family, "stop", lambda app, by="person": (calls.append(("stop", app, by)), running.update({app: False}))[0])
    _, _, got = _made(family, when="2026", apps=["writer", "vulcan"])
    assert calls == [("start", "vulcan"), ("stop", "vulcan", "agent")] and _chapter(got["book"], "2026-06")["hero"]["picture"]


def test_routes_and_tools(family):
    server = serve(family)
    try:
        base, page = family.config.url, ui_headers(family)
        with urllib.request.urlopen(base + "/yearbook") as answer:
            assert "/ui/yearbook.js" in answer.read().decode()
        assert http(base + "/api/yearbook")[0] in (401, 403)
        assert http(base + "/api/yearbook/sources?when=2026", headers=page)[1]["range"]["kind"] == "year"
        status, made = http(base + "/api/yearbook/make", {"when": "2026", "apps": ["writer"]}, page)
        assert status == 200 and wait_for(lambda: http(f"{base}/api/yearbook/{made['id']}", headers=page)[1]["state"] == "ready", timeout=30)
        assert http(f"{base}/api/yearbook/{made['id']}/edit", {"out": "hoard://writer/story/faro"}, page)[1]["out"]
        assert http(f"{base}/api/yearbook/{made['id']}/pic/..%2f..%2fbook.json", headers=page)[0] == 404
    finally:
        server.shutdown()
        server.server_close()
    names = {t["name"] for t in facets.catalogue()}
    assert {"hub_milestones", "hub_yearbook", "hub_yearbook_make", "hub_yearbook_edit", "hub_yearbook_pdf"} <= names
    run = family.facet("yearbook").handlers()
    got = run["hub_yearbook_make"]({"when": "2026", "apps": ["writer", "vulcan"], "wait": 30})
    assert got["state"] == "ready"
    text = run["hub_yearbook"]({"id": got["id"]})["text"]
    assert text.startswith("# 2026") and "### La casa de los relojes parados y la impresora" in text
    asked = run["hub_milestones"]({"when": "marzo", "app": "writer"})
    assert [m["title"] for m in asked["milestones"]][:2] == ["Berta, la relojera", "El desván"]


# ---- on paper -------------------------------------------------------------------------------------------------------------------

@pytest.mark.skipif(yearbook_print.browser() is None, reason="no Chromium here")
def test_printed_with_every_page_whole(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    book = edit(invented.raw(), None, "es")
    (tmp_path / "print.html").write_text(yearbook_print.page(book), encoding="utf-8")
    with playwright.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"no browser: {exc}")
        tab = browser.new_page()
        tab.goto((tmp_path / "print.html").as_uri())
        tab.wait_for_function("document.documentElement.dataset.pages", timeout=30000)
        assert int(tab.evaluate("document.documentElement.dataset.pages")) % 2 == 0
        cut = tab.evaluate("[...document.querySelectorAll('.yb-body')].filter((n) => n.scrollHeight - n.clientHeight > 2 && !n.closest('.yb-cover')).length")
        listed = tab.evaluate("[...document.querySelectorAll('.yb-contents li')].map((n) => n.innerText.replace(/\\s+/g, ' '))")
        bands = tab.evaluate("[...new Set([...document.querySelectorAll('.yb-band')].map((n) => getComputedStyle(n).fill))]")
        browser.close()
    assert len(bands) > 3 and not any(b in ("rgb(0, 0, 0)", "none") for b in bands)          # each app in its colour, never black
    assert cut == 0 and any(x.startswith("Lisboa ") and x.split()[-1].isdigit() for x in listed)
