"""js/hoard-commons/fam-inlays.js behaves like hoard_link/fam_inlays.py: the same marks, parts and forms over the same folder, a changed
original as a proposal, and the routes, asked to a real Hub."""

from __future__ import annotations

import json
import subprocess

import pytest

from hoard_link import fam_inlays
from tests.commons.jsrun import JS_DIR, node

from .test_embeds import _again, family, table, wait_for  # noqa: F401 - the fixtures

pytest.importorskip("numpy")
pytest.importorskip("pymupdf")

PARTS = ["rows=1-12;cols=Mes,Ventas", "cols=A%2CB,C%3BD;rows=3", "rows=4-", "page=03", "area=0,.25,2,0.5", "view=-0.9500,0.5,1,0,0", "view=1,0.5,2", "t=12-40.5",
         "quote=El 3%25 %22así%22;before=a;after=b", "section=Dudas %26 tareas", "show=bars;nada=1;rows=x", "block=1", "", "t=70-", "rows=9-2"]

SCRIPT = r"""
import assert from "node:assert/strict"; import fs from "node:fs"; import http from "node:http"; import path from "node:path";
import * as z from "%(dir)s/fam-inlays.js"; import { createProposals } from "%(dir)s/fam-proposals.js"; import { configure } from "%(dir)s/../hoard-link.js";
const { mode, dir, parts, marks, folder, hub, uris } = JSON.parse(fs.readFileSync(0, "utf8"));
const out = (value) => fs.writeSync(1, JSON.stringify(value));
if (mode === "forms") {
  const its = z.createInlays({ app: "desk", dataDir: folder });
  out({ parts: parts.map((p) => [z.normalPart(p), z.partLabel(p), z.partLabel(p, "en")]), marks: marks.map((m) => [z.markText(z.markOf(m)), z.markData(z.markOf(m))]), text: ["html", "markdown", "text"].map((to) => its.bake(`Antes ${marks.join(" y ")} después`, to)),
    changed: marks.flatMap((a) => marks.map((b) => z.whatChanged(its.snapshot(z.markOf(a).seen), its.snapshot(z.markOf(b).seen)))) });
} else {
  configure({ app: "desk", dataDir: dir, hub }); const docs = { 1: { title: "Informe", body: "Hola.", parts: [{ id: "x", kind: "figure" }] } };
  const proposals = createProposals({ app: "desk", dataDir: dir });
  proposals.kind("doc", { load: (id) => docs[id] && structuredClone(docs[id]), title: (id) => docs[id].title, apply(ref, value) { if (ref.parts.length === 1) docs[ref.id][ref.parts[0]] = value; else docs[ref.id].parts = docs[ref.id].parts.map((p) => (p.id === ref.parts[1] ? { ...value, id: p.id } : p)); } });
  const its = z.createInlays({ app: "desk", dataDir: dir, proposals, title: (uri) => docs[uri.split("/").at(-1)].title, refit: (block, snap, mark) => ({ ...block, rows: snap.blocks[0].rows.length, embed: z.markData(mark) }) });
  const routes = []; const app = { get: (p, h) => routes.push(["GET", p, h]), post: (p, h) => routes.push(["POST", p, h]) }; z.installInlays(app, () => its);
  const server = http.createServer(async (req, res) => {
    let raw = ""; for await (const c of req) raw += c; req.body = raw ? JSON.parse(raw) : {};
    for (const [method, pattern, handler] of routes) { const m = new RegExp(`^${pattern.replace(/:(\w+)/g, "(?<$1>[^/]+)")}$`).exec(req.url); if (method !== req.method || !m) continue;
      req.params = m.groups || {}; res.set = (k, v) => { for (const [a, b] of Object.entries(typeof k === "string" ? { [k]: v } : k)) res.setHeader(a, b); return res; }; res.status = (n) => { res.statusCode = n; return res; }; res.type = (t) => res.set("Content-Type", t); res.send = (b) => res.end(b); res.json = (b) => res.type("application/json").end(JSON.stringify(b)); return handler(req, res); }
    res.statusCode = 404; return res.end();
  }).listen(0, "127.0.0.1"); await new Promise((ok) => server.once("listening", ok)); const base = `http://127.0.0.1:${server.address().port}`;
  const post = async (at, body) => { const r = await fetch(base + z.PATH + at, { method: "POST", body: JSON.stringify(body) }); return [r.status, await r.json()]; };
  const HOST = "hoard://desk/doc/1"; const say = async (what) => { out({ say: what }); fs.writeSync(1, "\n"); await new Promise((ok) => { const wait = setInterval(() => { if (fs.existsSync(path.join(dir, what))) { clearInterval(wait); ok(); } }, 50); }); };

  let [status, made] = await post("", { uri: uris[0], part: "rows=1-2", host: HOST, title: "Ventas" }); assert.equal(status, 200, JSON.stringify(made));
  assert.deepEqual(made.snapshot.blocks[0].columns, ["Mes", "Ventas", "Gastos"]); docs[1].body = `Hola.\n\n${made.mark}\n\nAdiós.`; const first = docs[1].body;
  [status, made] = await post("", { uri: uris[1], host: HOST }); assert.equal(made.snapshot.blocks[0].as, "mesh"); const shot = await fetch(base + made.snapshot.blocks[0].image); assert.equal(shot.headers.get("content-type").split(";")[0], "image/png"); assert.match(shot.headers.get("content-security-policy"), /sandbox/);
  [status, made] = await post("", { uri: uris[0], host: HOST }); docs[1].parts[0].embed = made.embed;
  assert.equal((await fetch(`${base}${z.PATH}/${made.embed.seen}`)).headers.get("cache-control"), "private, max-age=31536000, immutable");
  assert.deepEqual((await post("", { uri: HOST, host: HOST }))[1].reason, "loop"); assert.equal((await post("", { uri: "hoard://sheets/table/none" }))[0] >= 400, true);
  let [, seen] = await post("/check", { host: HOST }); assert.deepEqual(seen.items.map((i) => i.state), ["same", "same"]); await its.telling;
  await say("changed");
  [, seen] = await post("/check", { host: HOST }); assert.deepEqual(seen.items.map((i) => [i.state, i.decided]), [["changed", "pending"], ["changed", "pending"]]); assert.equal(seen.items[0].reason, "El original tiene 1 celda distinta");
  assert.equal(docs[1].body, first); const pid = seen.items[0].proposal; const list = await proposals.get(pid); assert.equal(list.changes.length, 2); assert.equal(list.session, "embeds");
  const [text, block] = [list.changes.find((c) => c.path === "body"), list.changes.find((c) => c.path !== "body")];
  await proposals.decide(pid, { keep: [text.id], discard: [block.id] }); assert.match(docs[1].body, new RegExp(`seen="${seen.items[0].now}"`)); assert.match(docs[1].body, /^Hola\.\n\n<hoard-embed .*\n\nAdiós\.$/s);
  [, seen] = await post("/check", { host: HOST }); assert.deepEqual(seen.items.map((i) => [i.state, i.decided]), [["same", undefined], ["changed", "discarded"]]); assert.equal((await proposals.list({ uri: HOST })).proposals.length, 0);
  const tool = await proposals.callTool("embed_check", { host: HOST }); assert.equal(tool.ok, true); assert.ok(proposals.catalog().some((t) => t.name === "embed_make"));
  await its.tell(HOST); await say("stopped");
  configure({ app: "desk", dataDir: dir, hub: "http://127.0.0.1:9" }); [, seen] = await post("/check", { host: HOST }); assert.deepEqual(seen.items.map((i) => i.state), ["unknown", "unknown"]);
  assert.match((await post("/bake", { text: docs[1].body, to: "text" }))[1].text, /Febrero\t/); server.close(); out({ done: true });
}
"""


