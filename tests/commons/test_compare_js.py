"""compare.js: what changed between two versions, in one line and piece by piece."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

COMMONS = Path(__file__).resolve().parents[2] / "js" / "hoard-commons"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")

BEFORE = """Marta llegó al faro cuando ya era de noche y el viento soplaba con una fuerza que no recordaba. La puerta estaba abierta.

El segundo párrafo no aporta nada a la historia. Podría quitarse sin que nadie lo echara de menos.

Nadie contestó. Subió la escalera despacio, contando los peldaños como hacía de niña, y al llegar arriba se detuvo. El Sr. Ortiz la miraba."""
AFTER = """Marta llegó al faro de noche, con el viento en contra. La puerta estaba abierta.

Nadie contestó. Subió despacio la escalera, contando los peldaños, y arriba se detuvo. El Sr. Ortiz la miraba."""


def run(body: str, *values):
    script = f"import * as c from {json.dumps((COMMONS / 'compare.js').as_uri())};\nconst v = {json.dumps(values)};\nconst out = (() => {{ {body} }})();\nconsole.log(JSON.stringify(out));"
    done = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_a_text_says_what_a_person_would_say():
    got = run("return c.plain(c.compare(v[0], v[1]))", BEFORE, AFTER)
    assert got["summary"] == {"es": "2 frases más cortas, fuera el segundo párrafo, 32 palabras menos", "en": "2 shorter sentences, the second paragraph is out, 32 words fewer"}
    assert [(c["op"], c["how"]) for c in got["changes"]] == [("change", "shorter"), ("remove", "paragraph"), ("change", "shorter")]
    assert run("return c.compare('Hola  mundo.', 'Hola mundo.').summary.es") == "Solo cambian los espacios"


def test_what_moved_is_neither_out_nor_new():
    p = BEFORE.split("\n\n")
    got = run("return c.plain(c.compare(v[0], v[1]))", BEFORE, "\n\n".join([p[0], p[2], p[1]]))
    assert [(c["op"], c["how"]) for c in got["changes"]] == [("move", "paragraph")] and got["summary"]["es"] == "El párrafo 2 pasa al final"


def test_any_choice_of_changes_gives_a_whole_text():
    got = run("""const r = c.compare(v[0], v[1]); const ids = r.changes.map((x) => x.id);
      return { all: c.merge(v[0], v[1], ids), none: c.merge(v[0], v[1], []), first: c.merge(v[0], v[1], [ids[0]]), second: c.merge(v[0], v[1], [ids[1]]) };""", BEFORE, AFTER)
    assert got["all"] == AFTER and got["none"] == BEFORE
    assert got["first"] == BEFORE.replace(BEFORE.split(". ")[0] + ".", "Marta llegó al faro de noche, con el viento en contra.")
    assert got["second"] == "\n\n".join([BEFORE.split("\n\n")[0], BEFORE.split("\n\n")[2]])


def test_the_cut_is_the_one_of_the_proposals():
    texts = [BEFORE, AFTER, "—¿Hay alguien? —preguntó.\n\n\n* * *\n\nUno.  Dos…\nTres", "", "sin punto"]
    same = f"const p = await import({json.dumps((COMMONS / 'fam-proposals.js').as_uri())});"
    script = f"import * as c from {json.dumps((COMMONS / 'compare.js').as_uri())};\n{same}\nconsole.log(JSON.stringify({json.dumps(texts)}.map((t) => [c.passages(t), p.sentences(t)])));"
    for mine, theirs in json.loads(subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True).stdout):
        assert mine == theirs


def test_rows_are_followed_when_they_change_places():
    a = {"columns": ["Papel", "Importe", "Estado"], "rows": [["Luz", "86,42 €", "Pendiente"], ["Gas", "40,10 €", "Pagado"], ["Agua", "22,00 €", "Pagado"], ["Seguro", "310,00 €", "Pendiente"]]}
    b = {"columns": ["Papel", "Importe", "Estado", "IVA"], "rows": [["Seguro", "310,00 €", "Pagado", 21], ["Luz", "91,10 €", "Pendiente", 21], ["Agua", "22,00 €", "Pagado", 10], ["Teléfono", "35,00 €", "Pendiente", 21]]}
    got = run("const r = c.compare(v[0], v[1]); const cells = r.changes.filter((x) => x.how === 'cell').map((x) => x.id); return { r: c.plain(r), cells: c.merge(v[0], v[1], cells) };", a, b)
    assert [(c["op"], c["how"], c["label"]["es"]) for c in got["r"]["changes"]] == [
        ("add", "column", "IVA"), ("move", "row", "Seguro"), ("change", "cell", "Seguro, Estado"), ("change", "cell", "Luz, Importe"), ("remove", "row", "Gas"), ("add", "row", "Teléfono")]
    assert got["r"]["changes"][3]["delta"] == 4.68
    assert got["cells"] == {"columns": a["columns"], "rows": [["Luz", "91,10 €", "Pendiente"], a["rows"][1], a["rows"][2], ["Seguro", "310,00 €", "Pagado"]]}


def test_fields_have_their_name_and_a_picture_its_place():
    got = run("return c.plain(c.compare({ age: 34, scar: null, friends: [{ id: 1, name: 'Ana', age: 30 }] }, { age: 35, scar: 'en la ceja', friends: [{ id: 1, name: 'Ana', age: 31 }] }))")
    assert [c["label"]["es"] for c in got["changes"]] == ["Edad", "Cicatriz", "Ana (edad)"] and got["summary"]["es"].startswith("Edad: 34 → 35, Ana (edad): 30 → 31")
    got = run("""const pic = (spot) => { const w = 200, h = 150; const data = new Uint8ClampedArray(w * h * 4); let s = 7; for (let i = 0; i < w * h; i += 1) { s = (s * 16807 + (spot ? 11 : 0)) % 2147483647; const n = (s % 9) - 4; const x = i % w, y = (i - x) / w;
        const inside = spot && x > 150 && x < 180 && y > 10 && y < 40; data.set(inside ? [200, 30, 30, 255] : [90 + x / 4 + n, 120 + n, 140 + y / 3 + n, 255], i * 4); } return { as: 'image', pixels: { width: w, height: h, data } }; };
      const same = pic(false); const r = c.compare(same, pic(true)); return { r: c.plain(r), none: c.compare(same, { ...same }).same };""")
    assert got["none"] and [c["how"] for c in got["r"]["changes"]] == ["region"] and got["r"]["changes"][0]["label"]["es"] == "Arriba a la derecha"
