"""What changed between two versions of a thing: the Python and JavaScript twins say the same (tests/vectors/compare.json)."""

from __future__ import annotations

import json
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
