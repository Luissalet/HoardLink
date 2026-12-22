"""``hoard_link/fam_materials.py`` and its Node twin: the vocabulary, the manifest reader, the marks and the four routes."""

from __future__ import annotations

import json
import math
import re
import shutil
import struct
import subprocess
import textwrap
import wave
from pathlib import Path

import pytest

from hoard_link import fam_materials as fm

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "js" / "hoard-commons"

MANIFEST = {"id": "demo", "x-family": {"open": [{"uri": "hoard://demo/note/{id}", "path": "/n/{id}"}, {"uri": "hoard://demo/part/{id}", "path": "/p/{id}"}], "materials": {
    "v": 1,
    "things": [
        {"kind": "note", "type": "text", "label": {"es": "Nota", "en": "Note"}, "formats": ["text/markdown", "document/pdf", "link/url", "data/json"]},
        {"kind": "part", "type": "mesh", "label": {"es": "Pieza", "en": "Part"}, "formats": ["mesh/stl"]}],
    "accepts": [
        {"type": ["text/markdown", "text/plain"], "tool": "note_add", "args": {"body": "$text", "title": "$title?"}, "gives": {"kind": "note", "id": "note.id"},
         "does": {"es": "Guarda una nota", "en": "Saves a note"}},
        {"type": "image", "into": "note", "tool": "note_attach", "args": {"note_id": "$into", "path": "$path"}, "does": {"es": "Añade la imagen", "en": "Adds the image"}}],
    "delivers": [
        {"kind": "note", "tool": "note_say", "args": {"id": "$id"}, "gives": {"type": "audio/wav", "path": "file"}, "time": "minutes",
         "does": {"es": "La lee en voz alta", "en": "Reads it aloud"}, "wait": {"job": "job", "tool": "job_get", "args": {"id": "$job"}, "state": "state", "done": "done"}}]}}}


def test_vocabulary_and_kinship():
    assert fm.split_type("Mesh/STL") == ("mesh", "stl") and fm.split_type("image/jpg") == ("image", "jpeg")
    with pytest.raises(ValueError):
        fm.split_type("cosa/x")
    assert fm.fits("mesh/stl", "mesh") and fm.fits("mesh/stl", "mesh/stl") and not fm.fits("mesh/3mf", "mesh/stl")
    assert not fm.fits("mesh", "mesh/stl")
    assert fm.fits("deck/pdf", "document/pdf") and fm.fits("quote/json", "text") and not fm.fits("document/pdf", "deck/pdf")
    for have, ways in fm.KIN.items():
        assert fm.is_type(have) and all(fm.is_type(w) for w in ways)
    assert all(fm.is_type(t) for t in fm.EXTENSIONS.values())
    assert (JS / "family-materials.json").read_text(encoding="utf-8") == fm.VOCABULARY_JSON


def test_manifest_reader_keeps_the_good_and_names_the_bad():
    read = fm.read_declaration(MANIFEST)
    assert read["errors"] == [] and read["warnings"] == []
    assert [e["id"] for e in read["accepts"]] == ["note_add", "note_attach"]
    assert read["accepts"][1]["gives"] == [{"kind": "note", "into": True}]
    broken = json.loads(json.dumps(MANIFEST))
    rows = broken["x-family"]["materials"]
    rows["accepts"].append({"type": "cosa", "tool": "x", "args": {}, "gives": {"kind": "nada", "id": "id"}, "does": {"es": "Hace"}, "time": "days"})
    read = fm.read_declaration(broken)
    assert len(read["accepts"]) == 2
    said = " ".join(read["errors"])
    for word in ("vocabulary", "no argument", "nada", "does needs", "time must"):
        assert word in said
    assert fm.read_declaration({"id": "x"})["declared"] is False


