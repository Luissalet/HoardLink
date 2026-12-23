"""js/hoard-commons/fam-proposals.js behaves like hoard_link/fam_proposals.py: the same rules over a synchronous app with a
database, an app that only answers with promises, the store that Python reads and the routes."""

from __future__ import annotations

import json
import subprocess

import pytest

from hoard_link import fam_proposals as fp
from tests.commons.jsrun import JS_DIR, node, run_js

NOTES = ("Las ventas suben un 12 % en el trimestre. El margen se mantiene en el 31 %. Falta cerrar el dato de Lisboa. "
         "Hay que dar las gracias al equipo de campo. La siguiente revisión es en marzo.")

SCRIPT = r"""
import assert from "node:assert/strict";
import fs from "node:fs"; import path from "node:path";
import { createProposals, installProposals, proposalTools, COMMON_TOOLS, MISSING } from "%(dir)s/fam-proposals.js";
import { openDatabase } from "%(dir)s/server.js";
import { makeAgentRoutes } from "%(dir)s/express.js";
import { call as familyCall } from "%(dir)s/../hoard-link.js";
const [dir, NOTES] = process.argv.slice(2);
const URI = "hoard://demo/deck/d1";

function demo(name) {
  const dataDir = path.join(dir, name);
  const db = openDatabase(path.join(dataDir, "app.db"), { migrations: ["CREATE TABLE decks(id TEXT PRIMARY KEY, title TEXT); CREATE TABLE slides(id TEXT PRIMARY KEY, deck TEXT, position INTEGER, title TEXT, notes TEXT)"] });
  db.run("INSERT INTO decks VALUES ('d1', 'Trimestre')");
  [["a", "Portada"], ["b", "Ventas"], ["c", "Margen"], ["d", "Cierre"]].forEach(([id, title], i) => db.run("INSERT INTO slides VALUES (?, 'd1', ?, ?, ?)", id, i + 1, title, id === "b" ? NOTES : ""));
  const slides = () => db.all("SELECT id, title, notes FROM slides ORDER BY position").map((s) => ({ ...s }));
  const order = (ids) => ids.forEach((id, i) => db.run("UPDATE slides SET position = ? WHERE id = ?", i + 1, id));
  const app = { db, slides, order, writes: 0, sent: [],
    ids: () => slides().map((s) => s.id),
    title: (id) => slides().find((s) => s.id === id)?.title,
    patch(id, values) { app.writes += 1; for (const [k, v] of Object.entries(values)) { if (k === "title" && !v) throw Object.assign(new Error("A slide needs a title."), { code: "invalid", status: 400 }); db.run(`UPDATE slides SET ${k} = ? WHERE id = ?`, v, id); } },
    add(item, after) { return db.tx(() => { const ids = app.ids(); db.run("INSERT INTO slides VALUES (?, 'd1', 0, ?, ?)", item.id, item.title ?? "", item.notes ?? ""); ids.splice(ids.indexOf(after) + 1, 0, item.id); order(ids); return item.id; }); },
    load: (id) => { const d = db.get("SELECT title FROM decks WHERE id = ?", id); return d && { title: d.title, slides: slides() }; },
    apply(ref, value) {
      const [list, id, field] = ref.parts;
      if (list === "title") db.run("UPDATE decks SET title = ? WHERE id = ?", value, ref.id);
      else if (!field) { if (value === MISSING) db.run("DELETE FROM slides WHERE id = ?", id); else return `slides/${app.add(value, ref.after)}`; }
      else if (field === "@after") { const ids = app.ids().filter((x) => x !== id); ids.splice(value === null ? 0 : ids.indexOf(value) + 1, 0, id); order(ids); }
      else app.patch(id, { [field]: value });
      return undefined;
    } };
  const w = { readOnlyHint: false };
  app.tools = [
    { name: "slide_update", description: "Edit a slide.", annotations: w, run: ({ slide_id, title, notes }) => { app.patch(slide_id, { ...(title !== undefined ? { title } : {}), ...(notes !== undefined ? { notes } : {}) }); return { slide_id }; } },
    { name: "slide_add", description: "Add a slide.", annotations: w, run: (a) => ({ slide_id: app.add(a, a.after) }) },
    { name: "slide_delete", description: "Delete a slide.", annotations: w, run: (a) => { db.run("DELETE FROM slides WHERE id = ?", a.slide_id); return { ok: true }; } },
    { name: "deck_get", description: "Read.", annotations: { readOnlyHint: true }, run: () => app.load("d1") },
    { name: "ask_other", description: "Ask another app.", annotations: w, run: () => { familyCall("mopple", "x"); app.patch("a", { title: "IA" }); return {}; } },
    { name: "deck_send", description: "Send it.", annotations: w, run: async (a) => { app.sent.push(a.to); return { id: 1 }; }, undo: async () => { app.sent.pop(); } },
  ];
  app.events = [];
  app.p = createProposals({ app: "demo", dataDir, sandbox: (fn) => db.tx(fn), emit: (t, d) => app.events.push([t, d]) });
  return app;
}

function sync(name) {
  const app = demo(name);
  app.p.kind("deck", { load: app.load, apply: app.apply, label: (_d, p) => (p === "title" ? "Título" : ""), url: (id) => `/d/${id}` });
  app.p.tools(app.tools, { rehearse: ["slide_update", "slide_add", "slide_delete", "deck_get", "ask_other"] });
  return app;
}

const state = async (p, id) => Object.fromEntries((await p.get(id)).changes.map((c) => [c.n, c.status]));

const tests = {
  async decide() {
    const app = sync("decide"); const { p } = app;
    const after = NOTES.replace("12 %%", "9 %%").replace("Falta cerrar el dato de Lisboa. ", "").replace("en marzo", "en abril");
    const opened = await p.open(URI, "Ocho minutos", { changes: [{ path: "slides/b/notes", after }, { path: "title", after: "T" }, { path: "slides/c/title", after: "Aguanta" }] });
    assert.equal(opened.changes.length, 5); assert.equal(opened.title, "Trimestre"); assert.equal(opened.url, "/d/d1"); assert.equal(app.writes, 0);
    await p.ready(opened.id, "Cifras");
    app.patch("c", { title: "Mío" });
    const out = await p.decide(opened.id, { keep: [1, 3, 5], discard: [2] });
    assert.deepEqual([out.kept.length, out.discarded.length, out.stale[0].stale_reason, out.proposal.counts.pending], [2, 1, "changed", 1]);
    assert.equal(app.slides()[1].notes, NOTES.replace("12 %%", "9 %%").replace("en marzo", "en abril")); assert.equal(app.writes, 2);
    await p.undo(opened.id, [1]);
    assert.ok(app.slides()[1].notes.includes("12 %%") && app.slides()[1].notes.includes("abril"));
    await p.decide(opened.id, { keep: "all" });
    assert.equal((await p.get(opened.id)).status, "closed");
    app.patch("b", { notes: "Otra cosa" });
    await assert.rejects(p.undo(opened.id, [1]), { code: "conflict" });
    assert.deepEqual(app.events.map(([t]) => t).filter((t) => t !== "proposal.changed"), ["proposal.ready", "proposal.closed"]);
  },
  async cut() {                                                     // the app dies after writing and before noting it
    const app = sync("cut"); let hang = 0;
    const start = () => {
      const p = createProposals({ app: "demo", dataDir: path.join(dir, "cut"), emit: () => {} });
      p.kind("deck", { load: app.load, apply: (ref, value) => { const made = app.apply(ref, value); return hang-- === 0 ? new Promise(() => {}) : made; } });
      p.tools(app.tools, { rehearse: [] });
      return p;
    };
    const first = app.load("d1");
    const todo = [{ path: "title", after: "Año" }, { path: "slides/b/notes", after: NOTES.replace("12 %%", "9 %%").replace("Falta cerrar el dato de Lisboa. ", "") },
      { op: "insert", path: "slides/x", after: { id: "x", title: "Nueva", notes: "" }, position: { after: "b" } }, { op: "delete", path: "slides/c" }, { path: "slides/d/title", after: "Fin" }];
    for (let n = 0; n < 5; n += 1) {
      let p = start(); const { id } = await p.open(URI, "Cinco", { changes: todo }); await p.ready(id);
      hang = n; p.decide(id, { keep: "all" }); await new Promise((r) => { setTimeout(r, 60); });
      hang = -1; p = start();
      const seen = Object.values(await state(p, id));
      assert.equal(seen.filter((s) => s === "kept").length, n + 1 + (n ? 1 : 0), `${n}: ${seen}`);
      assert.ok(seen.every((s) => s === "kept" || s === "pending"), String(seen));
      if (seen.includes("pending")) await p.decide(id, { keep: "all" });
      assert.equal((await p.get(id)).status, "closed");
      assert.deepEqual(app.slides().map((s) => s.title), ["Portada", "Ventas", "Nueva", "Fin"]);
      await p.undo(id); await p.undo(id).catch((e) => assert.equal(e.code, "not_found"));
      assert.deepEqual(app.load("d1"), first, String(n));
      await p.withdraw(id);
    }
    let p = start(); const { id } = await p.open(URI, "Mándalo", { session: "s1" });
    await p.plan("deck_send", { to: "ana" }, { write: true, session: "s1" })(); await p.ready(id);
    p.callFn = (name, args) => { app.sent.push(args.to); return new Promise(() => {}); };
    p.decide(id, { keep: "all" }); await new Promise((r) => { setTimeout(r, 60); });
    p = start();
    assert.deepEqual((await p.get(id)).changes.map((c) => [c.status, c.stale_reason]), [["stale", "already"]]);
    await p.decide(id, { keep: "all" }); assert.deepEqual(app.sent, ["ana"]);
    await p.decide(id, { keep: [1] }); assert.deepEqual(app.sent, ["ana", "ana"]);
  },

  async items() {
    const app = sync("items"); const { p } = app;
    const { id } = await p.open(URI, "x", { changes: [{ path: "slides/x", after: { title: "Nueva" }, position: { after: "a" }, ref: "n" }, { path: "slides/c", op: "delete" },
      { path: "slides/d/@after", after: "a" }, { path: "title", after: "T", depends_on: ["n"] }, { path: "slides/a/title", after: "" }] });
    const out = await p.decide(id, { keep: "all" });
    assert.equal(out.failed[0].error, "A slide needs a title.");
    assert.deepEqual(app.ids(), ["a", "d", "x", "b"]);
    const back = await p.undo(id, [1]);
    assert.equal(back.also_undone.length, 1); assert.ok(!app.ids().includes("x"));
    assert.equal((await p.undo(id, "all")).undone.length, 2);                // the order fits again once «c» is back
    assert.deepEqual(app.ids(), ["a", "b", "c", "d"]);
    const gone = await p.decide(id, { discard: [1] });
    assert.equal(gone.also_discarded.length, 1);
    await assert.rejects(p.add(id, [{ path: "title", after: "Bien" }, { path: "slides/zz/title", after: "x" }]), { code: "not_found" });
    assert.equal((await p.get(id)).changes.length, 5);
  },
  async order() {
    let seed = 7; const rnd = (n) => { seed = (seed * 1103515245 + 12345) %% 2147483648; return Math.floor(seed / 65536) %% n; };
    const some = (ids) => { const out = [...ids]; for (let i = out.length - 1; i > 0; i -= 1) { const j = rnd(i + 1); [out[i], out[j]] = [out[j], out[i]]; } return out; };
    for (let turn = 0; turn < 40; turn += 1) {
      const [app, plain] = [demo(`order${turn}`), demo(`plain${turn}`)]; const renames = turn %% 2;
      for (const one of [app, plain]) for (const id of ["e", "f", "g"]) one.add({ id, title: id.toUpperCase() }, one.ids().at(-1));
      const tool = { name: "slides_order", description: "Order.", annotations: { readOnlyHint: false }, run: null };
      app.p.kind("deck", { load: app.load, apply: (ref, value) => app.apply(ref, value !== MISSING && ref.op === "insert" && renames && ref.parts[1].length === 1 ? { ...value, id: `${value.id}2` } : value) });
      app.p.tools([...app.tools, { ...tool, run: (a) => { app.order(a.order); return {}; } }], { rehearse: ["slide_add", "slide_delete", "slides_order"] });
      const was = app.slides().map((s) => s.title); const { id } = await app.p.open(URI, "x", { session: "s1" });
      const run = (name, args) => app.p.plan(name, args, { write: true, session: "s1", agent: "f" })();
      for (let k = 0; k < 5; k += 1) {
        const ids = plain.ids(); const what = rnd(4);
        if (what > 1) { const order = some(ids); plain.order(order); await run("slides_order", { order }); }
        else if (what && ids.length > 2) { const slide = ids[rnd(ids.length)]; plain.db.run("DELETE FROM slides WHERE id = ?", slide); await run("slide_delete", { slide_id: slide }); }
        else { const item = { id: `k${k}`, title: `K${k}`, after: ids[rnd(ids.length)] }; plain.add(item, item.after); await run("slide_add", item); }
      }
      await app.p.decide(id, { keep: "all" });
      assert.deepEqual(app.slides().map((s) => s.title), plain.slides().map((s) => s.title), `turn ${turn}`);   // what was proposed is what stays
      await app.p.undo(id, "all");
      assert.deepEqual(app.slides().map((s) => s.title), was, `undo ${turn}`);
      app.p.close();
    }
  },
  async moves() {
    for (const goes of [[["c", "d", "a", "b"]], [["b", "c", "d", "a"], ["d", "a", "c", "b"]], [["d", "c", "b", "a"], ["a", "b", "c", "d"]], [["b", "a", "d", "c"], ["c", "a", "b", "d"], ["d", "b", "c", "a"]]]) {
      const app = sync(`moves${goes.length}${goes[0].join("")}`); const { p } = app;
      const { id } = await p.open(URI, "x", { changes: [{ path: "title", after: "T" }] });
      for (const order of goes) await p.add(id, order.map((s, at) => ({ path: `slides/${s}/@after`, after: at ? order[at - 1] : null, reason: `va ${at}` })));
      await p.decide(id, { keep: "all" }); assert.deepEqual(app.ids(), goes.at(-1));
      await p.undo(id, "all"); assert.deepEqual(app.ids(), ["a", "b", "c", "d"]);
      p.close();
    }
  },
  async rehearsal() {
    const app = sync("rehearsal"); const { p } = app;
    const unsaid = (await p.plan("slide_update", { deck_id: "d1", slide_id: "a", title: "Uno" }, { write: true, mode: "propose", session: "s0" })()).proposal.id;
    assert.equal((await p.get(unsaid)).request, "slides, a, title");                   // what changes, never "slide update"
    p.says = (name, a) => (name === "slide_update" ? `Cambiar el título por «${a.title}»` : "");
    const worded = (await p.plan("slide_update", { deck_id: "d1", slide_id: "a", title: "Uno" }, { write: true, mode: "propose", session: "s9" })()).proposal.id;
    assert.equal((await p.get(worded)).request, "Cambiar el título por «Uno»");
    p.says = null; await p.withdraw(unsaid); await p.withdraw(worded);
    const { id } = await p.open(URI, "x", { session: "s1" });
    const run = async (name, args, more = {}) => { const go = p.plan(name, args, { write: name !== "deck_get", agent: "f", session: "s1", ...more }); return go ? go() : null; };
    assert.equal((await run("slide_add", { id: "r", title: "Riesgos", after: "b" })).slide_id, "r");
    await run("slide_update", { slide_id: "r", title: "Riesgos y plazos" });
    await run("slide_update", { slide_id: "a", title: "Uno" }); await run("slide_update", { slide_id: "a", title: "Dos" }, { reason: "Más corto" });
    assert.deepEqual((await run("deck_get", {})).slides.map((s) => s.title), ["Dos", "Ventas", "Riesgos y plazos", "Margen", "Cierre"]);
    assert.deepEqual(app.ids(), ["a", "b", "c", "d"]); assert.equal(app.title("a"), "Portada");
    await assert.rejects(run("slide_update", { slide_id: "a", title: "" }), { message: "A slide needs a title." });
    await run("ask_other", {}); await run("deck_send", { to: "ana" });
    const got = await p.get(id);
    assert.deepEqual(got.changes.map((c) => [c.op, c.path || c.tool]), [["insert", "slides/r"], ["set", "slides/a/title"], ["call", "ask_other"], ["call", "deck_send"]]);
    assert.equal(app.title("a"), "Portada"); assert.deepEqual(app.sent, []);
    await p.decide(id, { keep: [1, 2, 4] });
    assert.deepEqual(app.ids(), ["a", "b", "r", "c", "d"]); assert.deepEqual(app.sent, ["ana"]);
    await p.undo(id, [4]); assert.deepEqual(app.sent, []);
    assert.equal(p.plan("slide_update", { _mode: "apply" }, { write: true, session: "s1" }), null);
    assert.equal(p.plan("slide_update", {}, { write: true, session: "otra" }), null);
  },
  async promises() {
    const app = demo("promises"); const { p } = app; let inside = 0; let most = 0;
    const later = async (fn) => { inside += 1; most = Math.max(most, inside); await new Promise((r) => setTimeout(r, 3)); inside -= 1; return fn(); };
    p.kind("deck", { load: (id) => later(() => app.load(id)), apply: (ref, value) => later(() => { if (value === "falla") throw new Error("La ventana está cerrada."); return app.apply(ref, value); }) });
    p.tools(app.tools, { propose: async (name, args) => (name === "slide_update" ? { uri: URI, changes: [{ path: `slides/${args.slide_id}/notes`, after: args.notes }] } : null) });
    const after = NOTES.replace("12 %%", "9 %%").replace("en marzo", "en abril");
    const out = await p.plan("slide_update", { slide_id: "b", notes: after }, { write: true, mode: "propose", reason: "Cifras" })();
    assert.deepEqual(out.proposal.changes, [1, 2]); assert.equal(app.writes, 0);
    const pid = out.proposal.id;
    await p.add(pid, [{ path: "title", after: "falla" }]);
    const [first, second] = await Promise.all([p.decide(pid, { keep: [1] }), p.decide(pid, { keep: [2, 3] })]);
    assert.equal(first.kept.length, 1); assert.equal(second.kept.length, 1); assert.equal(second.failed[0].error, "La ventana está cerrada.");
    assert.equal(app.slides()[1].notes, after); assert.equal(most, 1);
    assert.deepEqual(await state(p, pid), { 1: "kept", 2: "kept", 3: "pending" });
    await p.undo(pid, [1, 2]); assert.equal(app.slides()[1].notes, NOTES);
  },
  async ignored() {
    const app = demo("ignored"); const { p } = app; const store = { title: "Viaje", notes: "Llevar mapa", rating: 3, days: [{ id: "1", title: "Lunes" }] };
    p.kind("trip", { load: () => structuredClone(store), apply: (ref, value) => { if (["title", "notes"].includes(ref.path)) store[ref.path] = value ?? null; } });
    const keep = async (c) => { const out = await p.decide((await p.open("hoard://demo/trip/1", "Prueba", { changes: [c] })).id, { keep: "all" }); return [out.kept.length, ...out.failed.map((f) => f.code)]; };
    assert.deepEqual(await keep({ path: "end_date", after: "2027-03-06" }), [0, "not_kept"]); assert.deepEqual(await keep({ path: "rating", after: 5 }), [0, "not_kept"]);
    assert.deepEqual(await keep({ path: "rating", op: "delete" }), [0, "not_kept"]); assert.deepEqual(await keep({ path: "days/2", op: "insert", after: { id: "2", title: "Martes" } }), [0, "not_kept"]);
    assert.deepEqual(await keep({ path: "title", after: "Norte" }), [1]); assert.deepEqual(await keep({ path: "notes", quote: "mapa", after: "agua" }), [1]); assert.equal(store.notes, "Llevar agua");
    assert.deepEqual(await keep({ path: "notes", after: "" }), [1]); assert.deepEqual(await keep({ path: "title", op: "delete" }), [1]);
  },
  async routes() {
    const app = sync("routes"); const routes = {};
    const web = { get: (r, h) => { routes[`GET ${r}`] = h; }, post: (r, h) => { routes[`POST ${r}`] = h; } };
    installProposals(web, app.p);
    const agent = makeAgentRoutes({ app: "demo", tools: app.tools, token: "t".repeat(40), proposals: app.p });
    agent.install(web);
    const hit = async (route, { body = {}, params = {}, query = {}, headers = {} } = {}) => {
      const res = { code: 200, set: () => res, type: () => res, status(c) { res.code = c; return res; }, json(b) { res.body = b; return res; }, send(b) { res.body = b; return res; } };
      await routes[route]({ body, params, query, headers: { authorization: `Bearer ${"t".repeat(40)}`, ...headers } }, res); return res;
    };
    const tools = (await hit("GET /api/agent/tools")).body;
    assert.equal(tools.tools.filter((t) => t["x-common"] === "proposals").length, 8);
    const call = (name, args, headers = { "x-agent-session": "s1", "x-agent-id": "faustus" }) => hit("POST /api/agent/call", { body: { name, arguments: args, reason: "Porque sí" }, headers });
    const pid = (await call("proposal_open", { uri: URI, request: "Ocho" })).body.id;
    assert.equal((await call("slide_update", { slide_id: "a", title: "Inicio" })).body.proposal.applied, false);
    await call("proposal_ready", { proposal: pid });
    const base = "/api/family/proposals";
    assert.equal((await hit(`GET ${base}`, { query: { uri: URI } })).body.counts.pending, 1);
    assert.equal((await hit(`GET ${base}/:pid`, { params: { pid } })).body.agent, "faustus");
    assert.equal((await hit(`POST ${base}/:pid/decide`, { params: { pid }, body: { keep: [1] } })).body.kept.length, 1);
    assert.equal(app.title("a"), "Inicio");
    assert.equal((await hit(`GET ${base}/:pid`, { params: { pid: "zz" } })).code, 404);
    assert.ok(String((await hit("GET /api/family/proposals.js")).body).includes("hoard-proposal"));
    const was = (await hit(`GET ${base}/document`, { query: { uri: URI, whole: "1" } })).body.document;
    app.patch("c", { title: "Otro" }); app.db.run("DELETE FROM slides WHERE id = 'd'");
    const back = (await hit(`POST ${base}/document`, { body: { uri: URI, document: was, request: "Volver" } })).body.proposal;
    assert.equal(back.status, "ready"); assert.equal(back.counts.pending, 2);
    await hit(`POST ${base}/:pid/decide`, { params: { pid: back.id }, body: { keep: "all" } });
    assert.deepEqual((await hit(`GET ${base}/document`, { query: { uri: URI, whole: "1" } })).body.document, was);
    assert.equal((await hit(`POST ${base}/document`, { body: { uri: URI, document: was, request: "Volver" } })).body.empty, true);
    const plain = makeAgentRoutes({ app: "demo", tools: app.tools, token: "t".repeat(40) }); plain.install(web);
    const no = await call("slide_update", { slide_id: "a", title: "X" }, { "x-hoard-mode": "propose" });
    assert.equal(no.code, 409); assert.equal(no.body.code, "proposals_unsupported"); assert.equal(app.title("a"), "Inicio");
    app.p.close();
    fs.writeFileSync(path.join(dir, "store.txt"), pid);
  },
};
for (const [name, test] of Object.entries(tests)) { try { await test(); } catch (error) { console.error(`${name}: ${error.stack}`); process.exitCode = 1; } }
assert.equal(Object.keys(COMMON_TOOLS).length, 8); assert.equal(typeof proposalTools, "function");
"""


