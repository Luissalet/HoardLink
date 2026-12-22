"""Things of one app shown inside the documents of another: the snapshot, what changes, both ends of the link and the way out."""

from __future__ import annotations

import hashlib
import json
import re
import struct
import time
import urllib.error
import urllib.request
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoard_link import fam_inlays, fam_materials as fm, fam_proposals
from hoard_link.hub import embeds

from ._hub_fakes import serve, wait_for
from .test_materials import App, _label, family  # noqa: F401 - the fixture

np = pytest.importorskip("numpy")
pytest.importorskip("pymupdf")

SHEETS = {"things": [{"kind": "table", "type": "table", "label": _label("Tabla"), "formats": ["table/csv"]}]}
SHOP = {"things": [{"kind": "model", "type": "mesh", "label": _label("Pieza"), "formats": ["mesh/stl"]}]}
NOTES = {"things": [{"kind": "note", "type": "text", "label": _label("Nota"), "formats": ["text/markdown"]},
                    {"kind": "person", "type": "character", "label": _label("Personaje"), "formats": ["character/json"]}]}
DESK = {"things": [{"kind": "doc", "type": "document", "label": _label("Documento"), "formats": ["text/markdown"]}]}


class Sheets(App):
    def _preview(self, ref):
        t = self.things.get((ref.kind, ref.id))
        rows = [r.split(";") for r in t["body"].splitlines()] if t else []
        return t and [fm.table(rows[0], rows[1:3], total=len(rows) - 1)]


def box_stl(x, y, z):
    c = np.array([[i, j, k] for i in (0, x) for j in (0, y) for k in (0, z)], dtype="f4")
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    rows = [t for a, b, d, e in faces for t in ((a, b, d), (a, d, e))]
    return b"x".ljust(80) + struct.pack("<I", len(rows)) + b"".join(struct.pack("<12fH", 0, 0, 0, *c[list(t)].ravel(), 0) for t in rows)


class Shop(App):
    def _path(self, t):
        path = self.folder / f"{t['revision']}.stl"
        path.write_bytes(box_stl(*map(float, t["body"].split())))
        return path

    def _preview(self, ref):
        t = self.things.get((ref.kind, ref.id))
        return t and [fm.mesh(self._path(t))]

    def _material(self, ref, type_):
        t = self.things.get((ref.kind, ref.id))
        return t and fm.file(self._path(t), type_)


class Notes(App):
    def _preview(self, ref):
        t = self.things.get((ref.kind, ref.id))
        if not t:
            return None
        if ref.kind == "person":
            return [fm.image(str(self.picture), "retrato"), fm.facts([(("Ojos", "Eyes"), "verdes")]), fm.text(t["body"])]
        return [fm.text(t["body"], format="markdown")]


class Desk:
    """An app with documents of text and a proposals shelf: what any host has, and not a word about the others."""

    def __init__(self, app, base):
        self.app, self.base = app, base
        self.docs = {}
        self.shelf = fam_proposals.Proposals(app.folder / "data", app="desk", ctx=lambda: self)
        self.shelf.kind("doc", load=lambda s, i: dict(s.docs[i]) if i in s.docs else None, apply=lambda s, ref, value: s.docs[ref.id].update({ref.parts[0]: value}))
        self.inlays = fam_inlays.Inlays(app.folder / "data", "desk", proposals=self.shelf, title=lambda uri: self.docs[fm.parse_uri(uri).id]["title"], ask=self.ask)

    def ask(self, method, path, body=None, timeout=30, raw=False):
        request = urllib.request.Request(self.base() + path, data=None if body is None else json.dumps(body).encode(), method=method,
                                         headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.app.token})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout) as answer:
                got = answer.read()
                return answer.status, got if raw else json.loads(got)
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"null")
        except OSError:
            return 0, None


@pytest.fixture
def table(family, tmp_path):  # noqa: F811
    add, new_hub = family
    root = tmp_path / "apps"
    apps = SimpleNamespace(sheets=Sheets("sheets", root / "sheets", SHEETS), shop=Shop("shop", root / "shop", SHOP), notes=Notes("notes", root / "notes", NOTES), desk=add("desk", DESK))
    apps.sheets.put("table", "1", "Ventas", "Mes;Ventas;Gastos\nEnero;10;4\nFebrero;20;5\nMarzo;30;6\nAbril;40;7")
    apps.shop.put("model", "1", "Carcasa", "40 30 20")
    apps.notes.put("note", "1", "Acta", "# Reunión\n\nSe aprueba el presupuesto. La entrega será el 12 de marzo. Quedan dos dudas.\n\n## Dudas\n\nEl color y el peso.")
    apps.notes.put("person", "7", "Elena", "Cartógrafa. No se fía de nadie.")
    hub = new_hub()
    server = serve(hub)
    apps.hub, apps.host = hub, Desk(apps.desk, lambda: hub.config.url)
    hub.facet("materials").refresh_all()
    yield apps
    server.shutdown()
    server.server_close()
    apps.host.shelf.close()
    for one in (apps.sheets, apps.shop, apps.notes):
        one.down()