def run(asked, **more):
    script = JS_DIR.parent / "hoard-commons"
    return subprocess.Popen([node(), "--input-type=module", "-e", SCRIPT % {"dir": script.as_posix()}], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", **more), json.dumps(asked)


def test_both_twins_read_and_write_the_same(tmp_path, table):  # noqa: F811
    own = fam_inlays.Inlays(tmp_path, "desk", ask=table.host.ask)
    marks = [own.make(uri, part)["mark"] for uri, part in (("hoard://sheets/table/1", "rows=1-2"), ("hoard://sheets/table/1", "rows=2-4;cols=Mes,Gastos"), ("hoard://sheets/table/1", "show=line"),
                                                          ("hoard://shop/model/1", ""), ("hoard://notes/note/1", ""), ("hoard://notes/person/7", ""), ("hoard://notes/note/1", "quote=La entrega será el 12 de marzo."))]
    child, asked = run({"mode": "forms", "parts": PARTS, "marks": marks, "folder": str(tmp_path)})
    out, err = child.communicate(asked, timeout=60)
    assert child.returncode == 0, err
    got = json.loads(out)
    assert got["parts"] == [[fam_inlays.normal_part(p), fam_inlays.part_label(p), fam_inlays.part_label(p, "en")] for p in PARTS]
    assert got["marks"] == [[m, fam_inlays.mark_of(m).data()] for m in marks]
    text = f"Antes {' y '.join(marks)} después"
    assert got["text"] == [own.bake(text, to) for to in ("html", "markdown", "text")]
    snaps = [own.snapshot(fam_inlays.mark_of(m).seen) for m in marks]
    assert got["changed"] == [fam_inlays.what_changed(a, b) for a in snaps for b in snaps]


def test_a_node_app_shows_things_and_gets_what_changes(table):  # noqa: F811
    folder = table.desk.folder / "data"                                       # with the token the Hub knows it by
    child, asked = run({"mode": "flow", "dir": str(folder), "hub": table.hub.config.url, "uris": ["hoard://sheets/table/1", "hoard://shop/model/1"]})
    child.stdin.write(asked)
    child.stdin.close()

    def said():
        line = child.stdout.readline()
        assert line, child.stderr.read()
        return json.loads(line)
    assert said() == {"say": "changed"}
    table.sheets.put("table", "1", "Ventas", "Mes;Ventas;Gastos\nEnero;10;4\nFebrero;99;5\nMarzo;30;6\nAbril;40;7")
    _again(table)
    (folder / "changed").write_text("")
    assert said() == {"say": "stopped"}
    wait_for(lambda: len(table.hub.facet("embeds").around("hoard://sheets/table/1")["in"]) == 2)
    (folder / "stopped").write_text("")
    assert said() == {"done": True}
    child.wait(20)
