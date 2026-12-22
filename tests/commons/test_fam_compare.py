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


def test_what_it_does_not_know_it_says():
    got = fc.compare({"as": "video", "src": "/a.mp4"}, {"as": "video", "src": "/b.mp4"})
    assert got["unknown"] and not got["same"] and got["summary"]["es"] == "No sé comparar esto por dentro"
