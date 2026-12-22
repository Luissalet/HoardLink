// A small app of slides served by Node, for the tests of what agents changed: undo_demo.mjs FOLDER PORT TOKEN [settings]
// settings: {"slow": true} answers its reads and writes later; {"cut": n, "when": "before"|"after"} dies at its nth write.
import http from "node:http"; import path from "node:path"; import { randomUUID } from "node:crypto";
import { createProposals, installProposals, MISSING } from "../../js/hoard-commons/fam-proposals.js";
import { openDatabase } from "../../js/hoard-commons/server.js";
import { makeAgentRoutes } from "../../js/hoard-commons/express.js";

const [dir, port, token, settings = "{}"] = process.argv.slice(2);
const { slow = false, cut = 0, when = "after", renames = false } = JSON.parse(settings);
const db = openDatabase(path.join(dir, "app.db"), { migrations: ["CREATE TABLE decks(id TEXT PRIMARY KEY, title TEXT); CREATE TABLE slides(id TEXT PRIMARY KEY, deck TEXT, position INTEGER, title TEXT, notes TEXT)"] });
const slides = (deck) => db.all("SELECT id, title, notes FROM slides WHERE deck = ? ORDER BY position", deck).map((s) => ({ ...s }));
const deckOf = (id) => db.get("SELECT deck FROM slides WHERE id = ?", id)?.deck;
const order = (ids) => ids.forEach((id, i) => db.run("UPDATE slides SET position = ? WHERE id = ?", i + 1, id));
let writes = 0;
const app = {
  load: (id) => { const d = db.get("SELECT title FROM decks WHERE id = ?", id); return d && { title: d.title, slides: slides(id) }; },
  add(deck, item, after) { return db.tx(() => { const ids = slides(deck).map((s) => s.id); db.run("INSERT INTO slides VALUES (?, ?, 0, ?, ?)", item.id, deck, item.title ?? "", item.notes ?? ""); ids.splice(ids.indexOf(after) + 1, 0, item.id); order(ids); return item.id; }); },
  make(doc, id = randomUUID()) { db.tx(() => { db.run("INSERT INTO decks VALUES (?, ?)", id, doc.title); (doc.slides ?? []).forEach((s, i) => db.run("INSERT INTO slides VALUES (?, ?, ?, ?, ?)", s.id, id, i + 1, s.title, s.notes ?? "")); }); return id; },
  drop: (id) => db.tx(() => { db.run("DELETE FROM slides WHERE deck = ?", id); db.run("DELETE FROM decks WHERE id = ?", id); }),
  write(ref, value) {
    const [list, id, field] = ref.parts;
    if (!list) return value === MISSING ? app.drop(ref.id) : app.make(value, ref.id);
    if (list === "title") return db.run("UPDATE decks SET title = ? WHERE id = ?", value, ref.id);
    if (!field) { if (value === MISSING) return db.run("DELETE FROM slides WHERE id = ?", id); return `slides/${app.add(ref.id, { ...value, id: renames ? randomUUID().slice(0, 8) : id }, ref.after)}`; }
    if (field === "@after") { const ids = slides(ref.id).map((s) => s.id).filter((x) => x !== id); ids.splice(value === null ? 0 : ids.indexOf(value) + 1, 0, id); return order(ids); }
    if (field === "title" && !value) throw Object.assign(new Error("A slide needs a title."), { code: "invalid", status: 400 });
    return db.run(`UPDATE slides SET ${field} = ? WHERE id = ?`, value, id);
  },
};
const later = (fn) => (slow ? new Promise((done, no) => setTimeout(() => { try { done(fn()); } catch (e) { no(e); } }, 2)) : fn());
const p = createProposals({ app: "demo", dataDir: dir, sandbox: (fn) => db.tx(fn), emit: () => {} });
p.kind("deck", { whole: true, load: (id) => later(() => app.load(id)), label: (_d, at) => (at === "title" ? "Título" : ""), apply: (ref, value) => later(() => {
  writes += 1;
  if (cut === writes && when === "before") process.exit(9);
  const made = app.write(ref, value);
  if (cut === writes) process.exit(9);
  return typeof made === "string" ? made : undefined;
}) });
const w = { readOnlyHint: false };
const tools = [
  { name: "deck_get", description: "Read.", annotations: { readOnlyHint: true }, run: ({ deck_id }) => app.load(deck_id) },
  { name: "deck_create", description: "Make a deck.", annotations: w, run: ({ title }) => ({ deck_id: app.make({ title, slides: [] }) }) },
  { name: "deck_save", description: "Write a deck whole.", annotations: w, run: async ({ deck_id, document }) => { await later(() => 0); db.tx(() => { app.drop(deck_id); app.make(document, deck_id); }); return { ok: true }; } },
  { name: "slide_update", description: "Edit a slide.", annotations: w, run: ({ slide_id, title, notes }) => { if (title === "") throw Object.assign(new Error("A slide needs a title."), { code: "invalid", status: 400, expose: true });
    if (title !== undefined) db.run("UPDATE slides SET title = ? WHERE id = ?", title, slide_id); if (notes !== undefined) db.run("UPDATE slides SET notes = ? WHERE id = ?", notes, slide_id); return { slide_id }; } },
  { name: "deck_keep", description: "Keep a deck by its title.", annotations: w, run: ({ title, rename }) => {
    const had = db.get("SELECT id FROM decks WHERE title = ?", title)?.id;
    if (had && rename) db.run("UPDATE decks SET title = ? WHERE id = ?", rename, had);
    return { deck_id: had ?? app.make({ title, slides: [] }), action: !had ? "created" : rename ? "renamed" : "already" };
  } },
  { name: "decks_tidy", description: "Write every title in capitals.", annotations: w, run: async () => {
    await later(() => 0);
    for (const { id } of db.all("SELECT id FROM decks")) { p.changes.was(p.uri("deck", id), app.load(id)); db.run("UPDATE decks SET title = upper(title) WHERE id = ?", id); }
    return { ok: true };
  } },
  { name: "deck_send", description: "Send it.", annotations: { ...w, openWorldHint: true }, run: async () => ({ sent: true }) },
];
p.tools(tools, { rehearse: ["slide_update", "deck_create", "deck_keep"], creates: { deck_create: "deck", deck_keep: (r) => ({ created: "deck", already: "" })[r.action] ?? null }, things: (_name, a, result) => [a.deck_id ?? result?.deck_id ?? (a.slide_id && deckOf(a.slide_id))].filter(Boolean).map((id) => p.uri("deck", id)) });

