"""The book engine: what a printed page must get right, checked on the PDF itself."""

from __future__ import annotations

import re
import zlib

import pytest

from hoard_link import fam_book

pytestmark = pytest.mark.skipif(not fam_book.available(), reason="needs the typst wheel")


def _png(path, w=80, h=60):
    import struct

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\x00" + bytes((40, 90, 120)) * w for _ in range(h))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
    return path


def _streams(pdf: bytes) -> bytes:
    out = b""
    for m in re.finditer(rb"stream\r?\n", pdf):
        try:
            out += zlib.decompressobj().decompress(pdf[m.end():])
        except zlib.error:
            continue
    return out


def _novel(chapters=3, **more):
    lines = ["—¿Vas a ir? —preguntó Tomás.", "El faro llevaba once años apagado cuando recibió la llave. " * 9, "Nadie vino."]
    return {"title": "La llave", "author": "A. Autora", "chapters": [
        {"number": n, "title": f"Capítulo {n}", "blocks": [{"t": "p", "c": lines[i % 3]} for i in range(30)]} for n in range(1, chapters + 1)], **more}


def test_every_design_sets_a_book_and_says_where_each_block_landed(tmp_path):
    for design in fam_book.DESIGNS:
        result = fam_book.render(_novel(design=design), tmp_path / f"{design}.pdf", isolate=False)
        assert result["pages"] > 8
        assert len([p for p in result["places"].values() if p["kind"] == "p"]) == 90
        assert (tmp_path / f"{design}.pdf").read_bytes().startswith(b"%PDF")


def test_chapters_open_on_a_right_hand_page_in_the_classical_design(tmp_path):
    places = fam_book.render(_novel(), tmp_path / "a.pdf")["places"]
    assert [places[f"c{n}"]["page"] % 2 for n in (1, 2, 3)] == [1, 1, 1]


def test_lines_of_facing_pages_share_one_grid(tmp_path):
    places = fam_book.render(_novel(), tmp_path / "a.pdf")["places"]
    leading = 14.2
    offsets = {round((p["y"] / leading) % 1, 1) % 1 for p in places.values() if p["kind"] == "p"}
    assert len(offsets) <= 2          # the first line beside a drop cap is measured from its own box


def test_a_file_for_the_printer_has_bleed_cut_lines_and_black_ink_only(tmp_path):
    result = fam_book.render(_novel(1), tmp_path / "p.pdf", kind="print")
    pdf = (tmp_path / "p.pdf").read_bytes()
    boxes = re.findall(rb"/TrimBox\[([\d. ]+)\]/BleedBox\[([\d. ]+)\]", pdf)
    assert len(boxes) == result["pages"]
    x0, y0, x1, y1 = map(float, boxes[0][0].split())
    assert round((x1 - x0) / 72 * 25.4) == 135 and round((y1 - y0) / 72 * 25.4) == 210
    ink = _streams(pdf)
    assert b"0 0 0 1 k" in ink and b" rg" not in ink


def test_pictures_pages_made_by_the_app_and_a_missing_file(tmp_path):
    _png(tmp_path / "a.png")
    _png(tmp_path / "b.png", 60, 80)
    book = {"title": "Viaje", "design": "lamina", "front": {"half-title": False, "contents": "none"}, "chapters": [
        {"kind": "plate", "image": {"src": "a.png", "caption": "El puerto"}},
        {"title": "Primer día", "image": {"src": "b.png"}, "aside": {"date": "9 de octubre", "lines": [{"k": "08:40", "v": "Tren"}]}, "blocks": [
            {"t": "p", "c": "Llegamos."}, {"t": "images", "images": [{"src": "a.png"}, {"src": "b.png"}, {"src": "a.png"}]},
            {"t": "image", "src": "b.png", "fit": "page", "caption": "La torre"}, {"t": "p", "c": "Volvimos."}]},
        {"kind": "sheet", "boxes": [{"src": "a.png", "x": 0, "y": 0, "w": 190, "h": 100}, {"c": "Enero", "x": 20, "y": 120, "w": 60, "size": 24}]}]}
    result = fam_book.render(book, tmp_path / "v.pdf", assets=tmp_path)
    assert result["pages"] >= 6
    book["chapters"][0]["image"]["src"] = "no.png"
    with pytest.raises(fam_book.BookError, match="no.png"):
        fam_book.render(book, tmp_path / "v.pdf", assets=tmp_path)