def test_tools_are_compared_with_the_declaration():
    read = fm.read_declaration(MANIFEST)
    tools = [{"name": "note_add", "inputSchema": {"properties": {"body": {}, "title": {}, "reason": {}}, "required": ["body", "reason"]}},
             {"name": "note_attach", "inputSchema": {"properties": {"note_id": {}, "file": {}}, "required": ["note_id", "file"]}},
             {"name": "note_say", "inputSchema": {"properties": {"id": {}}}}]
    said = fm.check_tools(read, tools)
    assert said == ["accepts note_attach: note_attach takes no argument path", "accepts note_attach: note_attach needs file and nothing fills it",
                    "delivers note_say: the app has no tool job_get"]


def test_marks_and_paths():
    args = {"a": "$text", "b": "$title?", "c": {"d": ["$uri", "$lang?"], "e": "Sobre ${title}"}, "f": 2}
    assert fm.marks_in(args) == {"text", "title", "uri", "lang"}
    assert fm.fill(args, {"text": "x", "uri": "u"}) == {"a": "x", "c": {"d": ["u"], "e": "Sobre "}, "f": 2}
    with pytest.raises(KeyError):
        fm.fill(args, {"uri": "u"})
    answer = {"deck": {"id": 7}, "files": [{"path": "/a"}]}
    assert fm.pick(answer, "deck.id") == 7 and fm.pick(answer, "files.0.path") == "/a"
    assert fm.pick(answer, ["nope", "files.0.path"]) == "/a" and fm.pick(answer, "files.3.path") is None


def test_dates():
    assert fm.iso("2026-12-21 20:01:00") == "2026-12-21T20:01:00Z" == fm.iso("2026-12-21T21:01:00+01:00")
    assert fm.iso(1766347260) == fm.iso(1766347260000) == "2025-12-21T20:01:00Z"
    assert fm.iso("ayer") is None and fm.iso("2026-12-21") == "2026-12-21T00:00:00Z"


def _stl(path: Path, side: float = 10.0) -> Path:
    corners = [(0, 0, 0), (side, 0, 0), (0, side, 0), (0, 0, side * 2)]
    faces = [(0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)]
    path.write_bytes(b"\0" * 80 + struct.pack("<I", len(faces)) + b"".join(struct.pack("<12fH", 0, 0, 0, *corners[a], *corners[b], *corners[c], 0) for a, b, c in faces))
    return path


def _wav(path: Path, seconds: float = 1.0) -> Path:
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(1), fh.setsampwidth(2), fh.setframerate(8000)
        fh.writeframes(b"".join(struct.pack("<h", int(20000 * math.sin(i / 5) * (i / (8000 * seconds)))) for i in range(int(8000 * seconds))))
    return path


def test_blocks_read_their_files(tmp_path):
    sound = fm.audio(_wav(tmp_path / "a.wav"))
    assert sound["seconds"] == 1.0 and 200 <= len(sound["peaks"]) <= 240 and max(sound["peaks"]) == 1.0 and sound["peaks"][0] < 0.1
    assert fm.mesh(_stl(tmp_path / "p.stl"))["size_mm"] == [10.0, 10.0, 20.0]
    (tmp_path / "t.csv").write_text("a;b\n1;2\n3;4\n", encoding="utf-8")
    assert fm.table_file(tmp_path / "t.csv") == {"as": "table", "columns": ["a", "b"], "rows": [["1", "2"], ["3", "4"]], "total": 2}
    assert fm.facts([(("Importe", "Amount"), "12 €"), ("Nada", None)])["items"] == [{"label": {"es": "Importe", "en": "Amount"}, "value": "12 €"}]


