// fam-inlays.js — the Node twin of hoard_link/fam_inlays.py: things of other apps shown alive inside the documents of this one, from a
// line in the text of the document (docs/commons/embeds.md). The snapshots, what changed in the originals and the proposal, and the
// document on its way out. ESM, Node 18+, no npm dependencies. Both twins read and write the same folder and the same marks.
//
//   const inlays = createInlays({ app: "writer", dataDir, proposals, title: (uri) => … });
//   installInlays(app, inlays);                     // after express.json(), before the SPA

import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { status as familyStatus } from "../hoard-link.js";
import { mimeOf, parseUri, sameThing, typeOfFile } from "./materials.js";
import { joinPath } from "./fam-proposals.js";
import { writeFileAtomic } from "./server.js";

export const PATH = "/api/family/embeds";
export const SCRIPT_PATH = "/api/family/embed.js";
export const FOLDER = "embeds";
export const SESSION = "embeds";
export const EMBED_TOOLS = JSON.parse(fs.readFileSync(new URL("./embed-tools.json", import.meta.url), "utf8"));
const IMMUTABLE = "private, max-age=31536000, immutable";
/** A file of another app is shown, never run. */
const FILE_POLICY = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox";

const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const given = (v) => String(v ?? "");

/** Something that could not be embedded or checked, with a short code (hub_down, not_found, loop…). */
export class Failed extends Error {
  constructor(code, message = "", status = 409) { super(message || code); Object.assign(this, { code, status, expose: true }); }
}

// ---------------------------------------------------------------------------------------------------------------- the mark