def _again(apps):
    """The Hub asks once more, without waiting for its few seconds of rest."""
    apps.hub.facet("embeds")._looked.clear()
    apps.hub.facet("materials").refresh_all()


HOST = "hoard://desk/doc/1"


def _write(apps, *marks, text="Antes.\n\n{}\n\nDespués."):
    apps.host.docs["1"] = {"title": "Informe", "body": text.format("\n\n".join(marks))}


def test_a_part_of_a_table_is_embedded_kept_and_seen_from_both_ends(table):
    got = table.host.inlays.make("hoard://sheets/table/1", "rows=2-3;cols=Mes,Ventas", host=HOST)
    block = got["snapshot"]["blocks"][0]
    assert block == {"as": "table", "columns": ["Mes", "Ventas"], "rows": [["Febrero", "20"], ["Marzo", "30"]], "total": 2}      # from the whole table and not from its two first rows
    mark = fam_inlays.mark_of(got["mark"])
    assert (mark.uri, mark.part, mark.mode, mark.title) == ("hoard://sheets/table/1", "rows=2-3;cols=Mes,Ventas", "live", "Ventas") and mark.seen == got["snapshot"]["seen"]
    _write(table, got["mark"])
    assert table.host.inlays.check(HOST)["items"][0]["state"] == "same"
    facet = table.hub.facet("embeds")
    assert wait_for(lambda: [x["title"] for x in facet.around("hoard://sheets/table/1")["in"]] == ["Informe"])
    there = facet.around("hoard://sheets/table/1")["in"][0]
    assert (there["uri"], there["title"], there["app"], there["part_label"]["es"], there["behind"]) == (HOST, "Informe", "desk", "filas 2 a 3, Mes, Ventas", False)
    assert facet.around(HOST)["holds"][0]["uri"] == "hoard://sheets/table/1"
    assert table.hub.facet("materials").one("hoard://sheets/table/1")["thing"]["embedded_in"][0]["uri"] == HOST
    assert [r["source"]["uri"] for r in table.hub.facet("materials").lineage(HOST)["from"]] == ["hoard://sheets/table/1"]
    assert table.hub.facet("refs").around(HOST)["edges"][0]["rel"] == "embeds"
    _write(table)                                                          # taken out of the text: both ends forget it
    table.host.inlays.check(HOST, complete=True)
    assert wait_for(lambda: not facet.around("hoard://sheets/table/1")["in"]) and not table.hub.facet("refs").around(HOST)["edges"]


def test_a_live_one_arrives_as_a_proposal_and_a_fixed_one_only_says_so(table):
    make = table.host.inlays.make
    live, fixed = make("hoard://sheets/table/1", "rows=1-2", host=HOST), make("hoard://sheets/table/1", "rows=1-3", mode="fixed", host=HOST)
    other = make("hoard://sheets/table/1", "rows=4-4", host=HOST)
    _write(table, live["mark"], fixed["mark"], other["mark"])
    before = table.host.docs["1"]["body"]
    table.sheets.put("table", "1", "Ventas", "Mes;Ventas;Gastos\nEnero;10;4\nFebrero;25;5\nMarzo;30;6\nAbril;40;7")
    _again(table)
    items = {i["part"]: i for i in table.host.inlays.check(HOST)["items"]}
    assert [items[p]["state"] for p in ("rows=1-2", "rows=1-3", "rows=4-4")] == ["changed", "changed", "same"]                   # another revision, and yet that row is the same
    assert items["rows=1-2"]["decided"] == "pending" and "proposal" not in items["rows=1-3"]
    assert table.host.docs["1"]["body"] == before                          # nothing is applied by itself
    shelf = table.host.shelf
    one = shelf.get(items["rows=1-2"]["proposal"])
    assert (one["status"], one["agent"], len(one["changes"])) == ("ready", "sheets", 1) and one["changes"][0]["reason"] == "El original tiene 1 celda distinta"
    assert table.host.inlays.check(HOST)["items"][0]["proposal"] == one["id"] and len(shelf.list(uri=HOST)["proposals"]) == 1      # asked twice, proposed once
    shelf.decide(one["id"], keep="all")
    now = fam_inlays.marks_in(table.host.docs["1"]["body"])
    assert now[0].seen == items["rows=1-2"]["now"] and now[1].seen == fam_inlays.mark_of(fixed["mark"]).seen
    assert table.host.inlays.shown(now[0].seen)["blocks"][0]["rows"][1] == ["Febrero", "25", "5"]
    shelf.undo(one["id"])
    assert table.host.docs["1"]["body"] == before and table.host.inlays.shown(live["snapshot"]["seen"])["blocks"][0]["rows"][1][1] == "20"      # the one before is still kept