def test_the_spine_grows_with_the_pages(tmp_path):
    book = _novel(1, cover={"paper": "ahuesado80"}, imprint={"isbn": "978-84-376-0494-7"})
    thin, thick = (fam_book.cover(book, tmp_path / "c.pdf", pages=n) for n in (120, 480))
    assert thick["spine"] > 3 * thin["spine"]
    assert thick["width"] == pytest.approx(2 * 135 + thick["spine"])


def test_it_runs_from_an_apps_copy_whose_modules_share_names_with_the_library(tmp_path):
    import json
    import shutil
    import subprocess
    import sys
    copy = tmp_path / "app" / "hoard_link"
    copy.mkdir(parents=True)
    for name in ("fam_book.py", "_process.py"):
        shutil.copy2(fam_book.HERE / name, copy)
    shutil.copytree(fam_book.BOOK, copy / "book")
    for name in ("types.py", "enum.py", "text.py"):
        (copy / name).write_text("raise ImportError('the copy hides the library')\n", encoding="utf-8")
    (tmp_path / "b.json").write_text(json.dumps(_novel(1)), encoding="utf-8")
    done = subprocess.run([sys.executable, str(copy / "fam_book.py"), str(tmp_path / "b.json"), str(tmp_path / "b.pdf")], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["pages"] > 5


def test_a_paragraph_can_be_nudged_a_line_shorter_or_longer(tmp_path):
    book = _novel(1)
    long = book["chapters"][0]["blocks"][4]
    long["id"] = "largo"
    plain = fam_book.render(book, tmp_path / "a.pdf")["places"]
    wide = fam_book.render({**book, "adjust": {"largo": {"tracking": 0.05}}}, tmp_path / "b.pdf")["places"]
    where = lambda places: [(p["page"], p["y"]) for p in places.values()]  # noqa: E731
    assert where(wide) != where(plain)


def test_markdown_becomes_blocks():
    blocks = fam_book.from_markdown("# Uno\n\nHola **a** *b*[^1].\n\n***\n\n> Cita\n\n1. a\n2. b\n\n| x | y |\n|---|--:|\n| 1 | 2 |\n\n"
                                    "```verse\nuno\n\ndos\n```\n\n![pie](f.jpg){fit=page}\n\n[^1]: Nota *al pie*.\n")
    assert [b["t"] for b in blocks] == ["h", "p", "break", "quote", "list", "table", "verse", "image"]
    assert blocks[1]["c"] == ["Hola ", {"strong": "a"}, " ", {"em": "b"}, {"note": ["Nota ", {"em": "al pie"}, "."]}, "."]
    assert blocks[5]["align"] == ["left", "right"] and blocks[6]["stanzas"] == [["uno"], ["dos"]] and blocks[7]["fit"] == "page"
    with pytest.raises(fam_book.BookError):
        fam_book.normalize({"title": "x", "chapters": [{"blocks": [{"t": "nada"}]}]})


def test_a_map_goes_whole_on_one_page_or_across_two(tmp_path):
    from PIL import Image
    Image.new("RGB", (900, 600), "#d8c8a0").save(tmp_path / "map.jpg")
    one = {"id": "m", "kind": "map", "image": {"src": "map.jpg"}}
    book = _novel(1)
    alone = fam_book.render({**book, "chapters": [one, *book["chapters"]]}, tmp_path / "a.pdf", assets=tmp_path)
    across = fam_book.render({**book, "chapters": [{**one, "spread": True}, *book["chapters"]]}, tmp_path / "b.pdf", assets=tmp_path)
    assert across["places"]["m"]["page"] % 2 == 0
    assert across["pages"] >= alone["pages"]


def test_dialogue_is_searched_with_its_dash(tmp_path):
    fam_book.render(_novel(1), tmp_path / "a.pdf")
    pdf = (tmp_path / "a.pdf").read_bytes()
    update = pdf[int(re.search(rb"/Prev (\d+)>>", pdf)[1]):]
    assert b"begincmap" in update
    assert not re.search(rb"<(?=[0-9A-F]{8})(?:[0-9A-F]{4})*2060(?:[0-9A-F]{4})*>", update)