const routes = [];
const web = { get: (r, h) => routes.push(["GET", r, h]), post: (r, h) => routes.push(["POST", r, h]) };
installProposals(web, p);
makeAgentRoutes({ app: "demo", tools, token, proposals: p }).install(web);
web.get("/api/health", (_q, s) => s.json({ ok: true, service: "demo-hoard" }));
http.createServer(async (req, res) => {
  const url = new URL(req.url, "http://x"); req.query = Object.fromEntries(url.searchParams); req.params = {};
  Object.assign(res, { set: (k, v) => { for (const [a, b] of Object.entries(typeof k === "object" ? k : { [k]: v })) res.setHeader(a, b); return res; }, status: (c) => { res.statusCode = c; return res; },
    type: () => res, json: (b) => { res.setHeader("Content-Type", "application/json"); res.end(JSON.stringify(b)); return res; }, send: (b) => { res.end(b); return res; } });
  if (req.headers["content-type"]?.startsWith("application/json")) {                       // as express.json() does, with its limit
    let text = ""; for await (const part of req) text += part;
    if (text.length > 100_000) return res.status(413).json({ error: "request entity too large" });
    req.body = JSON.parse(text || "{}");
  }
  const names = [];
  const hit = routes.find(([m, r]) => m === req.method && new RegExp(`^${r.replace(/:(\w+)/g, (_x, n) => { names.push(n); return "([^/]+)"; })}$`).test(url.pathname) || (names.length = 0, false));
  if (!hit) return res.status(404).json({ error: "Not found.", code: "not_found" });
  const found = new RegExp(`^${hit[1].replace(/:(\w+)/g, "([^/]+)")}$`).exec(url.pathname); names.forEach((n, i) => { req.params[n] = decodeURIComponent(found[i + 1]); });
  return hit[2](req, res);
}).listen(Number(port), "127.0.0.1", () => console.log("ready"));