def test_what_is_discarded_does_not_come_back_until_it_changes_again(table):
    made = table.host.inlays.make("hoard://sheets/table/1", "rows=1-1", host=HOST)
    _write(table, made["mark"])
    table.sheets.put("table", "1", "Ventas", "Mes;Ventas\nEnero;11")
    _again(table)
    first = table.host.inlays.check(HOST)["items"][0]
    table.host.shelf.decide(first["proposal"], discard="all")
    again = table.host.inlays.check(HOST)["items"][0]
    assert (again["state"], again["decided"]) == ("changed", "discarded") and not table.host.shelf.list(uri=HOST)["proposals"]
    table.sheets.put("table", "1", "Ventas", "Mes;Ventas\nEnero;12")
    _again(table)
    third = table.host.inlays.check(HOST)["items"][0]
    assert third["decided"] == "pending" and third["proposal"] != first["proposal"]


def test_the_document_opens_with_nothing_around(table):
    marks = [table.host.inlays.make(u, p, host=HOST)["mark"] for u, p in (("hoard://sheets/table/1", ""), ("hoard://shop/model/1", "view=0.4,0.3"), ("hoard://notes/note/1", ""))]
    _write(table, *marks)
    table.sheets.down()
    table.hub.facet("materials").read_ports()
    table.hub.facet("embeds")._looked.clear()
    first = table.host.inlays.check(HOST)["items"][0]
    assert first["state"] == "same" and first["running"] is False                  # a stopped app has not changed anything
    alone = fam_inlays.Inlays(table.desk.folder / "data", "desk", ask=lambda *a: (0, None))      # years later: no Hub and no apps
    assert {i["state"] for i in alone.check(HOST, marks)["items"]} == {"unknown"}
    seen = [alone.shown(fam_inlays.mark_of(m).seen) for m in marks]
    assert [s["blocks"][0]["as"] for s in seen] == ["table", "mesh", "text"] and len(seen[0]["blocks"][0]["rows"]) == 4
    picture = alone.file(seen[1]["blocks"][0]["image"].rsplit("/", 1)[1])
    from PIL import Image
    assert Image.open(picture).size == (seen[1]["blocks"][0]["width"], seen[1]["blocks"][0]["height"])
    page = alone.bake(table.host.docs["1"]["body"], "html")
    assert "<hoard-embed" not in page and "<table>" in page and 'src="data:image/png' in page and "Quedan dos dudas" in page and "Antes." in page
    plain = alone.bake(table.host.docs["1"]["body"], "markdown", assets=table.desk.folder / "salida" / "figuras")
    name = re.search(r"\]\((figuras/[0-9a-f]+\.png)\)", plain).group(1)
    assert (table.desk.folder / "salida" / name).is_file() and "| Enero | 10 | 4 |" in plain and "40 × 30 × 20 mm" in plain


def test_a_thing_that_is_gone_or_a_part_that_is_lost_says_so(table):
    marks = [table.host.inlays.make("hoard://notes/note/1", fam_inlays.write_part({"quote": "La entrega será el 12 de marzo.", "before": "Se aprueba el presupuesto.", "after": "Quedan dos dudas."}), host=HOST)["mark"],
             table.host.inlays.make("hoard://notes/note/1", "section=Dudas", host=HOST)["mark"], table.host.inlays.make("hoard://shop/model/1", host=HOST)["mark"]]
    assert table.host.inlays.shown(fam_inlays.mark_of(marks[0]).seen)["blocks"][0] == {"as": "text", "text": "La entrega será el 12 de marzo.", "format": "plain", "quote": True}
    assert table.host.inlays.shown(fam_inlays.mark_of(marks[1]).seen)["blocks"][0]["text"] == "## Dudas\n\nEl color y el peso."
    table.notes.put("note", "1", "Acta", "# Reunión\n\nSe aprueba el presupuesto. La entrega será el 3 de abril, por la tarde. Quedan dos dudas.")
    del table.shop.things[("model", "1")]
    _again(table)
    items = table.host.inlays.check(HOST, marks)["items"]
    assert [i["state"] for i in items] == ["changed", "lost", "gone"]
    assert table.host.inlays.shown(items[0]["now"])["blocks"][0]["text"] == "La entrega será el 3 de abril, por la tarde."      # the same place, with what it says now


