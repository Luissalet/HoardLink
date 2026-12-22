"""What changed between two versions of a thing: the Python and JavaScript twins say the same (tests/vectors/compare.json)."""

from __future__ import annotations

import json
import random
import shutil
import subprocess

import pytest

from hoard_link import fam_compare as fc
from hoard_link import fam_proposals

from .jsrun import JS_DIR, load_vectors

CASES = load_vectors("compare")


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_changes_and_any_choice_of_them(case):
    before, after = case["before"], case["after"]
    result = fc.compare(before, after)
    assert json.loads(json.dumps(result)) == case["result"]
    ids = [c["id"] for c in result["changes"]]
    assert fc.merge(before, after, case["keep"], result) == case["merged"]
    assert fc.merge(before, after, ids) == after
    if ids:
        assert fc.merge(before, after, []) == before


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_node_says_the_same():
    script = f"""import fs from "node:fs"; import {{ compare, merge, plain }} from {json.dumps((JS_DIR / "compare.js").as_uri())};
      const out = JSON.parse(fs.readFileSync(0, "utf8")).map((c) => {{ const r = compare(c.before, c.after); return {{ result: plain(r), merged: merge(c.before, c.after, c.keep) }}; }});
      console.log(JSON.stringify(out));"""
    done = subprocess.run(["node", "--input-type=module", "-e", script], input=json.dumps(CASES), capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    for case, got in zip(CASES, json.loads(done.stdout)):
        assert got["result"] == case["result"], case["name"]
        assert got["merged"] == case["merged"], case["name"]


def test_a_text_is_put_together_again_whatever_is_kept():
    text = "—¿Quién va? —dijo el Sr. Ortiz.\n\n\n* * *\n\n  Nadie contestó… Y D. Hugo, 3.5 metros más allá, calló.\nOtra línea\n"
    cut = fc.sentences(text)
    assert cut["head"] + "".join(u["t"] + u["tail"] for u in cut["units"]) == text
    assert [u["t"] for u in cut["units"]][0] == "—¿Quién va? —dijo el Sr. Ortiz." and fc.passages is fam_proposals.sentences


def test_numbers_as_people_write_them():
    assert [fc.parse_number(v) for v in ("1.284,50 €", "3,5 %", "1,234.5", "-12", "12/05/2020", "0,5", "12 mm", "abc 3", "1.284")] == [1284.5, 3.5, 1234.5, -12, None, 0.5, 12, None, 1284]
    assert (fc.num(1284.5), fc.num(1234567.891, "en"), fc.num(-3), fc.num(0.004)) == ("1.284,5", "1,234,567.89", "−3", "0")


def test_a_picture_says_where_it_changes_and_grain_is_not_a_change(tmp_path):
    np, image = pytest.importorskip("numpy"), pytest.importorskip("PIL.Image")
    from PIL import ImageDraw
    y, x = np.mgrid[0:300, 0:400]
    base = np.stack([100 + x / 5, 120 + y / 6, 150 + 0 * x], -1)
    first = image.fromarray(np.clip(base + np.random.default_rng(1).normal(0, 4, base.shape), 0, 255).astype("uint8"))
    second = image.fromarray(np.clip(base + np.random.default_rng(2).normal(0, 4, base.shape), 0, 255).astype("uint8"))
    first.save(tmp_path / "a.jpg", quality=92)
    second.save(tmp_path / "b.jpg", quality=70)
    a, b = ({"as": "image", "src": str(tmp_path / n)} for n in ("a.jpg", "b.jpg"))
    assert fc.compare(a, b)["same"]                                                            # the same picture, taken and saved again
    ImageDraw.Draw(second).rectangle((330, 20, 380, 60), fill=(200, 30, 30))
    second.save(tmp_path / "b.jpg", quality=70)
    result = fc.compare(a, b)
    assert [c["how"] for c in result["changes"]] == ["region"] and result["changes"][0]["label"]["es"] == "Arriba a la derecha"
    assert result["summary"]["es"] == "Cambia un 2 % de la imagen, arriba a la derecha"
    assert fc.compare(a, {"as": "image", "src": "/no/such.jpg"})["unknown"]


def _box(x0, y0, z0, x1, y1, z1):
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return [[v[i] for i in f] for f in faces]


def test_two_solids_by_their_measures(tmp_path):
    np = pytest.importorskip("numpy")

    def stl(name, triangles):
        t = np.array(triangles, "<f4")
        rows = np.zeros(len(t), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
        rows["v"] = t
        (tmp_path / name).write_bytes(b"\0" * 80 + len(t).to_bytes(4, "little") + rows.tobytes())
        return {"as": "mesh", "src": str(tmp_path / name), "format": "stl"}
    plate, wider = stl("a.stl", _box(0, 0, 0, 40, 20, 10)), stl("b.stl", _box(0, 0, 0, 52, 20, 10))
    result = fc.compare(plate, wider)
    assert result["summary"] == {"es": "12 mm más ancha, 2,4 cm³ más", "en": "12 mm wider, 2.4 cm³ more"} and result["measures"]["closed"] == [True, True]
    assert fc.compare({**plate, "grams": 20}, {**wider, "grams": 12})["summary"]["es"] == "12 mm más ancha, 8 g menos"
    assert fc.compare(plate, stl("c.stl", _box(0, 0, 0, 40, 20, 10)[:-2]))["summary"]["es"] == "Ya no está cerrada"
    assert fc.compare(plate, stl("d.stl", _box(0, 0, 0, 44, 22, 11)))["summary"]["es"].startswith("Un 10 % más grande")
    (tmp_path / "a.obj").write_text("v 0 0 0\nv 10 0 0\nv 0 10 0\nv 0 0 10\nf 1 3 2\nf 1 2 4\nf 2 3 4\nf 1 4 3\n")
    assert fc.measure_mesh(fc.triangles_of((tmp_path / "a.obj").read_bytes()))["volume"] == pytest.approx(1000 / 6)


def test_the_weight_of_a_sheet_is_told_by_its_difference():
    sheets = [{"as": "facts", "items": [{"label": {"es": "Peso impreso", "en": "Printed weight"}, "value": v}]} for v in ("≈ 61 g PLA", "≈ 53 g PLA")]
    assert fc.compare(*sheets)["summary"]["es"].startswith("8 g menos")


def test_a_cut_text_or_table_does_not_lose_what_was_never_sent():
    whole = [f"Párrafo número {n}, distinto de los demás." for n in range(40)]
    cut = {"as": "text", "text": "\n\n".join(whole)[:900], "truncated": True}
    after = {"as": "text", "text": "\n\n".join(["Uno nuevo al principio, bien distinto.", *whole])}
    assert [(c["op"], c["path"]) for c in fc.compare(cut, after)["changes"]] == [("add", "p1/s1")] and fc.compare(cut, after)["parts"][0]["partial"] is True
    rows = [[f"Fila {n}", n * 3] for n in range(80)]
    got = fc.compare({"as": "table", "columns": ["a", "b"], "rows": rows[:50], "total": 80}, {"as": "table", "columns": ["a", "b"], "rows": [["Otra", 1], *rows]})
    assert [(c["op"], c["how"]) for c in got["changes"]] == [("add", "row")]


def test_what_it_does_not_know_it_says():
    got = fc.compare({"as": "video", "src": "/a.mp4"}, {"as": "video", "src": "/b.mp4"})
    assert got["unknown"] and not got["same"] and got["summary"]["es"] == "No sé comparar esto por dentro"


def _deck(image, numbers):
    """Slides that share a template: the same head and foot, and their own lines and bars."""
    draw = pytest.importorskip("PIL.ImageDraw")
    out = []
    for n, extra in numbers:
        rnd, im = random.Random(n), image.new("RGB", (320, 180), "white")
        d = draw.Draw(im)
        d.rectangle((0, 0, 320, 22), fill=(30, 40, 60))
        for k in range(rnd.randint(2, 6)):
            d.rectangle((20, 34 + k * 20, 20 + rnd.randint(60, 260), 41 + k * 20), fill=(40, 40, 40))
        if extra:
            d.rectangle((200, 140, 260, 160), fill=(220, 40, 40))
        out.append({"image": im, "src": f"{n}{extra}", "alt": f"Slide {n}"})
    return {"type": "deck", "blocks": [{"as": "gallery", "images": out}]}


def test_slides_are_followed_when_one_moves_and_another_comes():
    image = pytest.importorskip("PIL.Image")
    pytest.importorskip("numpy")
    a = _deck(image, [(n, "") for n in range(1, 9)])
    b = _deck(image, [(1, ""), (2, ""), (4, ""), (5, "x"), (19, ""), (6, ""), (3, ""), (8, "")])
    got = fc.compare(a, b)
    assert got["summary"] == {"es": "Cambia la diapositiva 4, nueva la 5, fuera la 7", "en": "Slide 4 changes, 5 is new, 7 is out"}
    assert [(c["op"], c["pair"]) for c in got["changes"]] == [("change", [4, 3]), ("add", [-1, 4]), ("remove", [6, -1]), ("move", [2, 6])]
    kept = fc.merge(a, b, [c["id"] for c in got["changes"] if c["op"] == "add"], got)["blocks"][0]["images"]
    assert [p["src"] for p in kept] == ["1", "2", "3", "4", "5", "19", "6", "7", "8"]
    assert fc.compare(a, a)["same"] and fc.compare(a, {**b, "blocks": [{"as": "gallery", "images": [{"src": "x", "lost": True}]}]})["unknown"]


def _voice(np, words, pause=0.1, gain=0.25, after=None):
    """Something like speech: syllables of a few formants, each word always the same."""
    out, noise = [], np.random.default_rng(3)
    for k, n in enumerate(words):
        rnd = np.random.default_rng(n)
        for _ in range(2):
            t = np.arange(int(8000 * (0.1 + (n % 5) * 0.03))) / 8000
            pitch, formants = 110 + rnd.random() * 60, 300 + rnd.random(3) * (600, 1500, 900) + (0, 600, 2000)
            v = sum(np.exp(-((pitch * h - formants[:, None]) / 140) ** 2).sum() * np.sin(2 * np.pi * pitch * h * t + h) for h in range(1, 28))
            out.append(v * np.sqrt(np.sin(np.pi * t / t[-1]).clip(0)) * gain * 0.4)
        out.append(noise.normal(0, 0.0004, int(8000 * (after or {}).get(k, pause))))
    return {"as": "audio", "src": repr((words, pause, gain, after)), "samples": np.concatenate(out)}


def test_two_sounds_are_aligned_before_they_are_compared():
    np = pytest.importorskip("numpy")
    words = list(range(1, 41))
    base = _voice(np, words)
    out = fc.compare(base, _voice(np, words[:14] + words[20:]))
    assert [(c["op"], c["how"]) for c in out["changes"]] == [("remove", "stretch")] and "s más corto, fuera lo que iba de 0:0" in out["summary"]["es"]
    new = fc.compare(base, _voice(np, words[:25] + [101, 102, 103, 104] + words[25:], gain=0.12))
    assert [(c["op"], c["how"]) for c in new["changes"]] == [("add", "stretch"), ("change", "level")] and new["summary"]["es"].endswith("6 dB más bajo")
    rest = fc.compare(_voice(np, words, after={19: 2.1}), _voice(np, words, after={19: 0.5}))
    assert [c["how"] for c in rest["changes"]] == ["pause"] and abs(rest["changes"][0]["delta"] + 1.6) < 0.1
    other = fc.compare(base, _voice(np, [n + 300 if 20 <= n < 24 else n for n in words]))["changes"]
    assert [(c["op"], c["how"]) for c in other] == [("change", "stretch")] and other[0]["at"][1][0] > 5
    assert fc.compare(base, _voice(np, words))["same"] and fc.compare({"as": "audio", "src": "a"}, {"as": "audio", "src": "b"})["unknown"]


def test_node_aligns_them_too(tmp_path):
    np = pytest.importorskip("numpy")
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    words = list(range(1, 41))
    pairs = [(_voice(np, words), _voice(np, words[:14] + words[20:] + [77, 78, 79]))]
    for n, block in enumerate(pairs[0]):
        (tmp_path / f"{n}.f32").write_bytes(np.asarray(block["samples"], "<f4").tobytes())
    script = f"""import fs from "node:fs"; import {{ compareSamples }} from {json.dumps((JS_DIR / "compare-sound.js").as_uri())};
      const read = (n) => {{ const b = fs.readFileSync({json.dumps(str(tmp_path))} + "/" + n + ".f32"); return new Float32Array(b.buffer.slice(b.byteOffset, b.byteOffset + b.length)); }};
      console.log(JSON.stringify(compareSamples(read(0), read(1)).changes.map((c) => [c.op, c.how, c.at])));"""
    node = json.loads(subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    mine = [[c["op"], c["how"], c["at"]] for c in fc.compare(*pairs[0])["changes"]]
    assert [c[:2] for c in node] == [c[:2] for c in mine] == [["remove", "stretch"], ["add", "stretch"]]
    assert all(abs(p - q) <= 0.2 for x, y in zip(node, mine) for r, s in zip(x[2], y[2]) for p, q in zip(r, s))


def _sheets(paragraphs, wide=60, high=30, pictures=(), head="Memoria"):
    """A document laid out by hand: ``wide`` letters a line and ``high`` lines a page, as hub/compare_pages.py gives it."""
    text, words, page, line = "", [], 0, 0
    for k, paragraph in enumerate(paragraphs):
        text += "\n\n" if k else ""
        column = 0
        for n, word in enumerate(paragraph.split()):
            if column + len(word) > wide:
                line, column = line + 1, 0
            if line >= high:
                page, line = page + 1, 0
            text += " " if n else ""
            words.append([len(text), len(text) + len(word), page, round(0.1 + column / wide * 0.8, 4), round(0.1 + line / high * 0.8, 4), round(0.1 + (column + len(word)) / wide * 0.8, 4), round(0.12 + line / high * 0.8, 4)])
            text += word
            column += len(word) + 1
        line += 2
    return {"as": "document", "src": f"{head}{len(text)}{pictures}", "sheets": {"text": text, "words": words, "pages": [[595, 842]] * (page + 1), "pictures": [list(p) for p in pictures]}}


def test_the_text_taken_out_of_a_document_does_not_tell_its_changes_twice():
    lines = ["Contrato de alquiler de la vivienda.", "La renta mensual es de 740 euros.", "La fianza es de 740 euros, que se entregan hoy."]
    later = [s.replace("740", "820") for s in lines]
    view = lambda name, rent, said: {"type": "document", "title": name, "blocks": [_sheets(said), {"as": "facts", "items": [{"label": "Importe", "value": rent}]}, {"as": "text", "format": "markdown", "text": "\n\n".join(said)}, {"as": "text", "name": "notes", "text": "Llamar el martes."}]}  # noqa: E731
    a, b = view("Contrato", "740 €", lines), view("Contrato", "820 €", later)
    got = fc.compare(a, b)
    assert [p["as"] for p in got["parts"]] == ["document", "facts", "text"] and got["counts"]["total"] == 3 and got["parts"][2]["same"]
    assert got["summary"]["es"] == "Importe: 740 € → 820 €, 2 frases cambiadas"
    money = next(c["id"] for c in got["changes"] if c["part"] == 1)
    kept = fc.merge(a, b, [money], got)
    assert [x["as"] for x in kept["blocks"]] == ["document", "facts", "text", "text"]
    assert kept["blocks"][1] == b["blocks"][1] and kept["blocks"][2] == a["blocks"][2] and kept["blocks"][0] == a["blocks"][0]
    other = fc.merge(a, b, [c["id"] for c in got["changes"] if c["part"] == 0], got)
    assert other["blocks"][2] == b["blocks"][2] and other["blocks"][1]["items"] == a["blocks"][1]["items"]
    if shutil.which("node"):
        script = f"""import {{ compare, plain, merge }} from {json.dumps((JS_DIR / "compare.js").as_uri())};
          const [a, b] = {json.dumps([a, b])}; const r = compare(a, b);
          console.log(JSON.stringify([plain(r), merge(a, b, [{json.dumps(money)}])]));"""
        node, mixed = json.loads(subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
        assert node == json.loads(json.dumps(got)) and mixed == json.loads(json.dumps(kept))


def test_a_document_says_the_page_and_does_not_mind_where_lines_break():
    paragraphs = [" ".join(f"palabra{(n * 7 + k * 13) % 97} dice" for k in range(18)) + f" y acaba en {n}. Otra frase del párrafo {n} cierra." for n in range(24)]
    a = _sheets(paragraphs, pictures=[(1, "aa", 0.5, 0.5, 0.8, 0.7)])
    again = fc.compare(a, _sheets(paragraphs, wide=52, high=26, pictures=[(1, "aa", 0.5, 0.5, 0.8, 0.7)]))
    assert [c["how"] for c in again["changes"]] == ["layout"] and again["summary"]["es"].startswith("El mismo texto con otra maquetación")
    later = [*paragraphs[:3], "Este es nuevo y no estaba. Lo pidió el cliente.", *paragraphs[3:14], *paragraphs[15:]]
    later[20] = later[20].replace("cierra", "termina")
    b = _sheets(later, pictures=[(1, "bb", 0.5, 0.52, 0.8, 0.72)])
    got = fc.compare(a, b)
    assert got["summary"] == {"es": "Una frase cambiada, fuera un párrafo de la página 4, otra imagen en la página 2", "en": "One changed sentence, a paragraph of page 4 is out, another picture on page 2"}
    assert [(c["op"], c["how"], c["pages"]) for c in got["changes"]] == [("add", "paragraph", [0, 1]), ("remove", "paragraph", [4, 0]), ("change", "words", [5, 5]), ("change", "picture", [2, 2])]
    if shutil.which("node"):
        script = f"""import {{ compare, plain }} from {json.dumps((JS_DIR / "compare.js").as_uri())}; const r = compare({json.dumps(a)}, {json.dumps(b)});
          console.log(JSON.stringify([plain(r), r.changes.map((c) => c.boxes), r.parts[0].plan.sheets]));"""
        node, boxes, sheets = json.loads(subprocess.run(["node", "--input-type=module", "-"], input=script, capture_output=True, text=True, encoding="utf-8", check=True).stdout)     # too long for a command line on Windows
        assert node == json.loads(json.dumps(got)) and sheets[:3] == [[0, 0], [1, 1], [2, 2]]
        assert boxes[0][0] == [] and boxes[0][1][0][0] == 0 and len(boxes[2][1]) == 1 and boxes[2][1][0][3] - boxes[2][1][0][1] < 0.12       # the word, not its line
    assert fc.compare({"as": "document", "src": "a"}, {"as": "document", "src": "b"})["unknown"]
