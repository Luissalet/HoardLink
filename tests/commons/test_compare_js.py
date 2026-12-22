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


def test_two_solids_say_how_much_and_where():
    script = f"""import {{ compareMeshes, trianglesOf }} from {json.dumps((COMMONS / 'compare-mesh.js').as_uri())}; import * as c from {json.dumps((COMMONS / 'compare.js').as_uri())};
      const box = (x0, y0, z0, x1, y1, z1) => {{ const v = [[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0], [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]];
        return [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]].flatMap((t) => t.flatMap((i) => v[i])); }};
      const say = (a, b, more = {{}}) => {{ const r = c.compare({{ as: 'mesh', src: 'a', ...more.a }}, {{ as: 'mesh', src: 'b', ...more.b, against: compareMeshes(new Float32Array(a), new Float32Array(b)) }}); return [r.summary.es, r.changes.map((x) => [x.how, x.delta ?? null])]; }};
      const plate = box(0, 0, 0, 40, 20, 10); const peg = box(5, 5, 10, 10, 10, 18);
      console.log(JSON.stringify([say(plate, box(0, 0, 0, 52, 20, 10)), say(plate, box(0, 0, 0, 52, 20, 10), {{ a: {{ grams: 20 }}, b: {{ grams: 12 }} }}), say(plate, box(100, 50, 0, 140, 70, 10)), say([...plate, ...peg], box(0, 0, 0, 40, 10, 20)),
        say([...box(0, 0, 0, 40, 20, 30), ...box(5, 20, 5, 10, 24, 10)], [...box(0, 0, 0, 40, 20, 30), ...box(5, 20, 5, 10, 24, 10), ...box(18, 5, 30, 22, 9, 30.0)].slice(0, 216)), trianglesOf('solid x\\nfacet normal 0 0 1\\nouter loop\\nvertex 0 0 0\\nvertex 1 0 0\\nvertex 0 1 0\\nendloop\\nendfacet\\nendsolid').length]));"""
    wider, lighter, moved, turned, same, corners = json.loads(subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    assert wider == ["12 mm más ancha, 2,4 cm³ más", [["width", 12], ["volume", 2.4], ["place", 12]]]
    assert lighter[0] == "12 mm más ancha, 8 g menos"
    assert moved == ["La misma pieza, en otro sitio", [["origin", None]]]
    assert turned[1][0] == ["height", -8] and ["turned", None] in turned[1]                       # lying another way: the turn is undone before measuring
    assert same == ["Sin cambios", []] and corners == 9


def test_fields_have_their_name_and_a_picture_its_place():
    got = run("return c.plain(c.compare({ age: 34, scar: null, friends: [{ id: 1, name: 'Ana', age: 30 }] }, { age: 35, scar: 'en la ceja', friends: [{ id: 1, name: 'Ana', age: 31 }] }))")
    assert [c["label"]["es"] for c in got["changes"]] == ["Edad", "Cicatriz", "Ana (edad)"] and got["summary"]["es"].startswith("Edad: 34 → 35, Ana (edad): 30 → 31")
    got = run("""const pic = (spot) => { const w = 200, h = 150; const data = new Uint8ClampedArray(w * h * 4); let s = 7; for (let i = 0; i < w * h; i += 1) { s = (s * 16807 + (spot ? 11 : 0)) % 2147483647; const n = (s % 9) - 4; const x = i % w, y = (i - x) / w;
        const inside = spot && x > 150 && x < 180 && y > 10 && y < 40; data.set(inside ? [200, 30, 30, 255] : [90 + x / 4 + n, 120 + n, 140 + y / 3 + n, 255], i * 4); } return { as: 'image', pixels: { width: w, height: h, data } }; };
      const same = pic(false); const r = c.compare(same, pic(true)); return { r: c.plain(r), none: c.compare(same, { ...same }).same };""")
    assert got["none"] and [c["how"] for c in got["r"]["changes"]] == ["region"] and got["r"]["changes"][0]["label"]["es"] == "Arriba a la derecha"


def test_the_same_short_for_a_card():
    look = "return c.glance(v[0], v[1], v[2]).lines.map((l) => [l.label && l.label.es, l.parts])"
    assert run(look, "Hola a todos. Llueve. No hay llave.", "Hola a todas. Llueve.") == [[None, [["=", "Hola a "], ["-", "todos"], ["+", "todas"], ["=", ". Llueve. "], ["-", "No hay llave."]]]]
    long = [f"La frase número {n} dice una cosa distinta de las otras {n * 7}." for n in range(40)]
    after = [*long[:20], long[20].replace("distinta", "igual"), *long[21:]]
    (_, parts), = run(look, " ".join(long), " ".join(after))
    assert parts[1:3] == [["-", "distinta"], ["+", "igual"]] and parts[0][1].startswith("…") and parts[3][1].endswith("…") and len(parts[0][1]) < 70
    # an item is called by its name, though it is followed by its id
    was = [{"id": "a", "name": "Marta", "edad": 34}, {"id": "b", "name": "Hugo", "edad": 40}]
    now = [{"id": "a", "name": "Marta", "edad": 35}, {"id": "c", "name": "Ana", "edad": 20}]
    assert run(look, was, now) == [["Marta, edad", [["-", {"es": "34", "en": "34"}], ["+", {"es": "35", "en": "35"}]]], ["Hugo", [["-", {"es": "40", "en": "40"}]]],
                                   ["Ana", [["+", {"es": "20", "en": "20"}]]]]
    got = run("return c.glance(v[0], v[1], {most: 1})", was, now)
    assert len(got["lines"]) == 1 and got["more"] == 2 and got["summary"]["es"] == "Marta, edad: 34 → 35, fila nueva, «Ana», fuera «Hugo»"


def test_what_a_change_is_is_said_beside_its_place():
    say = "return v[0].map((x) => c.whatIs(x).es)"
    assert run(say, [{"op": "change", "how": "length", "delta": -1.4}, {"op": "move", "how": "shot", "pair": [2, 5], "before": 3}, {"op": "move", "how": "row"}, {"op": "add", "how": "picture"},
                     {"op": "change", "how": "tone", "after": {"es": "más claro", "en": "lighter"}}, {"op": "change", "how": "cell"}]) == ["1,4 s menos", "antes, 3", "cambia de sitio", "se añade", "más claro", ""]
    film = {"changes": [{"op": "change", "how": "length", "path": "shots/2", "label": {"es": "Plano 2", "en": "Shot 2"}, "before": 4, "after": 2.6, "delta": -1.4, "pair": [1, 1], "at": [[3, 7], [3, 5.6]]}], "clauses": [], "plan": {}, "measures": {}}
    got = run("return c.glance({ as: 'video', src: 'a' }, { as: 'video', src: 'b', against: v[0] }).lines", film)
    assert got == [{"id": "c1", "label": {"es": "Plano 2", "en": "Shot 2"}, "parts": [[">", {"es": "1,4 s menos", "en": "1.4 s less"}]]}]