def test_a_document_cannot_end_up_inside_itself(table):
    with pytest.raises(fam_inlays.Failed) as own:
        table.host.inlays.make(HOST, host=HOST)
    assert own.value.code == "loop"
    facet = table.hub.facet("embeds")
    facet.placed({"host": "hoard://notes/note/1", "items": [{"uri": "hoard://sheets/table/1"}]}, "notes")
    facet.placed({"host": "hoard://sheets/table/1", "items": [{"uri": HOST}]}, "sheets")
    with pytest.raises(fam_inlays.Failed) as far:
        table.host.inlays.make("hoard://notes/note/1", host=HOST)
    assert far.value.code == "loop"
    assert table.host.inlays.make("hoard://notes/note/1", host="hoard://desk/doc/2")["ok"]
    with pytest.raises(fam_inlays.Failed):                                  # an app speaks of its own documents
        facet.placed({"host": HOST, "items": []}, "notes")


def test_a_chart_a_card_and_a_model_from_an_angle(table):
    chart = table.host.inlays.make("hoard://sheets/table/1", "cols=Mes,Ventas;show=bars", host=HOST)["snapshot"]["blocks"][0]
    svg = table.host.inlays.file(chart["vector"].rsplit("/", 1)[1]).read_text("utf-8")
    assert chart["as"] == "chart" and svg.count("<path class=\"s1\"") == 4 and "Febrero" in svg and chart["image"].endswith(".png")
    with pytest.raises(fam_inlays.Failed) as words:
        table.host.inlays.make("hoard://sheets/table/1", "cols=Mes;show=line")
    assert words.value.code == "no_figures"
    card = table.host.inlays.make("hoard://notes/person/7", host=HOST)["snapshot"]
    assert [b["as"] for b in card["blocks"]] == ["image", "facts", "text"]
    front, side = (table.host.inlays.make("hoard://shop/model/1", f"view={v}")["snapshot"] for v in ("-1.571,0", "0,0"))
    assert front["seen"] != side["seen"] and front["blocks"][0]["src"] == side["blocks"][0]["src"] and front["blocks"][0]["size_mm"] == [40, 30, 20]

    def width(snap):
        from PIL import Image
        a = np.asarray(Image.open(table.host.inlays.file(snap["blocks"][0]["image"].rsplit("/", 1)[1])))[:, :, 3]
        return int((a.max(axis=0) > 0).sum())
    assert width(front) / width(side) == pytest.approx(40 / 30, rel=0.1)


def test_an_app_that_shows_it_is_told(table):
    made = table.host.inlays.make("hoard://sheets/table/1", host=HOST)
    _write(table, made["mark"])
    table.host.inlays.check(HOST)
    facet = table.hub.facet("embeds")
    assert wait_for(lambda: facet.around(HOST)["holds"])
    facet.start()
    told = []
    facet._tell = told.append
    embeds.TELL_AFTER_S, before = 0.05, embeds.TELL_AFTER_S
    try:
        table.sheets.put("table", "1", "Ventas", "Mes;Ventas\nEnero;99")
        _again(table)
        assert wait_for(lambda: told == [HOST])
    finally:
        embeds.TELL_AFTER_S = before


def test_fifty_of_them_are_one_question(table):
    marks = [table.host.inlays.make("hoard://sheets/table/1", f"rows={1 + n % 4}-4;cols=Mes{',Ventas' if n % 3 else ''}", host=HOST)["mark"] for n in range(50)]
    asked = []
    ask = table.host.inlays._ask
    table.host.inlays._ask = lambda method, path, *a: asked.append(path) or ask(method, path, *a)
    _write(table, *marks)
    started = time.perf_counter()
    got = table.host.inlays.check(HOST)
    assert len(got["items"]) == 8 and {i["state"] for i in got["items"]} == {"same"} and asked.count("/api/embeds/check") == 1
    assert time.perf_counter() - started < 1.0