def test_the_node_engine(tmp_path):
    script = tmp_path / "t.mjs"
    script.write_text(SCRIPT % {"dir": JS_DIR.resolve().as_uri()}, encoding="utf-8")
    done = subprocess.run([node(), "--no-warnings", str(script), str(tmp_path), NOTES], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert done.returncode == 0, done.stderr
    # Python (and so the Hub) reads the store a Node app wrote
    store = fp.Proposals(tmp_path / "routes", app="demo")
    pid = (tmp_path / "store.txt").read_text()
    got = store.get(pid, check=False)
    assert got["status"] == "closed" and got["changes"][0]["after"] == "Inicio" and got["changes"][0]["status"] == "kept"
    store.close()


def test_a_thing_is_read_as_tables(tmp_path):
    script = tmp_path / "read.mjs"
    script.write_text(r"""
import { createProposals } from "%s/fam-proposals.js";
const doc = { title: "Diciembre", rows: [{ id: 1, amount: 12.5, on: "2026-12-02", tags: ["a"] }, { id: 2, amount: null, on: "2026-12-03" }] };
const p = createProposals({ app: "demo", dataDir: process.argv[2], sandbox: (fn) => fn() });
p.kind("month", { load: (id) => (id === "12" ? doc : null), apply: () => undefined });
const uri = "hoard://demo/month/12";
console.log(JSON.stringify([await p.callTool("proposal_document", { uri }), await p.callTool("proposal_document", { uri, path: "rows", limit: 1 }),
  await p.read(uri, "rows/1/amount"), await p.read("hoard://demo/month/13").catch((e) => e.code)]));
""" % JS_DIR.as_uri(), encoding="utf-8")
    done = subprocess.run([node(), "--no-warnings", str(script), str(tmp_path / "d")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    outline, page, value, missing = json.loads(done.stdout)
    python = fp.Proposals(tmp_path / "p", app="demo")
    python.kind("month", load=lambda _c, _i: json.loads(json.dumps(outline["document"])), apply=lambda *_a: None)
    for theirs, ours in ((outline, python.read("hoard://demo/month/12")), (page, python.read("hoard://demo/month/12", "rows", limit=1))):
        assert {**theirs, "revision": ""} == {**ours, "revision": ""}
    assert outline["tables"][0]["path"] == "rows" and page["total"] == 2 and page["next"] == 1
    assert value["value"] == 12.5 and missing == "not_found"
    python.close()


def test_the_common_tools_are_one_text():
    from hoard_link.proposals_element import PROPOSAL_TOOLS_JSON

    assert (JS_DIR / "proposal-tools.json").read_bytes() == PROPOSAL_TOOLS_JSON.encode("utf-8")
    assert list(json.loads(PROPOSAL_TOOLS_JSON)) == list(fp.COMMON_TOOLS)


DOCS = [
    ({"t": "a", "s": [{"id": 1, "x": "1"}, {"id": 2, "x": "2"}]}, {"t": "a", "s": [{"id": 1, "x": "1"}, {"id": 3, "x": "3"}, {"id": 2, "x": "2b"}]}),
    ({"s": []}, {"s": [{"id": "a"}]}), ({"tags": ["a"], "n": 1}, {"tags": ["a", "b"], "n": 1, "k": None, "m": "x"}),
    ({"s": [{"id": "a"}, {"id": "b"}, {"id": "c"}]}, {"s": [{"id": "c"}, {"id": "a"}, {"id": "b"}]}), ({"a": 1, "b": 2}, {"a": 1}),
]


def test_both_engines_see_the_same_differences():
    texts = [(NOTES, NOTES.replace("12 %", "9 %").replace("Falta cerrar el dato de Lisboa. ", "")), (NOTES, "Nueva. " + NOTES + " Fin."),
             ("Uno.\nDos.\n\nTres.", "Uno.\nDos y medio.\n\nTres.")]
    calls = [{"fn": "sentences", "args": [a]} for a, _b in texts] + [{"fn": "text_steps", "args": [a, b]} for a, b in texts] \
        + [{"fn": "diff", "args": [a, b]} for a, b in DOCS]
    got = run_js("fam-proposals.js", calls)
    assert got[:3] == [fp.sentences(a) for a, _b in texts]
    assert got[3:6] == [[list(s) for s in fp.text_steps(a, b)] for a, b in texts]
    for steps, (a, b) in zip(got[6:], DOCS):
        mine = [{k: (list(v) if k == "parts" else v) for k, v in s.items() if v is not fp.MISSING} for s in fp.diff(a, b)]
        assert [{k: v for k, v in s.items()} for s in steps] == [{**s, "parts": [str(p) for p in s["parts"]]} for s in mine], (a, b)