def _app(tmp_path: Path):
    fastapi = pytest.importorskip("fastapi")
    (tmp_path / "faustus-plugin.json").write_text(json.dumps(MANIFEST), encoding="utf-8")
    pdf = tmp_path / "n.pdf"
    pdf.write_bytes(b"%PDF-1.4 demo")
    stl, wav_ = _stl(tmp_path / "p.stl"), _wav(tmp_path / "a.wav")
    notes = {str(i): f"Nota {i}" for i in range(1, 5)}

    def things(q):
        if q.wants("note"):
            for i, title in notes.items():
                if q.id in (None, i):
                    yield fm.thing("note", i, title, updated=f"2026-12-0{i} 10:00:00", summary="café" if i == "2" else "",
                                   **({"type": "document", "formats": ["document/pdf"]} if i == "3" else {}))
        if q.wants("part"):
            yield fm.thing("part", "p/1", "Soporte", updated="2026-12-20", revision="v3", project="hoard://atlas/project/3")

    async def preview(ref):
        if ref.kind == "part":
            return [fm.mesh(stl, image=pdf), fm.audio(wav_)]
        return ref.id in notes and [fm.gallery([fm.image(pdf, "uno"), "/api/x.png"]), fm.text(notes[ref.id], format="markdown")]

    def material(ref, type_):
        if ref.id not in notes and ref.kind == "note":
            return None
        return {"text/markdown": fm.content("# " + notes.get(ref.id, "")), "document/pdf": pdf, "link/url": "http://x.test/1", "data/json": fm.data({"a": 1}),
                "mesh/stl": fm.file(stl)}[type_]

    app = fastapi.FastAPI()

    @app.get("/{path:path}")
    def spa(path: str):
        return {"spa": path}
    fm.install_fastapi(app, "demo", things=things, preview=preview, material=material, manifest=str(tmp_path / "faustus-plugin.json"))
    return app


def _checks(get):
    """The same questions to the Python and the Node server: ``get(path) -> (status, headers, bytes)``."""
    def js(path, status=200):
        got = get(path)
        assert got[0] == status, (path, got)
        return json.loads(got[2])
    body = js("/api/family/things?limit=3")
    assert body["app"] == "demo" and body["more"] is True and [t["title"] for t in body["things"]] == ["Soporte", "Nota 4", "Nota 3"]
    part = body["things"][0]
    assert part["uri"] == "hoard://demo/part/p%2F1" and part["type"] == "mesh" and part["revision"] == "v3" and part["updated"] == "2026-12-20T00:00:00Z"
    assert part["project"] == {"uri": "hoard://atlas/project/3", "title": ""} and part["formats"] == ["mesh/stl"]
    assert [t["title"] for t in js("/api/family/things?q=nota%202%20cafe")["things"]] == ["Nota 2"]
    assert [t["kind"] for t in js("/api/family/things?type=mesh")["things"]] == ["part"]
    assert len(js("/api/family/things?since=2026-12-03T00:00:00Z&kind=note")["things"]) == 2
    one = js("/api/family/things?uri=hoard%3A%2F%2Fdemo%2Fnote%2F2")["things"]
    assert len(one) == 1 and one[0]["revision"].startswith("r-")
    js("/api/family/things?uri=hoard%3A%2F%2Fotra%2Fnote%2F2", 400)
    js("/api/family/things?uri=hoard%3A%2F%2Fdemo%2Fnote%2F9", 404)

    view = js("/api/family/things/preview?uri=hoard%3A%2F%2Fdemo%2Fnote%2F2")
    assert view["type"] == "text" and view["title"] == "Nota 2" and [b["as"] for b in view["blocks"]] == ["gallery", "text"]
    images = view["blocks"][0]["images"]
    assert "file" not in images[0] and images[1]["src"] == "/api/x.png" and get(images[0]["src"])[2] == b"%PDF-1.4 demo"
    view = js("/api/family/things/preview?uri=hoard%3A%2F%2Fdemo%2Fpart%2Fp%252F1")
    solid, sound = view["blocks"]
    assert solid["size_mm"] == [10, 10, 20] and solid["format"] == "stl" and sound["seconds"] == 1
    assert get(solid["image"])[2].startswith(b"%PDF") and len(get(solid["src"])[2]) == 84 + 200
    js("/api/family/things/preview?uri=hoard%3A%2F%2Fdemo%2Fnote%2F9", 404)

    base = "/api/family/material?uri=hoard%3A%2F%2Fdemo%2Fnote%2F2"
    first = js(base)
    assert first["type"] == "text/markdown" and first["text"] == "# Nota 2" and first["name"] == "Nota 2.md" and first["revision"] == one[0]["revision"]
    assert js(base + "&type=mesh,document")["type"] == "document/pdf" and js(base + "&type=link")["url"] == "http://x.test/1"
    assert js(base + "&type=data/json")["json"] == {"a": 1} and js(base + "&type=text/plain")["type"] == "text/markdown"
    refused = js(base + "&type=audio", 406)
    assert refused["reason"] == "no_format" and len(refused["formats"]) == 4
    status, headers, raw = get(js(base + "&type=document/pdf")["src"])
    assert raw == b"%PDF-1.4 demo" and headers["x-material-type"] == "document/pdf" and headers["content-type"] == "application/pdf"
    js("/api/family/material?uri=hoard%3A%2F%2Fdemo%2Fnote%2F9", 404)

    # a row that says its own type and formats is that, not what its kind is
    assert [t["title"] for t in js("/api/family/things?type=document")["things"]] == ["Nota 3"]
    assert [t["title"] for t in js("/api/family/things?type=text")["things"]] == ["Nota 4", "Nota 2", "Nota 1"]
    assert js("/api/family/things?type=text&limit=1")["more"] is True and js("/api/family/things?type=mesh&kind=note")["things"] == []
    other = "/api/family/material?uri=hoard%3A%2F%2Fdemo%2Fnote%2F3"
    assert js(other)["type"] == "document/pdf" and js(other + "&type=text", 406)["formats"] == ["document/pdf"]