# ---- without a Hub -----------------------------------------------------------------------------------------------------------

def test_marks_and_parts_say_the_same_both_ways():
    part = fam_inlays.write_part({"rows": (3, 12), "cols": ["Mes, año", "Ventas; netas"], "quote": 'Dijo "no" & se fue', "view": [0.5, 0.25]})
    assert fam_inlays.read_part(part) == {"rows": (3, 12), "cols": ["Mes, año", "Ventas; netas"], "quote": 'Dijo "no" & se fue', "view": [0.5, 0.25, 1.0, 0.0, 0.0]}
    mark = fam_inlays.Mark("hoard://a/b/c", part, "fixed", "r1", "ab" * 12, 'Tabla <1> & "dos"')
    text = f"x {mark.text()} y"
    assert fam_inlays.marks_in(text) == [mark] and fam_inlays.mark_of(mark.data()) == mark
    assert fam_inlays.mark_of("hoard://a/b/c#rows=2-4&show=bars").part == "rows=2-4;show=bars" and fam_inlays.mark_of("hoard://a/b/c#at:wr_3").part == ""
    doc = {"title": "t", "slides": [{"id": "s1", "blocks": [{"id": "b1", "type": "table", "embed": mark.data()}], "notes": text}]}
    assert [(s.path, s.in_text) for s in fam_inlays.spots_in(doc)] == [(("slides", "s1", "blocks", "b1"), False), (("slides", "s1", "notes"), True)]


def test_a_block_app_gets_its_block_again(tmp_path):
    kept = {}
    snap = {"seen": hashlib.sha256(b"1").hexdigest()[:24], "uri": "hoard://a/b/c", "revision": "2", "title": "T", "blocks": [{"as": "table", "columns": ["x"], "rows": [["2"]]}], "files": {}}
    shelf = fam_proposals.Proposals(tmp_path, app="deck", ctx=lambda: kept)
    block = {"id": "b", "type": "table", "rows": [["1"]], "embed": {"uri": "hoard://a/b/c", "mode": "live", "revision": "1", "seen": "00" * 12}}
    kept["9"] = {"blocks": [block]}
    shelf.kind("deck", load=lambda s, i: s.get(i), apply=lambda s, ref, value: s.update({ref.id: fam_proposals.place_in(s[ref.id], ref.parts, value)}))
    inlays = fam_inlays.Inlays(tmp_path, "deck", proposals=shelf, refit=lambda b, s, m, host: {**b, "rows": s["blocks"][0]["rows"], "embed": m.data()},
                               ask=lambda method, path, body=None, *a: (200, {"ok": True, "items": [{"state": "changed", "snapshot": snap}]}))
    row = inlays.check("hoard://deck/deck/9")["items"][0]
    shelf.decide(row["proposal"], keep="all")
    assert kept["9"]["blocks"][0]["rows"] == [["2"]] and kept["9"]["blocks"][0]["embed"]["seen"] == snap["seen"]
    assert {t["name"] for t in shelf.catalog()} >= {"proposal_open", "embed_make", "embed_check"} and shelf.call_tool("embed_check", {"host": "hoard://deck/deck/9"})["ok"]
    shelf.close()


def test_a_table_is_read_from_each_format():
    assert embeds.read_table("a;b\n1;2\n".encode(), "table/csv") == (["a", "b"], [["1", "2"]])
    assert embeds.read_table(b'[{"a": 1, "b": null}, {"a": 2, "b": "x"}]', "table/json") == (["a", "b"], [[1, None], [2, "x"]])
    import openpyxl
    book, out = openpyxl.Workbook(), BytesIO()
    book.active.append(["a", "b"])
    book.active.append([1.5, "x"])
    book.save(out)
    assert embeds.read_table(out.getvalue(), "table/xlsx") == (["a", "b"], [[1.5, "x"]])
    with pytest.raises(embeds.Lost):
        embeds.cut_table(["a"], [["1"]], {"rows": (4, 6)})


def test_the_element_takes_every_attribute_also_as_a_property():
    script = (Path(fam_inlays.__file__).parent / "ui" / "embed.js").read_text(encoding="utf-8")
    body = script[script.index("class HoardEmbed extends"):script.index("class HoardEmbedded extends")]
    for name in ("uri", "part", "mode", "revision", "seen", "width", "host", "still", "brief", "editable"):
        assert not re.search(rf"^\s*get {name}\(", body, re.M) or re.search(rf"^\s*set {name}\(", body, re.M), name