export const MARK = /<hoard-embed\b((?:[^<>"]|"[^"]*")*)>([\s\S]*?)<\/hoard-embed\s*>/gi;
const KEYS = ["uri", "part", "mode", "revision", "seen", "width"];
const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: "\u00a0" };
const escapeText = (s) => given(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const escapeAll = (s) => escapeText(s).replace(/"/g, "&quot;").replace(/'/g, "&#x27;");
const unescape = (s) => given(s).replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (all, name) => (name[0] === "#" ? String.fromCodePoint(name[1].toLowerCase() === "x" ? parseInt(name.slice(2), 16) : Number(name.slice(1))) : ENTITIES[name.toLowerCase()] ?? all));
const oneLine = (s) => given(s).split(/\s+/).filter(Boolean).join(" ");
const seenOf = (v) => (/^[0-9a-f]{16,64}$/.test(given(v).toLowerCase()) ? given(v).toLowerCase() : "");

/** The canonical text of a mark `{ uri, part, mode, revision, seen, width, title }`. */
export const markText = (m) => `<hoard-embed ${KEYS.filter((k) => m[k]).map((k) => `${k}="${escapeAll(m[k])}"`).join(" ")}>${escapeText(oneLine(m.title))}</hoard-embed>`;
/** The mark as an object, for a document made of blocks: `{ embed: { … } }`. */
export const markData = (m) => Object.fromEntries([...KEYS.slice(0, 5), "title", "width"].filter((k) => m[k]).map((k) => [k, m[k]]));
const keyOf = (m) => `${m.uri}|${m.part}`;

/** A mark from its text, from its object or from a bare address (`hoard://app/kind/id#rows=1-5`); null when it is none. */
export function markOf(value) {
  if (isObject(value)) {
    const ref = parseUri(value.uri); if (!ref) return null;
    return { uri: ref.uri, part: normalPart(value.part || partOfLocator(ref.locator)), mode: value.mode === "fixed" ? "fixed" : "live", revision: given(value.revision), seen: seenOf(value.seen), title: given(value.title), width: given(value.width), source: given(value.source) };
  }
  const text = given(value).trim(); const found = marksIn(text)[0]; if (found) return found;
  const ref = parseUri(text); return ref ? markOf({ uri: ref.uri, part: partOfLocator(ref.locator) }) : null;
}

/** The marks of a text, in order; `source` is the text each was read from. */
export function marksIn(text) {
  if (!/<hoard-embed/i.test(given(text))) return [];
  return [...given(text).matchAll(MARK)].map((found) => {
    const values = Object.fromEntries([...found[1].matchAll(/([a-zA-Z][a-zA-Z0-9_-]*)\s*=\s*"([^"]*)"/g)].map((a) => [a[1].toLowerCase(), unescape(a[2])]));
    return markOf({ ...values, title: oneLine(unescape(found[2].replace(/<[^>]*>/g, ""))), source: found[0] });
  }).filter(Boolean);
}

/** Every mark of a document of any shape, `[{ path, mark, value, inText }]`: inside its texts and on the blocks that carry `embed`. */
export function spotsIn(doc, at = []) {
  if (typeof doc === "string") return marksIn(doc).map((mark) => ({ path: at, mark, value: doc, inText: true }));
  if (Array.isArray(doc)) return doc.flatMap((v, i) => spotsIn(v, [...at, isObject(v) && v.id !== undefined && v.id !== null ? String(v.id) : String(i)]));
  if (!isObject(doc)) return [];
  const own = isObject(doc.embed) ? markOf(doc.embed) : null;
  return [...(own ? [{ path: at, mark: own, value: { ...doc }, inText: false }] : []), ...Object.entries(doc).filter(([k]) => k !== "embed").flatMap(([k, v]) => spotsIn(v, [...at, k]))];
}

// ---------------------------------------------------------------------------------------------------------------- the part

const PARTS = ["rows", "cols", "show", "page", "area", "quote", "before", "after", "section", "view", "t", "block"];
const decoded = (v) => { try { return decodeURIComponent(v); } catch { return v; } };
const packed = (v) => given(v).replace(/[%;=<>"&#\x00-\x1f]/g, (c) => `%${c.charCodeAt(0).toString(16).toUpperCase().padStart(2, "0")}`);
const short = (n) => String(Math.round(Number(n) * 1000) / 1000);

/** `rows=1-12;cols=Mes,Ventas` as values. What cannot be read is left out. */
export function readPart(part) {
  const out = {};
  for (const piece of given(part).split(";")) {
    const at = piece.indexOf("="); const key = piece.slice(0, at).trim(); const raw = piece.slice(at + 1);
    if (at < 1 || !PARTS.includes(key) || !raw.trim()) continue;
    if (key === "rows" || key === "t") {
      const m = (key === "rows" ? /^(\d*)(-?)(\d*)$/ : /^([\d.]*)(-?)([\d.]*)$/).exec(raw.trim()); if (!m) continue;
      const a = Number(m[1] || (key === "rows" ? 1 : 0)); const b = m[3] ? Number(m[3]) : m[2] ? null : a;
      if (Number.isFinite(a) && (b === null || b >= a)) out[key] = [a, b];
    } else if (key === "page" || key === "block") { if (/^\s*-?\d+\s*$/.test(raw)) out[key] = Math.max(key === "page" ? 1 : 0, parseInt(raw, 10)); } else if (key === "area" || key === "view") {
      const n = raw.split(",").map(Number); if (n.some((x) => !Number.isFinite(x))) continue;
      if (key === "area" && n.length === 4 && n[2] > 0 && n[3] > 0) out.area = n.map((x) => Math.min(1, Math.max(0, x)));
      else if (key === "view" && n.length >= 2) out.view = [...n, ...[1, 0, 0].slice(n.length - 2)].slice(0, 5);
    } else if (key === "cols") out.cols = raw.split(",").map((c) => decoded(c).trim()).filter(Boolean);
    else out[key] = decoded(raw);
  }
  return out;
}

/** The canonical text of a part: keys in a fixed order, numbers short. */
export function writePart(values) {
  return PARTS.filter((k) => values[k] !== undefined && values[k] !== null && values[k] !== "" && !(Array.isArray(values[k]) && !values[k].length)).map((k) => {
    const v = values[k];
    if (k === "rows" || k === "t") return `${k}=${short(v[0])}-${v[1] === null || v[1] === undefined ? "" : short(v[1])}`;
    if (k === "area" || k === "view") { const n = v.map(short); while (k === "view" && n.length > 2 && n.at(-1) === (n.length === 3 ? "1" : "0")) n.pop(); return `${k}=${n.join(",")}`; }
    return k === "cols" ? `cols=${v.map((c) => packed(c).replaceAll(",", "%2C")).join(",")}` : `${k}=${packed(v)}`;
  }).join(";");
}
export const normalPart = (part) => (part ? writePart(readPart(part)) : "");
const partOfLocator = (locator) => (given(locator).includes("=") ? normalPart(given(locator).replaceAll("&", ";")) : "");

/** The part in words, short: `filas 1 a 12`. */
export function partLabel(part, lang = "es") {
  const es = lang !== "en"; const p = readPart(part); const out = []; const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  if (p.rows) { const [a, b] = p.rows; out.push(a === b ? `${es ? "fila" : "row"} ${a}` : b === null ? `${es ? "desde la fila" : "from row"} ${a}` : es ? `filas ${a} a ${b}` : `rows ${a} to ${b}`); }
  if (p.page !== undefined) out.push(`${es ? "página" : "page"} ${p.page}`);
  if (p.section) out.push(p.section);
  if (p.t) out.push(clock(p.t[0]) + (p.t[1] === null ? "" : ` ${es ? "a" : "to"} ${clock(p.t[1])}`));
  if (p.area) out.push(es ? "recorte" : "cropped");
  return out.join(", ");
}

// ---------------------------------------------------------------------------------------------------------------- the store

const fileName = (sha, meta) => `${sha}.${given(meta.ext || "bin").toLowerCase().replace(/[^a-z0-9]/g, "").slice(0, 8) || "bin"}`;
const FILE = /^[0-9a-f]{64}\.[a-z0-9]{1,8}$/;

/** The blocks of a snapshot with each `{ file: sha }` as an address or a path. */
export function placeFiles(snap, where) {
  const files = Object.fromEntries(Object.entries(snap.files || {}).map(([sha, meta]) => [sha, fileName(sha, meta)]));
  const walk = (node) => {
    if (Array.isArray(node)) return node.map(walk);
    if (!isObject(node)) return node;
    const keys = Object.keys(node);
    if (keys.length === 1 && keys[0] === "file") return files[node.file] ? where(files[node.file]) : null;
    return Object.fromEntries(Object.entries(node).map(([k, v]) => [k, walk(v)]));
  };
  return (snap.blocks || []).map(walk);
}

/** `[status, json or Buffer]` of the Hub, with the app's token; status 0 when it does not answer. */
export async function askHubFor(method, where, body = null, { timeoutMs = 30000, raw = false } = {}) {
  const { hub, tokenFile } = familyStatus(); const headers = { "User-Agent": "hoard-link" };
  try { const token = fs.readFileSync(tokenFile, "utf8").trim(); if (token) headers.Authorization = `Bearer ${token}`; } catch { /* the Hub answers what it can without it */ }
  if (body !== null) headers["Content-Type"] = "application/json";
  let answer; try { answer = await fetch(hub + where, { method, headers, signal: AbortSignal.timeout(timeoutMs), ...(body === null ? {} : { body: JSON.stringify(body) }) }); } catch { return [0, null]; }
  try { const bytes = Buffer.from(await answer.arrayBuffer()); if (raw && answer.status === 200) return [200, bytes]; return [answer.status, JSON.parse(bytes.toString("utf8"))]; } catch { return [answer.status, null]; }
}

export class Inlays {
  /** `proposals` (createProposals, or a function that gives it) is where a changed original arrives. `refit(block, snapshot, mark, host)`
   *  gives an app of blocks its block again with what the thing holds now. `title(uri)` names a document. `ask` replaces the way to the Hub. */
  constructor({ app, dataDir, proposals = null, refit = null, title = null, ask = askHubFor } = {}) {
    Object.assign(this, { app, folder: path.join(dataDir, FOLDER), refit, title, ask, shelf: proposals, kept: new Map(), telling: Promise.resolve(), proposing: Promise.resolve() });
    if (Array.isArray(proposals?.extra)) proposals.extra.push(this);       // its tools go in the same catalogue, with no line of the app
  }
  get proposals() { return typeof this.shelf === "function" ? this.shelf() : this.shelf; }
  catalog() { return Object.entries(EMBED_TOOLS).map(([name, { readOnly, ...tool }]) => ({ name, "x-common": "embeds", ...tool, annotations: { readOnlyHint: Boolean(readOnly) } })); }
  hasTool(name) { return Object.hasOwn(EMBED_TOOLS, name); }

  place(seen) { return path.join(this.folder, "seen", seen.slice(0, 2), `${seen}.json`); }
  /** A kept snapshot, as it was stored, or null. */
  snapshot(value) {
    const seen = seenOf(value); if (!seen) return null; if (this.kept.has(seen)) return this.kept.get(seen);
    let found; try { found = JSON.parse(fs.readFileSync(this.place(seen), "utf8")); } catch { return null; }
    return this.remember(seen, found);
  }
  remember(seen, snap) { this.kept.set(seen, snap); while (this.kept.size > 400) this.kept.delete(this.kept.keys().next().value); return snap; }
  file(name) { const at = path.join(this.folder, "files", given(name)); return FILE.test(given(name)) && fs.existsSync(at) ? at : null; }

  /** Store a snapshot and its files for good; `bring(src)` fetches a file that is not here yet. */
  async keep(snapshot, bring = null) {
    const seen = seenOf(snapshot?.seen); if (!seen || !Array.isArray(snapshot.blocks)) throw new Failed("bad_snapshot", "That is not a snapshot.", 400);
    const files = {};
    for (const [sha, meta] of Object.entries(snapshot.files || {})) {
      const name = fileName(sha, meta); if (!FILE.test(name)) throw new Failed("bad_snapshot", "That is not a snapshot.", 400);
      const target = path.join(this.folder, "files", name);
      if (!fs.existsSync(target)) {
        const data = meta.data ? Buffer.from(meta.data, "base64") : bring ? await bring(given(meta.src)) : Buffer.alloc(0);
        if (createHash("sha256").update(data).digest("hex") !== sha) throw new Failed("bad_file", "A file of the thing did not arrive whole.", 502);
        writeFileAtomic(target, data);
      }
      const { data: _d, src: _s, sha: _h, ...rest } = meta; files[sha] = rest;
    }
    const { ok: _ok, files: _f, ...rest } = snapshot; const kept = { ...rest, files };
    if (!fs.existsSync(this.place(seen))) writeFileAtomic(this.place(seen), JSON.stringify(kept));
    return this.remember(seen, kept);
  }

  /** A snapshot as a page paints it, with its files served from here. */
  shown(seen) {
    const snap = this.snapshot(seen); if (!snap) return null;
    const { files: _f, blocks: _b, ...rest } = snap; return { ok: true, ...rest, blocks: placeFiles(snap, (name) => `${PATH}/file/${name}`) };
  }

  // ---- the Hub
  async hub(method, where, body = null, timeoutMs = 60000) {
    const [status, answer] = await this.ask(method, where, body, { timeoutMs });
    if (status === 200 && answer?.ok) return answer;
    const code = given(answer?.reason || answer?.code || (!status || status === 502 || status === 503 ? "hub_down" : status === 404 ? "old_hub" : "failed"));
    throw new Failed(code, given(answer?.error || (code === "hub_down" ? "The Hub does not answer." : code)), status || 503);
  }
  bytes = async (src) => { const [status, body] = await this.ask("GET", src, null, { timeoutMs: 120000, raw: true }); if (status !== 200 || !Buffer.isBuffer(body)) throw new Failed("no_file", "A file of the thing could not be fetched.", status || 503); return body; };

  /** What a part of a thing looks like now, kept here. */
  async take(uri, part = "", host = "") {
    const q = encodeURIComponent; return this.keep(await this.hub("GET", `/api/embeds/take?uri=${q(uri)}&part=${q(normalPart(part))}&host=${q(host)}`, null, 180000), this.bytes);
  }

  /** Embed a thing: `{ mark, embed, snapshot }`. The mark goes in the document of `host`; `embed` is the same as an object. */
  async make(uri, { part = "", mode = "live", host = "", title = "", width = "" } = {}) {
    const asked = markOf(uri); if (!asked) throw new Failed("bad_uri", "The address of a thing is hoard://<app>/<kind>/<id>.", 400);
    if (host && sameThing(asked.uri, host)) throw new Failed("loop", "A document cannot hold itself.");
    const piece = normalPart(part) || asked.part; const snap = await this.take(asked.uri, piece, host);
    const mark = markOf({ uri: snap.uri, part: piece, mode, revision: snap.revision, seen: snap.seen, title: title || snap.title, width });
    if (host) this.say(host, [mark], { complete: false });
    return { ok: true, mark: markText(mark), embed: markData(mark), snapshot: this.shown(mark.seen) };
  }

  /** Say in the Hub what a document holds, behind the answer and one after another: it is what the original's side shows. */
  say(host, marks, { complete, gone = [] }) {
    this.telling = this.telling.then(async () => {
      let title = ""; try { title = given(this.title && await this.title(host)); } catch { /* a title never stops the rest */ }
      try { await this.hub("POST", "/api/embeds/placed", { host, title, complete, gone, items: marks.map((m) => ({ ...markData(m), title: m.title })) }, 15000); } catch { /* it is said again when the document is looked at */ }
    });
    return this.telling;
  }
  /** Say it after the app wrote one of its documents. */
  async tell(host) { return this.say(host, (await this.spots(host)).map((s) => s.mark), { complete: true }); }

  /** The marks of one of the app's documents, read through its proposals adapter. */
  async spots(host) { try { const doc = await this.proposals?.look(host); return doc === undefined ? [] : spotsIn(doc); } catch { return []; } }

  /** How the originals of a document are now: `{ items: [{ uri, part, seen, state, now?, mark?, reason?, proposal?, change? }] }`. */
  async check(host = "", marks = [], { complete = false, propose = true, lang = "es" } = {}) {
    const own = host ? await this.spots(host) : [];
    const items = [...new Map([...own.map((s) => s.mark), ...marks.map(markOf).filter(Boolean)].map((m) => [`${keyOf(m)}|${m.seen}`, m])).values()];
    if (host) this.say(host, items, { complete: complete || own.length > 0 });
    if (!items.length) return { ok: true, host, items: [] };
    let answers; try { answers = (await this.hub("POST", "/api/embeds/check", { host, items: items.map(markData) }, 120000)).items; } catch (error) {
      if (!(error instanceof Failed)) throw error;
      return { ok: true, host, reason: error.code, items: items.map((m) => ({ ...markData(m), state: "unknown", why: error.code })) };
    }
    const out = await Promise.all(items.map((m, i) => this.looked(m, answers[i] || {})));
    items.forEach((m, i) => { if (out[i].state === "changed") out[i].reason = whatChanged(this.snapshot(m.seen), this.snapshot(out[i].now), lang); });
    if (host && propose) { this.proposing = this.proposing.then(() => this.propose(host, own, items, out, lang)).catch((error) => console.warn(`[embeds] what changed in ${host} could not be proposed:`, error?.message ?? error)); await this.proposing; }
    return { ok: true, host, items: out };
  }
  async looked(mark, answer) {
    const row = { ...markData(mark) }; for (const k of ["state", "why", "running", "can_start", "app_name", "updated", "title_now"]) if (answer[k] !== undefined && answer[k] !== null) row[k] = answer[k];
    if (answer.state !== "changed") return row;
    let snap; try { snap = await this.keep(answer.snapshot, this.bytes); } catch (error) { return { ...row, state: "unknown", why: error?.code || "failed" }; }
    if (!mark.seen || snap.seen === mark.seen) return { ...row, state: "same" };
    return { ...row, now: snap.seen, mark: markText({ ...mark, seen: snap.seen, revision: given(snap.revision) }) };
  }

  /** One proposal per document with what has changed in it, once per version: what the person discards does not come back until the original changes again. */
  async propose(host, own, items, out, lang) {
    const shelf = this.proposals; const changed = new Map(items.map((m, i) => [`${keyOf(m)}|${m.seen}`, out[i]]).filter(([, row]) => row.state === "changed"));
    if (!shelf || !changed.size) return;
    const file = path.join(this.folder, "proposed.json"); let known = {}; try { known = JSON.parse(fs.readFileSync(file, "utf8")); } catch { /* nothing was proposed yet */ }
    const fresh = [];
    for (const spot of own) {
      const row = changed.get(`${keyOf(spot.mark)}|${spot.mark.seen}`); if (!row) continue;
      const key = `${host}|${spot.path.join("/")}|${keyOf(spot.mark)}`; const last = known[key] || {};
      if (last.seen === row.now) { const status = await this.statusOf(shelf, last); if (["pending", "discarded", "stale", "kept"].includes(status)) { Object.assign(row, { proposal: last.proposal, change: last.change, decided: status }); continue; } }
      if (spot.mark.mode !== "fixed") fresh.push([spot, row, key]);
    }
    if (!fresh.length) return;
    const titles = [...new Set(fresh.map(([s, row]) => s.mark.title || row.title_now || s.mark.uri))]; const names = titles.slice(0, 3).join(", ") + (titles.length > 3 ? "…" : "");
    const asked = lang === "en" ? `${names}: the original has changed` : `${names}: ha cambiado el original`; let pid = ""; let dirty = false;
    for (const [spot, row, key] of fresh) {
      const change = await this.change(spot, row, host); if (!change) continue;
      pid ||= (await shelf.list({ uri: host })).proposals.find((r) => r.session === SESSION && r.uri === host)?.id || (await shelf.open(host, asked, { agent: parseUri(spot.mark.uri).app, session: SESSION, bind: false })).id;
      const got = await shelf.add(pid, [change]);
      if (got.changes.length) { known[key] = { seen: row.now, proposal: pid, change: got.changes[0].id }; Object.assign(row, { proposal: pid, change: got.changes[0].id, decided: "pending" }); dirty = true; }
    }
    if (pid) await shelf.ready(pid, asked);
    if (dirty) { const keys = Object.keys(known); for (const k of keys.slice(0, Math.max(0, keys.length - 5000))) delete known[k]; writeFileAtomic(file, JSON.stringify(known)); }
  }
  async statusOf(shelf, last) { try { const found = await shelf.get(last.proposal); return found.status === "withdrawn" ? "" : found.changes.find((c) => c.id === last.change)?.status || ""; } catch { return ""; } }
  async change(spot, row, host) {
    const now = { ...spot.mark, seen: row.now, revision: given(this.snapshot(row.now)?.revision), source: "" }; const base = { path: joinPath(spot.path), reason: row.reason, split: false };
    if (spot.inText) { const old = spot.mark.source; const at = spot.value.indexOf(old); return { ...base, quote: old, prefix: spot.value.slice(Math.max(0, at - 48), at), suffix: spot.value.slice(at + old.length, at + old.length + 48), after: markText(now) }; }
    const block = this.refit ? await this.refit({ ...spot.value }, this.snapshot(row.now) || {}, now, host) : { ...spot.value, embed: markData(now) };
    return block ? { ...base, after: block } : null;
  }

  /** The mark with what the original holds now, for a page that changes its own document. */
  async update(mark) {
    const old = markOf(mark); if (!old) throw new Failed("bad_mark", "That is not an embedded thing.", 400);
    const snap = await this.take(old.uri, old.part); const now = { ...old, seen: snap.seen, revision: given(snap.revision), source: "" };
    return { ok: true, mark: markText(now), embed: markData(now), changed: now.seen !== old.seen, snapshot: this.shown(now.seen) };
  }

  // ---- out with the document
  /** The best form of an embed for a document that leaves: table, image, text and, last, a caption. Never empty. */
  pieces(value, lang = "es") {
    const mark = markOf(value); if (!mark) return []; const snap = this.snapshot(mark.seen);
    if (!snap) return [{ as: "caption", text: `${mark.title || mark.uri} (${mark.uri})` }];
    return [...placeFiles(snap, (name) => path.join(this.folder, "files", name)).flatMap((block) => pieceOf(block, mark, lang)), { as: "caption", text: caption(snap, mark, lang) }];
  }
  /** `text` with its marks as plain content: `html` (a figure with everything inside), `markdown` (pictures copied to the folder `assets`, or inside) or `text`. */
  bake(text, to = "html", { lang = "es", assets = null } = {}) {
    return given(text).replace(MARK, (source, _a, title) => { const mark = marksIn(source)[0]; if (!mark) return title; const done = this.pieces(mark, lang); return to === "html" ? asHtml(done, mark) : to === "markdown" ? asMarkdown(done, assets) : asText(done); });
  }

  // ---- the tools
  async callTool(name, args = {}) {
    try {
      if (name === "embed_make") { const got = await this.make(args.uri, args); return { ok: true, mark: got.mark, embed: got.embed, shows: got.snapshot.blocks.map((b) => b.as), as_text: this.bake(got.mark, "text").slice(0, 1500) }; }
      if (name === "embed_check") return await this.check(given(args.host), args.marks || []);
    } catch (error) { if (error instanceof Failed) return { ok: false, code: error.code, error: error.message }; throw error; }
    return { ok: false, code: "unknown_tool", error: `There is no tool ${name}.` };
  }
}
export const createInlays = (options) => new Inlays(options);

// ---------------------------------------------------------------------------------------------------------------- forms

const both = (v, lang) => (isObject(v) ? given(v[lang] || v.es || v.en) : given(v));
function cell(v, lang = "es") {
  if (v === null || v === undefined) return "";
  if (typeof v === "boolean") return lang === "en" ? (v ? "Yes" : "No") : v ? "Sí" : "No";
  if (typeof v === "number" && !Number.isInteger(v)) { const text = String(Number(v.toPrecision(10))); return lang !== "en" && !text.includes("e") ? text.replace(".", ",") : text; }
  return String(v);
}
const sizeOf = (size, lang) => `${size.map((v) => cell(Math.round(Number(v) * 10) / 10, lang)).join(" × ")} mm`;
const MONTHS = { es: "ene feb mar abr may jun jul ago sep oct nov dic".split(" "), en: "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ") };

/** `Ventas por mes, filas 1 a 12. Nightingale, 21 dic 2026`. */
export function caption(snap, mark = null, lang = "es") {
  const part = partLabel(mark ? mark.part : snap.part, lang); const app = given(snap.app_name || snap.app).replace(/(['’]s? Hoard| Hoard)$/, "");
  const day = /^(\d{4})-(\d\d)-(\d\d)/.exec(given(snap.taken)); const when = day ? `${Number(day[3])} ${(MONTHS[lang] || MONTHS.es)[Number(day[2]) - 1]} ${day[1]}` : "";
  return `${mark?.title || given(snap.title)}${part ? `, ${part}` : ""}. ${[app, when].filter(Boolean).join(", ")}`.trim();
}
function pieceOf(block, mark, lang) {
  const picture = (at, more = {}) => (at ? [{ as: "image", path: at, alt: given(block.alt || mark.title), ...(block.width ? { width: block.width } : {}), ...(block.height ? { height: block.height } : {}), ...more }] : []);
  const words = (text, more = {}) => [{ as: "text", text, format: "plain", ...more }];
  switch (block.as) {
    case "table": return [{ as: "table", columns: (block.columns || []).map((c) => both(c, lang)), rows: (block.rows || []).map((r) => r.map((c) => cell(c, lang))), numeric: numericColumns(block) }];
    case "chart": return picture(block.image, { vector: block.vector, columns: block.columns, rows: block.rows, chart: block.chart });
    case "image": return picture(block.src, { vector: block.vector });
    case "mesh": return [...picture(block.image), ...(block.size_mm ? words(sizeOf(block.size_mm, lang), { small: true }) : [])];
    case "text": return words(given(block.text), { format: block.format || "plain", quote: Boolean(block.quote), code: false });
    case "code": return words(given(block.text), { quote: false, code: true });
    case "facts": return [{ as: "table", columns: [], rows: (block.items || []).map((f) => [both(f.label, lang), both(f.value, lang)]), numeric: [] }];
    case "colors": return [{ as: "table", columns: [], rows: (block.items || []).map((c) => [both(c.name, lang), given(c.value)]), numeric: [] }];
    case "audio": case "video": {
      const long = block.seconds ? `, ${Math.floor(block.seconds / 60)}:${String(Math.floor(block.seconds % 60)).padStart(2, "0")}` : "";
      return [...picture(block.poster || block.image), ...words([`${block.as === "audio" ? "Audio" : lang === "en" ? "Video" : "Vídeo"}${long}`, ...(block.lines || []).map((l) => given(l.text))].join("\n"), { small: true })];
    }
    case "document": return picture(block.image);
    case "link": case "place": return [...picture(block.image), ...words(given(block.url) || `${block.lat}, ${block.lon}`, { small: true })];
    default: return [];
  }
}
const NUMBER = /^[\s€$£]*[-+−]?[\d.,\s]*\d[\s%€$£a-zA-Z°²³]{0,5}$/;
/** The columns that read as figures, to align them to the right. */
export function numericColumns(block) {
  const rows = block.rows || []; const out = [];
  for (let at = 0; at < (block.columns || rows[0] || []).length; at += 1) {
    const values = rows.map((r) => r[at]).filter((v) => v !== null && v !== undefined && v !== "");
    const fine = values.filter((v) => typeof v === "number" || (typeof v === "string" && NUMBER.test(v) && !/^\d{4}-\d\d/.test(v)));
    if (values.length && fine.length >= values.length * 0.6) out.push(at);
  }
  return out;
}
const inside = (at) => { try { return `data:${mimeOf(typeOfFile(given(at)))};base64,${fs.readFileSync(at).toString("base64")}`; } catch { return ""; } };
const inline = (escaped) => escaped.replace(/^#{1,6}\s+(.*)$/gm, "<b>$1</b>").replace(/\*\*(?=\S)(.+?)\*\*/g, "<b>$1</b>").replace(/(?<![\w*])[*_](?=\S)([^*_\n]+?)[*_](?![\w*])/g, "<i>$1</i>").replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2">$1</a>').replaceAll("\n", "<br>");
function asHtml(pieces, mark) {
  const out = pieces.map((p) => {
    if (p.as === "table") {
      const right = new Set(p.numeric); const row = (cells, tag) => `<tr>${cells.map((c, i) => `<${tag}${right.has(i) ? ' style="text-align:right"' : ""}>${escapeAll(c)}</${tag}>`).join("")}</tr>`;
      return `<table>${p.columns.length ? `<thead>${row(p.columns, "th")}</thead>` : ""}<tbody>${p.rows.map((r) => row(r, "td")).join("")}</tbody></table>`;
    }
    if (p.as === "image") { const src = inside(p.vector || p.path) || inside(p.path); return src ? `<img src="${src}" alt="${escapeAll(p.alt)}">` : ""; }
    if (p.as === "caption") return `<figcaption>${escapeAll(p.text)}</figcaption>`;
    const body = escapeAll(p.text); if (p.code) return `<pre>${body}</pre>`;
    const paragraphs = body.split(/\n\s*\n/).filter((q) => q.trim()).map((q) => `<p>${p.format === "markdown" ? inline(q) : q.replaceAll("\n", "<br>")}</p>`).join("");
    return p.quote ? `<blockquote cite="${escapeAll(mark.uri)}">${paragraphs}</blockquote>` : `<div>${paragraphs}</div>`;
  });
  return `<figure class="hoard-embed" data-uri="${escapeAll(mark.uri)}">${out.join("")}</figure>`;
}
function asMarkdown(pieces, assets) {
  const out = pieces.map((p) => {
    if (p.as === "table") {
      const line = (cells) => `| ${cells.map((c) => given(c).replaceAll("|", "\\|").replaceAll("\n", " ")).join(" | ")} |`; const columns = p.columns.length ? p.columns : Array(Math.max(1, ...p.rows.map((r) => r.length))).fill("");
      return [line(columns), `| ${columns.map((_c, i) => (p.numeric.includes(i) ? "---:" : "---")).join(" | ")} |`, ...p.rows.map(line)].join("\n");
    }
    if (p.as === "image") {
      const source = p.vector || p.path; let address = "";
      if (assets) { const name = path.basename(source).slice(0, 16) + path.extname(source); fs.mkdirSync(assets, { recursive: true }); const to = path.join(assets, name); if (!fs.existsSync(to) && fs.existsSync(source)) fs.copyFileSync(source, to); address = `${path.basename(assets)}/${name}`; } else address = inside(source);
      return `![${given(p.alt).replaceAll("]", " ")}](${address})`;
    }
    if (p.as === "caption") return `*${p.text}*`;
    const body = p.code ? `\`\`\`\n${p.text}\n\`\`\`` : p.text; return p.quote ? body.split(/\r?\n/).map((l) => (l ? `> ${l}` : ">")).join("\n") : body;
  });
  return `\n\n${out.join("\n\n")}\n\n`;
}
const asText = (pieces) => pieces.flatMap((p) => (p.as === "table" ? [...(p.columns.length ? [p.columns] : []), ...p.rows].map((r) => r.join("\t")) : p.as === "image" ? [] : [p.text])).join("\n");

/** The difference between two snapshots in one short sentence. */
export function whatChanged(before, after, lang = "es") {
  const a = before?.blocks?.[0] || {}; const b = after?.blocks?.[0] || {}; const es = lang !== "en"; const differ = (x, y) => JSON.stringify(x) !== JSON.stringify(y);
  if (a.as === b.as && (a.as === "table" || a.as === "chart")) {
    const old = a.rows || []; const now = b.rows || []; const n = Math.abs(now.length - old.length); const more = now.length > old.length; const out = [];
    const cells = old.slice(0, now.length).reduce((sum, r, i) => sum + r.slice(0, now[i].length).filter((x, k) => differ(x, now[i][k])).length, 0);
    if (differ(a.columns, b.columns)) out.push(es ? "otras columnas" : "other columns");
    if (n) out.push(es ? `${n} ${n === 1 ? "fila" : "filas"} ${more ? "más" : "menos"}` : `${n} ${n === 1 ? "row" : "rows"} ${more ? "more" : "fewer"}`);
    if (cells) out.push(es ? `${cells} ${cells === 1 ? "celda distinta" : "celdas distintas"}` : `${cells} different ${cells === 1 ? "cell" : "cells"}`);
    if (out.length) return (es ? "El original tiene " : "The original has ") + out.join(es ? " y " : " and ");
  }
  if (a.as === "mesh" && b.as === "mesh" && a.size_mm && b.size_mm && differ(a.size_mm, b.size_mm)) return (es ? "La pieza ahora mide " : "The piece now measures ") + sizeOf(b.size_mm, lang);
  const said = { text: ["El pasaje dice otra cosa", "The passage says something else"], image: ["La imagen es otra", "The picture is another one"], mesh: ["La pieza ha cambiado", "The piece has changed"] }[b.as] || ["El original ha cambiado", "The original has changed"];
  return said[es ? 0 : 1];
}

// ---------------------------------------------------------------------------------------------------------------- the routes

/** Add the routes and the element to an Express app (after express.json(), before the SPA). `inlays` may be a function that gives them. */
export function installInlays(app, inlays) {
  const its = () => (typeof inlays === "function" ? inlays() : inlays);
  const answer = (work) => async (req, res) => {
    res.set("Cache-Control", "no-store");
    try { res.json(await work(its(), isObject(req.body) ? req.body : {})); } catch (error) { res.status(error instanceof Failed ? error.status : 500).json({ ok: false, reason: error instanceof Failed ? error.code : "failed", error: given(error?.message ?? error) }); }
  };
  app.get(SCRIPT_PATH, (_req, res) => res.set("Cache-Control", "no-cache").type("application/javascript").send(fs.readFileSync(new URL("./embed.js", import.meta.url), "utf8")));
  app.post(PATH, answer((z, b) => z.make(b.uri, b)));
  app.post(`${PATH}/check`, answer((z, b) => z.check(given(b.host), Array.isArray(b.marks) ? b.marks : [], { complete: b.complete === true, propose: b.propose !== false, lang: given(b.lang || "es") })));
  app.post(`${PATH}/update`, answer((z, b) => z.update(b.mark)));
  app.post(`${PATH}/bake`, answer((z, b) => ({ ok: true, text: z.bake(b.text, given(b.to || "html"), { lang: given(b.lang || "es") }) })));
  app.post(`${PATH}/removed`, answer((z, b) => { void z.say(given(b.host), [], { complete: false, gone: (b.marks || []).map(markOf).filter(Boolean).map(keyOf) }); return { ok: true }; }));
  app.get(`${PATH}/file/:name`, (req, res) => {
    const file = its().file(req.params.name); if (!file) return res.status(404).json({ ok: false, reason: "not_found" });
    res.set({ "Cache-Control": IMMUTABLE, "Content-Security-Policy": FILE_POLICY, "X-Content-Type-Options": "nosniff" }); return res.type(mimeOf(typeOfFile(file))).send(fs.readFileSync(file));
  });
  app.get(`${PATH}/:seen`, (req, res) => { const shown = its().shown(req.params.seen); return shown ? res.set("Cache-Control", IMMUTABLE).json(shown) : res.status(404).json({ ok: false, reason: "not_found" }); });
  return { installed: true, path: PATH, script: SCRIPT_PATH };
}