def test_routes_python(tmp_path):
    app = _app(tmp_path)
    from fastapi.testclient import TestClient
    client = TestClient(app)

    def get(path):
        r = client.get(path)
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, r.content
    _checks(get)
    assert client.get("/otra").json() == {"spa": "otra"}


NODE_APP = """
import http from "node:http"; import fs from "node:fs"; import path from "node:path";
import * as m from %(module)s;
const dir = process.argv[2], routes = new Map();
const app = { get: (p, fn) => routes.set(p, fn) };
const pdf = path.join(dir, "n.pdf"), stl = path.join(dir, "p.stl"), wav = path.join(dir, "a.wav");
const notes = { 1: "Nota 1", 2: "Nota 2", 3: "Nota 3", 4: "Nota 4" };
m.installMaterials(app, { app: "demo", manifest: path.join(dir, "faustus-plugin.json"),
  things: (q) => [...(q.wants("note") ? Object.entries(notes).filter(([i]) => q.id === null || q.id === i).map(([i, t]) => m.thing("note", i, t, { updated: `2026-12-0${i} 10:00:00`, summary: i === "2" ? "café" : "", ...(i === "3" ? { type: "document", formats: ["document/pdf"] } : {}) })) : []),
    ...(q.wants("part") ? [m.thing("part", "p/1", "Soporte", { updated: "2026-12-20", revision: "v3", project: "hoard://atlas/project/3" })] : [])],
  preview: async (ref) => ref.kind === "part" ? [m.mesh(stl, { image: pdf }), m.audio(wav)] : notes[ref.id] ? [m.gallery([m.image(pdf, "uno"), "/api/x.png"]), m.text(notes[ref.id], { format: "markdown" })] : null,
  material: (ref, type) => ref.kind === "note" && !notes[ref.id] ? null : { "text/markdown": m.content("# " + notes[ref.id]), "document/pdf": m.file(pdf), "link/url": "http://x.test/1", "data/json": m.data({ a: 1 }), "mesh/stl": m.file(stl) }[type] });
const server = http.createServer((req, res) => {
  const u = new URL(req.url, "http://x"), fn = routes.get(u.pathname);
  res.set = (k, v) => { for (const [a, b] of typeof k === "object" ? Object.entries(k) : [[k, v]]) res.setHeader(a, b); return res; };
  res.status = (s) => { res.statusCode = s; return res; };
  res.type = (t) => res.set("content-type", t);
  res.json = (b) => { res.type("application/json").end(JSON.stringify(b)); return res; };
  res.send = (b) => { res.end(b); return res; };
  res.sendFile = (f) => { fs.createReadStream(f).pipe(res); return res; };
  if (!fn) return res.status(404).json({});
  fn({ query: Object.fromEntries(u.searchParams), path: u.pathname }, res);
});
server.listen(0, "127.0.0.1", () => console.log(server.address().port));
"""


def test_routes_node_answer_the_same(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    (tmp_path / "faustus-plugin.json").write_text(json.dumps(MANIFEST), encoding="utf-8")
    (tmp_path / "n.pdf").write_bytes(b"%PDF-1.4 demo")
    _stl(tmp_path / "p.stl"), _wav(tmp_path / "a.wav")
    script = tmp_path / "app.mjs"
    script.write_text(NODE_APP.replace("%(module)s", json.dumps((JS / "materials.js").as_uri())), encoding="utf-8")
    proc = subprocess.Popen([node, str(script), str(tmp_path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        port = int(proc.stdout.readline())
        import urllib.error
        import urllib.request

        def get(path):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=20) as r:
                    return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
            except urllib.error.HTTPError as exc:
                return exc.code, {}, exc.read()
        _checks(get)
    finally:
        proc.kill()
        proc.communicate()


def test_node_checker_agrees(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    good = tmp_path / "faustus-plugin.json"
    good.write_text(json.dumps(MANIFEST), encoding="utf-8")
    done = subprocess.run([node, str(JS / "materials.js"), "check", str(good)], capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0 and "2 things, 2 accepts, 1 delivers" in done.stdout, done.stdout + done.stderr
    broken = json.loads(json.dumps(MANIFEST))
    broken["x-family"]["materials"]["accepts"][0].update(type="cosa", time="days")
    good.write_text(json.dumps(broken), encoding="utf-8")
    done = subprocess.run([node, str(JS / "materials.js"), "check", str(good)], capture_output=True, text=True, encoding="utf-8")
    mine = fm.read_declaration(broken)["errors"]
    said = [line[7:] for line in done.stdout.splitlines() if line.startswith("error: ")]
    assert done.returncode == 1 and len(said) == len(mine) == 2


def test_light_copy_of_a_large_stl(tmp_path):
    np = pytest.importorskip("numpy")
    n = 260
    u = np.linspace(0, math.pi, n)
    v = np.linspace(0, 2 * math.pi, n)
    a, b = np.meshgrid(u, v, indexing="ij")
    p = np.stack([np.sin(a) * np.cos(b), np.sin(a) * np.sin(b), np.cos(a)], -1).astype("f4") * 50
    quads = np.concatenate([np.stack([p[:-1, :-1], p[1:, :-1], p[1:, 1:]], 2).reshape(-1, 3, 3), np.stack([p[:-1, :-1], p[1:, 1:], p[:-1, 1:]], 2).reshape(-1, 3, 3)])
    kind = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    out = np.zeros(len(quads), dtype=kind)
    out["v"] = quads
    big = tmp_path / "big.stl"
    big.write_bytes(b"\0" * 80 + struct.pack("<I", len(out)) + out.tobytes())
    light = fm.light_stl(str(big), max_bytes=1_500_000)
    assert light != str(big) and Path(light).stat().st_size <= 1_500_000
    assert all(abs(x - y) < 1.5 for x, y in zip(fm.stl_size(light), fm.stl_size(str(big))))


def test_contract_text_is_in_step():
    doc = (ROOT / "docs" / "commons" / "materials.es.md").read_text(encoding="utf-8")
    listed = set(re.findall(r"^\| `([a-z]+)` \|", doc.split("## 2.")[0], re.M))
    assert listed == set(fm.TYPES)
    for path in (fm.THINGS_PATH, fm.PREVIEW_PATH, fm.MATERIAL_PATH):
        assert path in doc
    example = json.loads("{" + textwrap.dedent(re.search(r"```json\n(\"x-family\".*?)\n```", doc, re.S).group(1)) + "}")
    assert fm.read_declaration(example)["errors"] == []


def test_facts_take_pairs_and_rows_already_labelled():
    want = {"as": "facts", "items": [{"label": {"es": "Importe", "en": "Amount"}, "value": "12"}]}
    assert fm.facts([(("Importe", "Amount"), 12), (("Nada", "Nothing"), "")]) == want
    assert fm.facts([{"label": {"es": "Importe", "en": "Amount"}, "value": 12}, {"label": "Vacío", "value": None}]) == want
