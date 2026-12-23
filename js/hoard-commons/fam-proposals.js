// fam-proposals.js — the Node twin of hoard_link/fam_proposals.py: an agent's changes kept apart as differences until the
// person keeps or discards each one (docs/commons/proposals.md). Same store (<data>/proposals.db), routes, tools and rules.
//
//   const proposals = createProposals({ app: "people", dataDir, sandbox: (fn) => transaction(fn) });
//   proposals.kind("person", { load: (id) => doc, apply: (ref, value) => {...}, label: (doc, path) => "…", url: (id) => `/p/${id}` });
//   proposals.tools(TOOLS, { rehearse: ["add_fact", "upsert_person"] });
//   installProposals(app, proposals);
//   makeAgentRoutes({ ..., proposals }).install(app);
//
// `load(id)` gives the thing as a JSON document (objects, lists of objects with `id`, values) or null; `apply(ref, value)` puts
// a value in a place (`ref.parts`), and takes it out when the value is MISSING (undefined). Both may return a promise, and so
// may `read(ref)`: the work of an app is queued, one operation after another.
//
// `sandbox(fn)` runs a synchronous function inside a database transaction that rolls back when it throws (the `tx` of
// openDatabase). With it, the tools named in `rehearse` run as proposals without being rewritten; they must be synchronous and
// write nothing but that database. Any other write is stored whole and runs when it is kept, unless `propose(name, args, who)`
// (it may be async) says which changes it means: a list like proposal_add's, or `{ uri, changes }`.

import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { emit as familyEmit, modelQueue, muted, Muted } from "../hoard-link.js";
import { newUlid, openDatabase, writeFileAtomic } from "./server.js";
import { locate } from "./proposals.js";
import * as taste from "./fam-taste.js";
import { Changes } from "./fam-undo.js";

export const PATH = "/api/family/proposals";
export const SCRIPT_PATH = "/api/family/proposals.js";
export const STORE_FILE = "proposals.db";
export const AFTER = "@after";
/** What `apply` receives to take something out. */
export const MISSING = undefined;
const DOCUMENT_CHARS = 20_000; // a longer document is read by places

const BLOBS = "proposals";
const CONTEXT = 48;
const SPLIT_FROM = 160;
const IDLE_READY_MS = 15 * 60 * 1000;
const FOLLOW_S = 3 * 86400;         // how long after keeping a change what the person does to it by hand is noticed
const MAX_CHANGES = 2000;
const NAMED_ID = 8;                 // an id this long inside a value is a reference and not a coincidence
const [OPEN, READY, CLOSED, WITHDRAWN] = ["open", "ready", "closed", "withdrawn"];
const [PENDING, KEPT, DISCARDED, STALE] = ["pending", "kept", "discarded", "stale"];
const WAITS = new Set([PENDING, STALE]);

/** The common tools, shared with the Python apps: name -> { description, readOnly, inputSchema }. */
export const COMMON_TOOLS = JSON.parse(fs.readFileSync(new URL("./proposal-tools.json", import.meta.url), "utf8"));

const MIGRATIONS = [`
CREATE TABLE proposals (
  id TEXT PRIMARY KEY, uri TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', revision TEXT NOT NULL DEFAULT '',
  request TEXT NOT NULL DEFAULT '', summary TEXT NOT NULL DEFAULT '', agent TEXT NOT NULL DEFAULT '',
  session TEXT NOT NULL DEFAULT '', bound INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'open',
  url TEXT NOT NULL DEFAULT '', created_ts REAL NOT NULL, updated_ts REAL NOT NULL, ready_ts REAL
);
CREATE INDEX proposals_status ON proposals(status, updated_ts);
CREATE INDEX proposals_uri ON proposals(uri);
CREATE TABLE changes (
  id TEXT PRIMARY KEY, proposal_id TEXT NOT NULL REFERENCES proposals(id) ON DELETE CASCADE, n INTEGER NOT NULL,
  uri TEXT NOT NULL, op TEXT NOT NULL, path TEXT NOT NULL DEFAULT '', label TEXT NOT NULL DEFAULT '', anchor TEXT,
  before TEXT, after TEXT, position TEXT, reason TEXT NOT NULL DEFAULT '', depends_on TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'pending', stale_reason TEXT, current TEXT, tool TEXT, arguments TEXT, applied TEXT,
  decided_ts REAL, decided_by TEXT, created_ts REAL NOT NULL, UNIQUE(proposal_id, n)
);
CREATE INDEX changes_proposal ON changes(proposal_id, n);
CREATE TABLE decisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, proposal_id TEXT NOT NULL REFERENCES proposals(id) ON DELETE CASCADE,
  ts REAL NOT NULL, by TEXT NOT NULL DEFAULT '', kept TEXT NOT NULL DEFAULT '[]', discarded TEXT NOT NULL DEFAULT '[]',
  undone INTEGER NOT NULL DEFAULT 0
);`, `
ALTER TABLE changes ADD COLUMN corrected TEXT;
ALTER TABLE decisions ADD COLUMN why TEXT NOT NULL DEFAULT '';`, `
ALTER TABLE changes ADD COLUMN why TEXT NOT NULL DEFAULT '';`];

const STATUS = { invalid_arguments: 400, not_found: 404, conflict: 409, too_large: 413, unsupported: 415 };
const fail = (code, message, extra = {}) => Object.assign(new Error(message), { code, expose: true, ...extra, status: extra.status ?? STATUS[code] ?? 400 });

const gone = (v) => v === undefined || v === null;
const dump = (v) => (v === undefined ? null : JSON.stringify(v));
const parse = (t, d = null) => { if (gone(t)) return d; try { return JSON.parse(t); } catch { return d; } };
const plain = (v) => (v === undefined ? undefined : JSON.parse(JSON.stringify(v)));
const iso = (ts) => (ts ? new Date(ts * 1000).toISOString().replace(/\.\d+Z$/, "Z") : null);
const isObject = (v) => !!v && typeof v === "object" && !Array.isArray(v);
const canon = (v) => JSON.stringify(v ?? null, (_k, x) => (isObject(x) ? Object.fromEntries(Object.entries(x).sort(([a], [b]) => (a < b ? -1 : 1))) : x));

/** Equal values; no value and null are the same thing. */
export const same = (a, b) => a === b || canon(a) === canon(b);

/** `v` without what an app may tidy on its way in: capitals, spaces around and between, 8 for "8". */
const tidy = (v) => (v && typeof v === "object" ? canon(v) : String(v)).trim().replace(/\s+/g, " ").toLowerCase();
const blank = (v) => !v || (typeof v === "object" && !Object.keys(v).length);

/** Whether the app took the write and did nothing with it: the value is not there, or what was there still is. Something
 *  empty may be kept as nothing at all, and a value may be kept the app's own way. */
export function ignored(before, wanted, now) {
  if (wanted !== MISSING && now !== MISSING && same(now, wanted)) return false;
  if (now === MISSING || gone(now) || now === "") return !(wanted === MISSING || blank(wanted));
  if (wanted === MISSING) return !blank(now) && before !== MISSING && same(now, before);       // taken out: what is left may be the app's own blank
  return before !== MISSING && same(now, before) && tidy(now) !== tidy(wanted);
}

// ------------------------------------------------------------------------------------------------ paths and documents

const decode = (s) => { try { return decodeURIComponent(s); } catch { return s; } };
export const splitPath = (p) => String(p ?? "").split("/").filter(Boolean).map(decode);
export const joinPath = (parts) => parts.map((p) => String(p).replaceAll("%", "%25").replaceAll("/", "%2F")).join("/");
const under = (parts, root) => root.length <= parts.length && root.every((p, i) => parts[i] === p);

/** A list addressed by id: every element is an object with its own `id`. */
export const isItems = (v) => Array.isArray(v) && v.length > 0 && v.every((i) => isObject(i) && !gone(i.id)) && new Set(v.map((i) => String(i.id))).size === v.length;
const indexOf = (items, key) => items.findIndex((i) => isObject(i) && String(i.id) === String(key));

/** The value at `parts`, or MISSING. */
export function walk(doc, parts) {
  let here = doc;
  for (let i = 0; i < parts.length; i += 1) {
    if (gone(here)) return MISSING;
    if (Array.isArray(here)) {
      const at = indexOf(here, parts[i]);
      if (at < 0) return MISSING;
      if (i + 2 === parts.length && parts[i + 1] === AFTER) return at ? here[at - 1].id : null;
      here = here[at];
    } else if (isObject(here) && Object.hasOwn(here, parts[i])) here = here[parts[i]];
    else return MISSING;
  }
  return parts.length || !gone(here) ? here : MISSING;
}

/** A copy of `doc` with `value` at `parts` (MISSING takes it out; a new item goes behind the one with id `after`). For an app
 * whose `apply` edits a JSON document and stores it whole. */
export function placeIn(doc, parts, value, after = null) {
  if (!parts.length) return value;
  const [key, ...rest] = parts;
  if (Array.isArray(doc)) {
    const out = [...doc]; const at = indexOf(out, key);
    if (rest.length && at < 0) throw fail("not_found", `There is no item ${key}.`);
    if (rest.length === 1 && rest[0] === AFTER) { const [item] = out.splice(at, 1); out.splice(gone(value) ? 0 : indexOf(out, value) + 1, 0, item); }
    else if (rest.length) out[at] = placeIn(out[at], rest, value, after);
    else if (value === MISSING) { if (at >= 0) out.splice(at, 1); } else if (at >= 0) out[at] = value;
    else out.splice(gone(after) ? 0 : indexOf(out, after) + 1, 0, value);
    return out;
  }
  if (!isObject(doc)) throw fail("not_found", `There is nothing at ${joinPath(parts)}.`);
  const out = { ...doc };
  if (!rest.length && value === MISSING) delete out[key]; else out[key] = placeIn(out[key] ?? (rest.length ? [] : null), rest, value, after);
  return out;
}

/** Pairs [i, j] of the longest common subsequence. */
function common(a, b) {
  const w = b.length + 1;
  const t = new Uint32Array((a.length + 1) * w);
  for (let i = a.length - 1; i >= 0; i -= 1) for (let j = b.length - 1; j >= 0; j -= 1) t[i * w + j] = a[i] === b[j] ? t[(i + 1) * w + j + 1] + 1 : Math.max(t[(i + 1) * w + j], t[i * w + j + 1]);
  const out = [];
  for (let i = 0, j = 0; i < a.length && j < b.length;) {
    if (a[i] === b[j]) { out.push([i, j]); i += 1; j += 1; } else if (t[(i + 1) * w + j] >= t[i * w + j + 1]) i += 1; else j += 1;
  }
  return out;
}

const position = (items, at) => ({ after: at ? items[at - 1].id : null, index: at });

/** What moved in a list, in the order that rebuilds it: `[item, the one it followed, the one it follows]`. An item that still
 *  follows the same one, which moves too, goes first to where that one goes, and that one lands before it. */
function movesOf(before, after) {
  const old = before.map((i) => String(i.id)); const now = after.map((i) => String(i.id));
  const a = old.filter((k) => now.includes(k)); const b = now.filter((k) => old.includes(k));
  if (a.join("\n") === b.join("\n")) return [];
  const fixed = new Set(common(a, b).map(([i]) => a[i])); const out = [];
  for (const key of b) {
    if (fixed.has(key)) continue;
    const was = position(before, old.indexOf(key)).after; const is = position(after, now.indexOf(key)).after;
    const at = same(was, is) ? out.findIndex((step) => step[0] === String(is)) : -1;
    if (at >= 0) out.splice(at, 0, [key, was, out[at][2]]); else out.push([key, was, is]);
  }
  return out;
}

/** The steps from one document to another: `{ op, parts, before, after, position? }`. */
export function diff(before, after, parts = []) {
  if (same(before, after)) return [];
  if (isObject(before) && isObject(after)) {
    const steps = [];
    for (const key of [...Object.keys(after), ...Object.keys(before).filter((k) => !Object.hasOwn(after, k))]) {
      if (after[key] === undefined) steps.push({ op: "delete", parts: [...parts, key], before: before[key], after: MISSING });
      else steps.push(...diff(before[key], after[key], [...parts, key]));
    }
    return steps;
  }
  if (Array.isArray(before) && Array.isArray(after) && (isItems(before) || isItems(after)) && (isItems(before) || !before.length) && (isItems(after) || !after.length)) {
    const steps = [];
    const old = before.map((i) => String(i.id));
    const now = after.map((i) => String(i.id));
    old.forEach((key, at) => { if (!now.includes(key)) steps.push({ op: "delete", parts: [...parts, key], before: before[at], after: MISSING, position: position(before, at) }); });
    now.forEach((key, at) => { if (!old.includes(key)) steps.push({ op: "insert", parts: [...parts, key], before: MISSING, after: after[at], position: position(after, at) }); });
    for (const [key, was, is] of movesOf(before, after)) steps.push({ op: "set", parts: [...parts, key, AFTER], before: was, after: is });
    for (const key of now.filter((k) => old.includes(k))) steps.push(...diff(before[indexOf(before, key)], after[indexOf(after, key)], [...parts, key]));
    return steps;
  }
  return [{ op: "set", parts, before, after }];
}

// ------------------------------------------------------------------------------------------------ passages of a text

const SENTENCE = /.+?(?:[.!?…]+["»”’')\]]*(?=\s|$)[^\S\n]*\n*|\n+|$)/gs;
/** The text cut after each sentence or line; joined again it is the same text. */
export const sentences = (text) => String(text).match(SENTENCE) ?? [];

function alike(left, right) {
  const cut = (t) => t.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];
  const [a, b] = [cut(left), cut(right)];
  return a.length + b.length > 0 && (2 * common(a, b).length) / (a.length + b.length) >= 0.4;
}

/** What turns one text into another, sentence by sentence: `[start, end, new]` over the first. */
export function textSteps(before, after) {
  const old = sentences(before);
  const now = sentences(after);
  const starts = [0];
  for (const s of old) starts.push(starts[starts.length - 1] + s.length);
  const out = [];
  let i1 = 0; let j1 = 0;
  for (const [i2, j2] of [...common(old, now), [old.length, now.length]]) {
    if (i2 > i1 || j2 > j1) {
      const n = i2 - i1;
      const pairs = n === j2 - j1 && n > 1 && old.slice(i1, i2).every((s, k) => alike(s, now[j1 + k]))
        ? old.slice(i1, i2).map((_s, k) => [i1 + k, i1 + k + 1, now[j1 + k]]) : [[i1, i2, now.slice(j1, j2).join("")]];
      for (const [a, b, whole] of pairs) {
        const start = starts[a]; let end = starts[b]; let text = whole;
        while (end > start && text && before[end - 1] === text[text.length - 1] && /\s/.test(text[text.length - 1])) { end -= 1; text = text.slice(0, -1); }
        if (before.slice(start, end) !== text) out.push([start, end, text]);
      }
    }
    i1 = i2 + 1; j1 = j2 + 1;
  }
  return out;
}

export const makeAnchor = (text, start, end) => ({ quote: text.slice(start, end), prefix: text.slice(Math.max(0, start - CONTEXT), start), suffix: text.slice(end, end + CONTEXT), start });

/** A text with each passage replaced, and where each replacement ended up. */
export function splice(text, spots) {
  const out = []; const moved = [];
  let at = 0; let length = 0;
  for (const i of spots.map((_s, k) => k).sort((a, b) => spots[a][0].start - spots[b][0].start || spots[a][0].end - spots[b][0].end)) {
    const [{ start: from, end }, now] = spots[i];
    const start = Math.max(from, at);
    out.push(text.slice(at, start), now);
    length += start - at;
    moved[i] = [length, length + now.length];
    length += now.length;
    at = Math.max(at, end);
  }
  out.push(text.slice(at));
  return [out.join(""), moved];
}

function setSteps(before, after, split) {
  if (split && typeof before === "string" && typeof after === "string" && before.trim() && after.trim() && (before.length >= SPLIT_FROM || before.trim().includes("\n"))) {
    const steps = textSteps(before, after);
    if (steps.length && steps.reduce((n, [s, e]) => n + e - s, 0) < before.length) {
      return steps.map(([s, e, text]) => ({ op: "set", anchor: makeAnchor(before, s, e), before: before.slice(s, e), after: text }));
    }
  }
  return [{ op: "set", before: before ?? null, after }];
}

const DATE = /^\d{4}-\d\d-\d\d([T ]\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d:?\d\d)?)?$/;
/** What a column holds: `number`, `boolean`, `date`, `text`, `json` (a nested value) or `empty`. */
function cellType(values) {
  const found = new Set();
  for (const v of values) {
    if (gone(v) || v === "") continue;
    if (typeof v === "object") return "json";
    found.add(typeof v === "boolean" ? "boolean" : typeof v === "number" ? "number" : DATE.test(String(v)) ? "date" : "text");
  }
  return found.size === 1 ? [...found][0] : found.size ? "text" : "empty";
}

/** The columns of a list of items, in the order they first appear. */
export function columnsOf(items) {
  const names = [...new Set(items.flatMap((i) => Object.keys(i)))];
  return names.map((name) => ({ name, type: cellType(items.map((i) => i[name])) }));
}

/** The tables of a document: every list addressed by id, outer ones first. `path` is where its rows are written. */
export function tablesIn(doc, limit = 40) {
  const out = [], queue = [[doc, []]];
  while (queue.length && out.length < limit) {
    const [value, parts] = queue.shift();
    if (isObject(value)) { for (const [k, v] of Object.entries(value)) if (v && typeof v === "object") queue.push([v, [...parts, k]]); }
    else if (isItems(value)) {
      out.push({ path: joinPath(parts), rows: value.length, columns: columnsOf(value) });
      for (const item of value) queue.push([item, [...parts, String(item.id)]]);
    }
  }
  return out;
}

function places(doc, limit = 12) {
  const out = [];
  const visit = (value, parts) => {
    if (out.length >= limit) return;
    if (isObject(value) && Object.keys(value).length) { for (const [k, v] of Object.entries(value)) if (k !== "id") visit(v, [...parts, k]); }
    else if (isItems(value)) visit(value[0], [...parts, value[0].id]);
    else if (parts.length) out.push(joinPath(parts));
  };
  visit(doc, []);
  return out.join(", ");
}

/** What there is where a path stops being right: the ids of that list with how each one begins, or the names there. */
function nearby(doc, parts, limit = 12) {
  let here = doc; const good = [];
  for (const part of parts) {
    const inner = Array.isArray(here) ? here[indexOf(here, part)] : isObject(here) && Object.hasOwn(here, part) ? here[part] : undefined;
    if (!Array.isArray(inner) && !isObject(inner)) break;
    here = inner; good.push(part);
  }
  let shown;
  if (isItems(here)) {
    shown = here.map((row) => {
      const place = joinPath([...good, row.id]); const text = Object.entries(row).find(([k, v]) => k !== "id" && typeof v === "string" && v.trim())?.[1];
      return text ? `${place} («${text.trim().split(/\s+/).join(" ").slice(0, 40)}»)` : place;
    });
  } else if (good.length && isObject(here)) shown = Object.entries(here).filter(([k]) => k !== "id").map(([k, v]) => joinPath([...good, k]) + (isItems(v) ? "/<id>" : ""));
  else shown = places(doc, limit).split(", ").filter(Boolean);
  return `Places: ${shown.slice(0, limit).join(", ")}${shown.length > limit ? ` and ${shown.length - limit} more` : ""}.`;
}

function placed(order, item, after) {
  const rest = order.filter((i) => i !== item); const at = gone(after) ? 0 : rest.indexOf(String(after)) + 1 || rest.length;
  return [...rest.slice(0, at), item, ...rest.slice(at)];
}

/** The ids of a list as the waiting changes leave it. */
function orderOf(items, changes, list) {
  let order = isItems(items) ? items.map((i) => String(i.id)) : [];
  for (const c of ordered(changes.filter((x) => WAITS.has(x.status) && x.op !== "call"))) {
    const home = homeOf(c);
    if (home?.list !== list) continue;
    const after = c.op === "set" ? c.after : c.position.after;
    if (c.op === "delete") order = order.filter((i) => i !== home.item);
    else if (c.op === "insert" || (order.includes(home.item) && (gone(after) || order.includes(String(after))))) order = placed(order, home.item, after);
  }
  return order;
}

/** For a change that adds an item to a list, takes one out or moves it: the list and the item. */
function homeOf(change) {
  const parts = splitPath(change.path); const at = (n) => ({ parts: parts.slice(0, -n), list: JSON.stringify([change.uri, ...parts.slice(0, -n)]), item: parts[parts.length - n] });
  if ((change.op === "insert" || change.op === "delete") && change.position && parts.length) return at(1);
  if (change.op === "set" && parts.length > 1 && parts[parts.length - 1] === AFTER) return at(2);
  return null;
}

/** What others depend on first, then in the order they were proposed. A new item waits for the one it goes after to be in its place. */
function ordered(changes) {
  const list = [...changes].sort((a, b) => a.n - b.n);
  const wanted = new Map(list.map((c) => [c.id, c]));
  const out = []; const seen = new Set();
  const lists = new Map();
  for (const c of list) { const home = c.op === "delete" ? null : homeOf(c); if (home) { if (!lists.has(home.list)) lists.set(home.list, new Map()); lists.get(home.list).set(home.item, c); } }
  const visit = (c) => {
    if (seen.has(c.id)) return;
    seen.add(c.id);
    for (const d of c.depends_on) if (wanted.has(d)) visit(wanted.get(d));
    const there = c.op === "insert" ? lists.get(homeOf(c)?.list) : null; const beside = there?.get(String(c.position.after));
    if (beside?.op === "insert") visit(beside);
    else if (beside) for (const move of there.values()) { if (move.op === "set") visit(move); if (move === beside) break; }   // and those that move before it
    out.push(c);
  };
  list.forEach(visit);
  return out;
}

/** The waiting inserts a change needs: it lives inside one, an item is moved behind one, or its new value names one. */
function implied(change, current) {
  const parts = splitPath(change.path);
  const value = change.op === "insert" || change.op === "set" ? JSON.stringify(change.after ?? null) : "";
  const beside = parts[parts.length - 1] === AFTER ? change.after : null;
  return current.filter((o) => {
    if (o.op !== "insert" || !WAITS.has(o.status) || o.uri !== change.uri) return false;
    const there = splitPath(o.path); const id = there[there.length - 1] ?? "";
    if (joinPath(there) === joinPath(parts)) return false;
    return under(parts, there) || (!gone(beside) && joinPath(there) === joinPath([...parts.slice(0, -2), beside]))
      || (id.length >= NAMED_ID && value.includes(JSON.stringify(id)));
  }).map((o) => o.id);
}

const quoteOf = (c) => (c.anchor ? `${c.anchor.quote}\u0000${c.anchor.prefix}` : "");

function around(text, anchor) {
  const at = Math.max(0, Math.min(Number(anchor.start) || 0, text.length));
  const start = at ? text.lastIndexOf("\n", at - 1) + 1 : 0;
  const end = text.indexOf("\n", at + String(anchor.quote ?? "").length);
  return text.slice(start, end < 0 ? undefined : end).slice(0, 400);
}

function parseUri(uri) {
  const m = /^hoard:\/\/([a-z0-9][a-z0-9_-]{0,63})\/([^/#]+)\/([^#]+)/.exec(String(uri ?? "").trim());
  if (!m) throw fail("invalid_arguments", `Not a family address: ${JSON.stringify(uri ?? null)}.`, { hint: "Use hoard://<app>/<type>/<id>." });
  return { app: m[1], kind: decode(m[2]), id: decode(m[3]) };
}

// Operations are generators that yield whatever the app returns. A synchronous app runs them without a single await (nobody
// gets in between); a rehearsal cannot wait at all.
const promised = (v) => typeof v?.then === "function";

async function drive(gen) {
  let r = gen.next();
  while (!r.done) {
    if (!promised(r.value)) { r = gen.next(r.value); continue; }
    let value;
    try { value = await r.value; } catch (error) { r = gen.throw(error); continue; }
    r = gen.next(value);
  }
  return r.value;
}

function driveNow(gen) {
  let r = gen.next();
  while (!r.done) {
    if (promised(r.value)) { r.value.catch?.(() => {}); throw new Error("a rehearsal needs load and apply to be synchronous"); }
    r = gen.next(r.value);
  }
  return r.value;
}

const ROLLBACK = Symbol("rollback");
let rehearsals = 0;
/** True while a tool runs inside a rehearsal (its database writes will be rolled back). */
export const rehearsing = () => rehearsals > 0;

// ------------------------------------------------------------------------------------------------ the proposals of an app

export class Proposals {
  constructor({ app, dataDir, sandbox = null, emit = null, clock = () => Date.now() / 1000 } = {}) {
    if (!app || !dataDir) throw new Error("createProposals needs app and dataDir");
    Object.assign(this, { app, dataDir, sandbox, emitFn: emit, clock, kinds: new Map(), toolIndex: new Map() });
    this.store = null; this.timer = null; this.queue = Promise.resolve();
    this.briefed = new Set(); this.prosed = new Map(); this.followed = new Map();
    this.rehearse = () => false; this.things = null; this.translate = null; this.says = null; this.callFn = null; this.creates = {};
    this.extra = [];                                   // other common tools that come with these (fam-inlays.js)
  }

  // ---- wiring

  /** Opened on first use, with a rollback journal so that the Hub can read it while the app is stopped. */
  get db() {
    if (!this.store?.isOpen()) this.store = openDatabase(path.join(this.dataDir, STORE_FILE), { migrations: MIGRATIONS, wal: false });
    return this.store;
  }

  close() { clearTimeout(this.timer); this.store?.close(); this.store = null; }

  /** Declare a type of thing. `whole: true`: `apply` also creates and deletes the thing itself (empty path). */
  kind(name, { load, apply, read = null, title = null, label = null, url = null, whole = false, made = null }) {
    if (typeof load !== "function" || typeof apply !== "function") throw new Error(`${name} needs load and apply`);
    this.kinds.set(name, { name, load, apply, read, title, label, url, whole, made });
    return this;
  }

  /** What agents changed in this app, and what the Hub needs to undo it (fam-undo.js). */
  get changes() { this.record ??= new Changes(this); return this.record; }

  /** The app's tools for the interceptor (see the top of this file). `call(name, args)` runs one; by default, `tool.run(tool.schema.parse(args))`.
   * `creates` says which tools make a whole thing and of which type (`{ deck_create: "deck" }`), or `(result, args) => type` for one that
   * may find it already there. */
  tools(list, { call = null, rehearse = [], things = null, propose = null, says = null, creates = {}, near = null } = {}) {
    this.toolIndex = new Map(list.map((t) => [t.name, t]));
    this.callFn = call ?? ((name, args) => { const t = this.toolIndex.get(name); return t.run(typeof t.schema?.parse === "function" ? t.schema.parse(args) : args); });
    const names = typeof rehearse === "function" ? null : new Set(rehearse);
    this.rehearse = names ? (name) => names.has(name) : rehearse;
    this.things = things; this.translate = propose; this.says = says; this.creates = creates; this.near = near;
    return this;
  }

  emit(type, data) { try { (this.emitFn ?? familyEmit)(type, data); } catch { /* an event never breaks a decision */ } }

  /** One operation after another; each starts when the one before has ended, well or badly. */
  run(make) {
    const next = this.queue.then(() => drive(make()));
    this.queue = next.catch(() => {});
    return next;
  }

  // ---- files

  addBlob(data, { name = "", mime = "" } = {}) {
    const bytes = Buffer.from(data);
    const sha = crypto.createHash("sha256").update(bytes).digest("hex");
    const file = path.join(this.dataDir, BLOBS, sha);
    if (!fs.existsSync(file)) writeFileAtomic(file, bytes);
    return { $blob: sha, name, bytes: bytes.length, mime };
  }

  blobPath(value) {
    const sha = String((isObject(value) ? value.$blob : value) ?? "");
    const file = path.join(this.dataDir, BLOBS, sha);
    if (!/^[0-9a-f]{64}$/.test(sha) || !fs.existsSync(file)) throw fail("not_found", "The proposed file is not there any more.");
    return file;
  }

  // ---- reading the app

  uri(kind, id) { return `hoard://${this.app}/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`; }

  kindOf(uri) {
    const at = parseUri(uri);
    if (at.app !== this.app) throw fail("invalid_arguments", `${uri} belongs to ${at.app}, not to ${this.app}.`);
    const kind = this.kinds.get(at.kind);
    if (!kind) throw fail("invalid_arguments", `${this.app} has no proposals for «${at.kind}».`, { hint: `Types: ${[...this.kinds.keys()].sort().join(", ")}.` });
    return { kind, id: at.id };
  }

  /** The address of what a tool was told: an address stays as it is, and a bare id is looked up among this app's types, since
   *  an app's own tools answer with ids. An id of more than one type is not guessed. */
  async address(said) {
    const text = String(said ?? "").trim();
    if (text.startsWith("hoard://")) return text;
    const found = [];
    for (const name of text ? this.kinds.keys() : []) {
      const uri = this.uri(name, text);
      try { if (await this.look(uri) !== MISSING) found.push(uri); } catch { /* an id that another type cannot even read is not one of its own */ }
    }
    if (found.length === 1) return found[0];
    throw fail("invalid_arguments", `«${text}» is not an address of ${this.app}: ${found.length ? `it can be ${found.join(" or ")}` : `use ${[...this.kinds.keys()].map((k) => `hoard://${this.app}/${k}/<id>`).join(" or ")}`}.`);
  }

  norm(uri) { const { kind, id } = this.kindOf(uri); return this.uri(kind.name, id); }

  * document(uri) {
    const { kind, id } = this.kindOf(uri);
    try {
      const doc = yield kind.load(id);
      return gone(doc) ? MISSING : plain(doc);
    } catch (error) {
      if (error?.code === "not_found" || error?.status === 404) return MISSING;
      throw error;
    }
  }

  /** The thing as it is now, or MISSING. */
  look(uri) { return drive(this.document(uri)); }

  ref(uri, where, op, after = null, change = {}) {
    const { kind, id } = this.kindOf(uri);
    return { uri, kind: kind.name, id, path: where, parts: splitPath(where), op, after, change };
  }

  * value(uri, where, docs) {
    if (!docs.has(uri)) {
      const { kind } = this.kindOf(uri);
      if (kind.read && where) return plain(yield kind.read(this.ref(uri, where, "read")));
      docs.set(uri, yield* this.document(uri));
    }
    return walk(docs.get(uri), splitPath(where));
  }

  label(uri, where, doc) {
    try {
      const found = String(this.kindOf(uri).kind.label?.(doc, where) || "").slice(0, 200);
      if (found) return found;
    } catch { /* a label never stops a change */ }
    return (where ? splitPath(where).join(", ") : String(doc?.title || doc?.name || "")).slice(0, 200);
  }

  // ---- rows

  row(pid) {
    const row = this.db.get("SELECT * FROM proposals WHERE id = ?", String(pid ?? ""));
    if (!row) throw fail("not_found", `There is no proposal ${pid}.`, { hint: "List them with proposal_list." });
    return row;
  }

  static change(r) {
    const applied = parse(r.applied);
    return { id: r.id, n: r.n, uri: r.uri, op: r.op, path: r.path, label: r.label, anchor: parse(r.anchor), before: parse(r.before), after: parse(r.after),
      position: parse(r.position), reason: r.reason, depends_on: parse(r.depends_on, []), status: r.status, stale_reason: r.stale_reason, current: parse(r.current),
      tool: r.tool, arguments: parse(r.arguments), applied, corrected: parse(r.corrected), why: r.why ?? "", decided_at: iso(r.decided_ts), decided_by: r.decided_by,
      undoable: r.op !== "call" || !applied || !!applied.going || !!applied.undo };
  }

  changesOf(pid) { return this.db.all("SELECT * FROM changes WHERE proposal_id = ? ORDER BY n", pid).map(Proposals.change); }

  save(change, values) {
    const text = new Set(["path", "uri", "label", "reason", "status", "stale_reason", "tool", "why", "decided_by", "decided_ts"]);
    const keys = Object.keys(values);
    Object.assign(change, values);
    this.db.run(`UPDATE changes SET ${keys.map((k) => `${k} = ?`).join(", ")} WHERE id = ?`, ...keys.map((k) => (text.has(k) ? values[k] ?? null : dump(values[k]))), change.id);
  }

  insert(pid, c) {
    const n = Number(this.db.get("SELECT MAX(n) AS n FROM changes WHERE proposal_id = ?", pid)?.n ?? 0) + 1;
    if (n > MAX_CHANGES) throw fail("too_large", `A proposal holds ${MAX_CHANGES} changes.`, { hint: "Open another one for the rest." });
    const id = `${pid}-${n}`;
    this.db.run(`INSERT INTO changes(id, proposal_id, n, uri, op, path, label, anchor, before, after, position, reason, depends_on, tool, arguments, created_ts)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`, id, pid, n, c.uri, c.op, c.path ?? "", c.label ?? "", c.anchor ? dump(c.anchor) : null, dump(c.before), dump(c.after),
    c.position ? dump(c.position) : null, String(c.reason ?? "").slice(0, 500), dump(c.depends_on ?? []), c.tool ?? null, c.arguments ? dump(c.arguments) : null, this.clock());
    return Proposals.change(this.db.get("SELECT * FROM changes WHERE id = ?", id));
  }

  drop(change) { this.db.run("DELETE FROM changes WHERE id = ?", change.id); }

  counts(pid) {
    const out = { total: 0, pending: 0, kept: 0, discarded: 0, stale: 0 };
    for (const r of this.db.all("SELECT status, COUNT(*) AS c FROM changes WHERE proposal_id = ? GROUP BY status", pid)) { out[r.status] = Number(r.c); out.total += Number(r.c); }
    return out;
  }

  summary(r) {
    return { id: r.id, app: this.app, uri: r.uri, title: r.title, revision: r.revision, request: r.request, summary: r.summary, agent: r.agent, session: r.session,
      status: r.status, counts: this.counts(r.id), created_at: iso(r.created_ts), updated_at: iso(r.updated_ts), ready_at: iso(r.ready_ts), url: r.url };
  }

  touch(pid, values = {}) {
    const all = { updated_ts: this.clock(), ...values };
    this.db.run(`UPDATE proposals SET ${Object.keys(all).map((k) => `${k} = ?`).join(", ")} WHERE id = ?`, ...Object.values(all), pid);
  }

  // ---- opening and adding

  /** Open a proposal about `uri`. With a `session`, the write calls of that session go into it until it is ready. */
  open(uri, request, more = {}) { return this.run(() => this.opening(uri, request, more)); }

  * opening(uri, request, { title = "", agent = "", session = "", bind = true, changes = null } = {}) {
    const { kind, id } = this.kindOf(uri);
    const doc = yield* this.document(uri);
    if (doc === MISSING) throw fail("not_found", `${uri} does not exist.`);
    const name = title || (kind.title ? yield kind.title(id) : "") || doc.title || doc.name || "";
    yield* this.follow(this.uri(kind.name, id), new Map([[this.uri(kind.name, id), doc]]));
    const pid = newUlid(); const now = this.clock();
    this.db.tx(() => {
      if (bind && session) this.db.run("UPDATE proposals SET bound = 0 WHERE session = ? AND bound = 1", session);
      this.db.run("INSERT INTO proposals(id, uri, title, revision, request, agent, session, bound, url, created_ts, updated_ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        pid, this.uri(kind.name, id), String(name).slice(0, 200), crypto.createHash("sha256").update(canon(doc)).digest("hex").slice(0, 12), String(request ?? "").trim().slice(0, 2000),
        String(agent ?? "").slice(0, 80), String(session ?? "").slice(0, 120), bind && session ? 1 : 0, String(kind.url?.(id, "") ?? "").slice(0, 500), now, now);
    });
    if (changes?.length) {
      try { yield* this.adding(pid, changes); } catch (error) { this.db.run("DELETE FROM proposals WHERE id = ?", pid); throw error; }
    }
    return this.view(pid);
  }

  /** Propose what turns the thing as it is now into `document` (the same thing read at another moment, for example in a
   *  backup): one change per difference, ready to decide. Nothing to change opens none. */
  toward(uri, document, request, { title = "", agent = "" } = {}) {
    return this.run(function* work() {
      const { kind, id } = this.kindOf(uri); const at = this.uri(kind.name, id); const doc = plain(document);
      const now = yield* this.document(at); const steps = now === MISSING ? [] : diff(now, doc);
      if (now !== MISSING && !steps.length) return { ok: true, empty: true, proposal: null };
      const pid = (yield* this.opening(at, request, { title, agent, bind: false })).id;
      this.db.tx(() => this.fold(pid, { steps: new Map([[at, steps]]), base: new Map([[at, now]]), after: new Map([[at, doc]]) }, ""));
      return this.show(pid);
    }.bind(this));
  }

  /** Add changes written by hand: `{ path, after | op: "delete", quote?, reason, depends_on?, ref? }`. All of them or none. */
  add(pid, changes) {
    return this.run(function* work() {
      const row = this.row(pid);
      if (row.status === WITHDRAWN) throw fail("conflict", "This proposal was withdrawn.", { hint: "Open another one." });
      const { added, skipped } = yield* this.adding(pid, changes);
      this.touch(pid, row.status === CLOSED ? { status: OPEN } : {});
      this.schedule();
      return { ok: true, proposal: this.summary(this.row(pid)), changes: added.map(brief), unchanged: skipped };
    }.bind(this));
  }

  * adding(pid, items) {
    if (!Array.isArray(items) || !items.length) throw fail("invalid_arguments", "changes must be a list with at least one change.");
    const row = this.row(pid);
    const docs = new Map();
    const uris = items.map((item, at) => { if (!isObject(item)) throw fail("invalid_arguments", `Change ${at + 1} is not an object.`); return this.norm(item.uri || row.uri); });
    for (const uri of new Set(uris)) docs.set(uri, yield* this.document(uri));
    return this.db.tx(() => {
      let added = []; let skipped = []; const refs = new Map(); const orders = new Map(); const said = new Map();
      items.forEach((item, at) => {
        let made; const parts = splitPath(item.path ?? "");
        const moves = parts.length > 2 && parts[parts.length - 1] === AFTER && item.after !== undefined;
        if (moves) {                                                 // where each move of a list leaves it, one after another
          const home = parts.slice(0, -2); const list = JSON.stringify([uris[at], ...home]); const now = walk(docs.get(uris[at]), home);
          if (!orders.has(list)) orders.set(list, { uri: uris[at], home, now, order: orderOf(now, this.changesOf(pid), list) });
          const one = orders.get(list); one.order = placed(one.order, parts[parts.length - 2], item.after);
        }
        try { made = this.prepare(uris[at], item, docs); } catch (error) {
          throw fail(error.code ?? "invalid_arguments", `Change ${at + 1} (${item.path || "?"}): ${error.message}`, { hint: error.hint, status: error.status, details: { index: at } });
        }
        if (!made.length) { skipped.push(String(item.path ?? "")); return; }
        const current = this.changesOf(pid);
        const needs = [].concat(item.depends_on ?? []).map((d) => this.dependency(d, refs, current));
        const stored = made.map((change) => {
          const full = { ...change, depends_on: [...new Set([...needs, ...implied(change, current)])], reason: String(item.reason ?? "") };
          this.replaceSame(full, current, docs);
          const home = full.op === "set" ? null : homeOf(full); const one = home && orders.get(home.list);
          if (one) one.order = full.op === "delete" ? one.order.filter((i) => i !== home.item) : placed(one.order, home.item, full.position.after);
          return this.insert(pid, full);
        });
        if (moves) said.set(joinPath(parts), { reason: String(item.reason ?? ""), needs });
        if (item.ref) refs.set(String(item.ref), stored[0].id);
        added.push(...stored);
      });
      for (const [list, { uri, home, now, order }] of orders) {
        if (same(orderOf(now, this.changesOf(pid), list), order)) continue;
        const known = new Map(now.map((i) => [String(i.id), i]));    // taken one by one they do not leave it as they were said
        const made = this.foldOrder(pid, uri, home, now, order.map((i) => known.get(i) ?? { id: i }), docs.get(uri), "", said);
        const there = new Map(this.changesOf(pid).map((c) => [c.id, c])); const paths = new Set(made.map((c) => c.path));
        added = [...added.filter((c) => there.has(c.id)).map((c) => there.get(c.id)), ...made]; skipped = skipped.filter((w) => !paths.has(w));
      }
      return { added, skipped };
    });
  }

  dependency(dep, refs, current) {
    const found = refs.get(String(dep)) ?? current.find((c) => c.id === dep || String(c.n) === String(dep))?.id;
    if (!found) throw fail("invalid_arguments", `depends_on names ${JSON.stringify(dep)}, which is not in this proposal.`);
    return found;
  }

  /** A second waiting change over the same place takes the place of the first. */
  replaceSame(change, current, docs) {
    for (const other of current) {
      if (!WAITS.has(other.status) || other.uri !== change.uri || other.path !== change.path || other.op === "call") continue;
      if (change.anchor && other.anchor) {
        const text = walk(docs.get(change.uri), splitPath(change.path));
        const spot = typeof text === "string" ? locate(text, other.anchor) : { why: "changed" };
        const { start } = change.anchor; const end = start + change.anchor.quote.length;
        if (!spot.why && (spot.end < start || spot.start > end || ((spot.end === start || spot.start === end) && spot.start !== start))) continue;
      }
      this.drop(other);
    }
  }

  prepare(uri, item, docs) {
    const parts = splitPath(item.path);
    const where = joinPath(parts);
    const doc = docs.get(uri);
    if (doc === MISSING) throw fail("not_found", `${uri} does not exist.`);
    if (!parts.length) throw fail("invalid_arguments", "Say the place with path.", { hint: `Places: ${places(doc)}` });
    const now = walk(doc, parts); const op = String(item.op ?? "");
    if (!["", "set", "insert", "delete"].includes(op)) throw fail("invalid_arguments", `op is set, insert or delete, not ${op}.`);
    const last = parts[parts.length - 1];
    const base = { uri, path: where, label: String(item.label || "") || this.label(uri, where, doc) };
    const parent = last === AFTER ? null : walk(doc, parts.slice(0, -1));
    if (op === "delete") {
      if (now === MISSING) throw fail("not_found", "There is nothing there to take out.");
      const at = Array.isArray(parent) ? indexOf(parent, last) : -1;
      return [{ ...base, op: "delete", before: now, position: at >= 0 ? position(parent, at) : null }];
    }
    if (item.after === undefined) throw fail("invalid_arguments", "The change needs after (the new value).");
    const after = plain(item.after);
    if (now === MISSING) {
      if (Array.isArray(parent) && isObject(after) && op !== "set") {
        const place = isObject(item.position) ? item.position : { after: parent.length ? parent[parent.length - 1].id : null };
        return [{ ...base, op: "insert", after: { id: last, ...after }, position: { after: place.after ?? null, index: parent.length } }];
      }
      if (!isObject(parent)) throw fail("not_found", "That place does not exist.", { hint: nearby(doc, parts) });
    } else if (op === "insert") throw fail("conflict", "There is already something in that place.");
    if (!gone(item.quote) || isObject(item.anchor)) return this.passage(base, now, after, item);
    if (same(now, after)) return [];
    return setSteps(now, after, item.split !== false).map((step) => ({ ...base, ...step }));
  }

  passage(base, now, after, item) {
    if (typeof now !== "string" || typeof after !== "string") throw fail("invalid_arguments", "quote only works on a text, with a text in after.");
    const given = item.anchor ?? {};
    const quote = String(item.quote ?? given.quote ?? "");
    const anchor = { quote, prefix: String(item.prefix ?? given.prefix ?? ""), suffix: String(item.suffix ?? given.suffix ?? ""), start: given.start };
    let spot;
    if (quote && !anchor.prefix && !anchor.suffix) {
      const spots = [];
      for (let at = now.indexOf(quote); at >= 0; at = now.indexOf(quote, at + 1)) spots.push(at);
      if (spots.length > 1 && !spots.includes(anchor.start)) throw fail("invalid_arguments", `The quoted text appears ${spots.length} times.`, { hint: "Quote more words, or add prefix with the words before it." });
      const start = spots.includes(anchor.start) ? anchor.start : spots[0];
      spot = spots.length ? { start, end: start + quote.length } : { why: "changed" };
    } else spot = locate(now, anchor);
    if (spot.why) throw fail("not_found", "The quoted text is not there.", { hint: "Copy it exactly as it is now." });
    const before = now.slice(spot.start, spot.end);
    return before === after ? [] : [{ ...base, op: "set", anchor: makeAnchor(now, spot.start, spot.end), before, after }];
  }

  // ---- checking against what is there now

  * check(change, docs, byId) {
    const deps = change.depends_on.map((d) => byId.get(d)).filter(Boolean);
    if (deps.some((d) => d.status === STALE)) return ["dependency"];
    if (change.op === "call") return this.toolIndex.size && !this.toolIndex.has(change.tool) ? ["gone"] : change.applied?.going ? ["already"] : [];
    const parts = splitPath(change.path);
    const now = yield* this.value(change.uri, change.path, docs);
    const waits = deps.some((d) => d.status === PENDING && d.op === "insert");
    if (change.op === "insert") {
      if (now !== MISSING) return ["already", now];
      if (!parts.length || waits) return [];
      return (yield* this.value(change.uri, joinPath(parts.slice(0, -1)), docs)) === MISSING ? ["gone"] : [];
    }
    if (waits) return [];
    if (change.op === "delete") return now === MISSING ? ["already"] : same(now, change.before) ? [] : ["changed", now];
    if (parts[parts.length - 1] === AFTER) {
      if (now === MISSING) return ["gone"];
      if (same(now, change.after)) return ["already", now];
      if (!gone(change.after) && !deps.some((d) => d.op === "insert") && (yield* this.value(change.uri, joinPath([...parts.slice(0, -2), change.after]), docs)) === MISSING) return ["gone", now];
      return [];
    }
    if (change.anchor) {
      if (typeof now !== "string") return ["gone"];
      const spot = locate(now, change.anchor);
      if (!spot.why) return [];
      const there = change.after && !locate(now, { ...change.anchor, quote: change.after }).why;
      return [there ? "already" : spot.why, around(now, change.anchor)];
    }
    if (now === MISSING && change.before !== null) return ["gone"];
    if (same(now, change.before)) return [];
    return [same(now, change.after) ? "already" : "changed", now];
  }

  /** Compare the waiting changes with the app and mark those that no longer fit (or fit again). */
  * refresh(pid, changes = this.changesOf(pid), docs = new Map()) {
    const byId = new Map(changes.map((c) => [c.id, c])); let ended = false;
    for (const change of changes) {
      if (!WAITS.has(change.status)) continue;
      if (change.applied?.going && change.op !== "call") {
        if (yield* this.landed(change, changes)) { ended = true; continue; }
        this.save(change, { applied: undefined });
      }
      const [why = null, now = null] = yield* this.check(change, docs, byId);
      const status = why ? STALE : PENDING;
      if (status !== change.status || why !== change.stale_reason || !same(now, change.current)) this.save(change, { status, stale_reason: why, current: now });
    }
    if (ended) this.settle(pid);
    return changes;
  }

  /** The app stopped while it was writing this change, before noting it: whether it got there, and then it is kept, with what
   *  takes it back. A call leaves nothing to compare: it is not run again by itself. */
  * landed(change, changes) {
    const { going, items, ...record } = change.applied; const docs = new Map(); let there = false;
    try {
      const now = yield* this.value(change.uri, change.path, docs);
      if (change.op === "delete") there = now === MISSING;
      else if (change.anchor) there = typeof now === "string" && !!locate(now, change.anchor).why && !locate(now, record.anchor).why;
      else if (change.op !== "insert") there = now !== MISSING && same(now, change.after);
      else if (now !== MISSING) { there = true; if (!same(now, change.after)) record.value = now; } else if (items) {
        const home = splitPath(change.path).slice(0, -1); const list = yield* this.value(change.uri, joinPath(home), docs);
        const mine = (Array.isArray(list) ? list : []).filter((i) => !items.includes(String(i?.id)) && Object.entries(change.after ?? {}).every(([k, v]) => k === "id" || same(i[k], v)));
        if (mine.length === 1) {                                     // the app gave it its own id
          there = true; record.path = joinPath([...home, mine[0].id]);
          if (!same(mine[0], change.after)) record.value = mine[0];
          this.rename(changes, change, record.path);
        }
      }
    } catch { /* the thing is gone: it is said as always */ }
    if (!there) return false;
    this.save(change, { status: KEPT, stale_reason: null, current: null, applied: record, decided_ts: going.ts, decided_by: going.by });
    const row = this.db.get("SELECT kept FROM decisions WHERE id = ?", going.decision); const kept = parse(row?.kept, []);
    if (row && !kept.includes(change.id)) this.db.run("UPDATE decisions SET kept = ? WHERE id = ?", dump([...kept, change.id]), going.decision);
    return true;
  }

  /** Note that these changes are about to be written, with what would take them back. */
  going(group, records) {
    const { decision, by } = this.deciding ?? {}; const going = { decision, by, ts: this.clock() };
    group.forEach((change, i) => this.save(change, { applied: { ...records[i], going } }));
  }

  // ---- reading

  view(pid, changes = this.changesOf(pid)) { return { ok: true, ...this.summary(this.row(pid)), changes: changes.map(({ applied: _applied, ...c }) => c) }; }

  get(pid) {
    return this.run(function* work() {
      const row = this.row(pid);
      return this.view(pid, row.status === OPEN || row.status === READY ? yield* this.refresh(pid) : this.changesOf(pid));
    }.bind(this));
  }

  list({ uri = "", status = "", limit = 50, check = false } = {}) {
    return this.run(function* work() {
      let wanted = (Array.isArray(status) ? status : String(status ?? "").split(",")).filter(Boolean);
      if (!wanted.length) wanted = [OPEN, READY];
      if (uri) { try { uri = this.norm(uri); } catch { /* looked for as it is */ } }
      this.showIdle();
      for (const { id } of this.db.all("SELECT DISTINCT proposal_id AS id FROM changes WHERE status = ? AND applied IS NOT NULL", PENDING)) yield* this.refresh(id);
      const rows = this.db.all(`SELECT * FROM proposals WHERE status IN (${wanted.map(() => "?").join(",")})${uri ? " AND (uri = ? OR id IN (SELECT proposal_id FROM changes WHERE uri = ?))" : ""}
        ORDER BY COALESCE(ready_ts, updated_ts) DESC LIMIT ?`, ...wanted, ...(uri ? [uri, uri] : []), Math.max(1, Math.min(Number(limit) || 50, 500)));
      if (check) { for (const row of rows) yield* this.refresh(row.id); if (uri) yield* this.follow(uri); }
      const items = rows.map((r) => this.summary(r));
      return { ok: true, app: this.app, proposals: items, counts: { proposals: items.length, pending: items.reduce((n, i) => n + i.counts.pending, 0) } };
    }.bind(this));
  }

  // ---- showing it

  /** The agent is done: show the proposal. One without changes is withdrawn. */
  ready(pid, summary = "") { return this.run(function* work() { return this.show(pid, summary); }.bind(this)); }

  show(pid, summary = "") {
    const row = this.row(pid);
    const counts = this.counts(pid);
    if (!counts.total) { this.touch(pid, { status: WITHDRAWN, bound: 0 }); return { ok: true, empty: true, proposal: this.summary(this.row(pid)) }; }
    this.touch(pid, { status: READY, bound: 0, ready_ts: this.clock(), ...(summary ? { summary: String(summary).trim().slice(0, 1000) } : {}) });
    if (row.status !== READY) this.emit("proposal.ready", { proposal: pid, uri: row.uri, title: row.title.slice(0, 120), request: row.request.slice(0, 200), agent: row.agent, pending: counts.pending, ...(modelQueue.said().work ? { work: modelQueue.said().work } : {}) });
    return { ok: true, proposal: this.summary(this.row(pid)) };
  }

  withdraw(pid) {
    return this.run(function* work() {
      const row = this.row(pid);
      this.touch(pid, { status: WITHDRAWN, bound: 0 });
      this.emit("proposal.closed", { proposal: pid, uri: row.uri, status: WITHDRAWN });
      return { ok: true, proposal: this.summary(this.row(pid)) };
    }.bind(this));
  }

  showIdle() {
    for (const { id } of this.db.all("SELECT id FROM proposals WHERE status = ? AND updated_ts < ?", OPEN, this.clock() - IDLE_READY_MS / 1000)) if (this.counts(id).pending) this.show(id);
  }

  /** An agent that never says it is done: its proposal is shown after 15 minutes without changes. */
  schedule() {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => { this.run(function* work() { this.showIdle(); }.bind(this)).catch(() => {}); }, IDLE_READY_MS + 5000);
    this.timer.unref?.();
  }

  // ---- deciding

  pick(changes, wanted, statuses) {
    if (wanted === "all") return changes.filter((c) => (statuses.includes(PENDING) ? c.status === PENDING : statuses.includes(c.status)));
    const out = new Set();
    for (const one of gone(wanted) || wanted === "" ? [] : [].concat(wanted)) {
      const found = changes.find((c) => c.id === String(one) || String(c.n) === String(one));
      if (!found) throw fail("not_found", `There is no change ${one} in this proposal.`);
      if (statuses.includes(found.status)) out.add(found);
    }
    return [...out];
  }

  /** Keep and discard changes. A kept change is written with the app's own function; a discarded one touches nothing. */
  decide(pid, { keep = null, discard = null, by = "person", why = "" } = {}) {
    return this.run(function* work() {
      this.row(pid);
      const changes = yield* this.refresh(pid);
      const byId = new Map(changes.map((c) => [c.id, c]));
      const chosen = this.pick(changes, keep, [PENDING, STALE]);
      const refused = this.pick(changes, discard, [PENDING, STALE]);
      if (chosen.some((c) => refused.includes(c))) throw fail("invalid_arguments", "A change cannot be kept and discarded at once.");
      this.deciding = null;
      const result = { ok: true, kept: [], also_kept: [], discarded: [], also_discarded: [], stale: [], failed: [] };
      const also = closure(refused, changes, true); const out = [...refused, ...also];
      for (const change of chosen) if (change.applied?.going) this.save(change, { applied: undefined });       // the person says to run it again
      if (chosen.length || out.length) {                                // the decision is written first: a cut leaves it with what was done
        this.db.run("INSERT INTO decisions(proposal_id, ts, by, kept, discarded, why) VALUES (?, ?, ?, '[]', ?, ?)", pid, this.clock(), by, dump(out.map((c) => c.id)), oneLine(why));
        this.deciding = { decision: this.db.get("SELECT MAX(id) AS id FROM decisions WHERE proposal_id = ?", pid).id, by };
      }
      for (const change of out) this.save(change, { status: DISCARDED, decided_ts: this.clock(), decided_by: by, stale_reason: null });
      result.discarded = refused.map((c) => c.id); result.also_discarded = also.map((c) => c.id);
      const picked = new Set(chosen.map((c) => c.id));
      const needed = closure(chosen, changes, false).filter((c) => !picked.has(c.id));
      for (const group of groups(ordered([...needed, ...chosen]))) yield* this.keep(group, changes, byId, by, result);
      result.also_kept = result.kept.filter((i) => !picked.has(i));
      result.kept = result.kept.filter((i) => picked.has(i));
      const kept = [...result.kept, ...result.also_kept]; const dropped = [...result.discarded, ...result.also_discarded];
      if (kept.length || dropped.length) this.db.run("UPDATE decisions SET kept = ? WHERE id = ?", dump(kept), this.deciding.decision);
      else if (this.deciding) this.db.run("DELETE FROM decisions WHERE id = ?", this.deciding.decision);
      this.deciding = null;
      yield* this.refresh(pid);
      result.proposal = this.settle(pid);
      return result;
    }.bind(this));
  }

  /** The reason of what is already decided: that of `changes`, each one its own, or that of the whole last decision. */
  sayWhy(pid, why, changes = null) {
    return this.run(function* work() {
      this.row(pid);
      const all = gone(changes) || changes === "" || (Array.isArray(changes) && !changes.length);
      const chosen = all ? [] : this.pick(this.changesOf(pid), changes, [KEPT, DISCARDED]);
      const last = all ? this.db.get("SELECT id FROM decisions WHERE proposal_id = ? AND undone = 0 AND (kept <> '[]' OR discarded <> '[]') ORDER BY id DESC LIMIT 1", pid) : null;
      if (!chosen.length && !last) throw fail("not_found", "There is no such decision.");
      for (const change of chosen) this.save(change, { why: oneLine(why) });
      if (last) this.db.run("UPDATE decisions SET why = ? WHERE id = ?", oneLine(why), last.id);
      return { ok: true, proposal: this.settle(pid) };
    }.bind(this));
  }

  /** Notice what the person did by hand to a change they had just kept: the corrected value goes with the change (`corrected`),
   * and says as much about what they want as keeping it. */
  * follow(uri, docs = new Map()) {
    const now = this.clock();
    if (!uri || now - (this.followed.get(uri) ?? 0) < 5) return;
    this.followed.set(uri, now);
    const rows = this.db.all("SELECT * FROM changes WHERE uri = ? AND op = 'set' AND status = ? AND decided_ts > ? ORDER BY decided_ts", uri, KEPT, now - FOLLOW_S);
    const all = rows.map((r) => ({ pid: r.proposal_id, at: r.decided_ts, change: Proposals.change(r) }));
    const touched = new Set();
    for (const { pid, at, change } of all) {
      const applied = change.applied ?? {};
      if (change.path.endsWith(`/${AFTER}`) || all.some((o) => o.at > at && o.change.path === change.path && (!change.anchor || over(change.after, o.change.before)))) continue;
      let value;
      try { value = yield* this.value(uri, change.path, docs); } catch { continue; }
      let corrected = null;
      if (change.anchor) {
        if (!applied.anchor || typeof value !== "string") continue;
        corrected = locate(value, applied.anchor).why === "changed" ? between(value, applied.anchor) : null;
      } else if (value !== MISSING && !same(value, "value" in applied ? applied.value : change.after)) corrected = value;
      if (!same(corrected, change.corrected)) { this.save(change, { corrected }); touched.add(pid); }
    }
    for (const pid of touched) this.settle(pid);
  }

  /** For the agent that is proposing, from the Hub: what the person keeps and discards in this place (once), and which of its
   * new changes go against it. Nothing without a Hub. */
  async advice(pid, numbers = []) {
    const out = {}; const { uri } = this.row(pid);
    if (!this.briefed.has(pid)) {
      this.briefed.add(pid);
      const said = await taste.brief(uri, { proposal: pid });
      if (said) out.preferences = said.text;
    }
    if (numbers.length) {
      const added = this.changesOf(pid).filter((c) => numbers.includes(c.n)), notes = await taste.look(uri, added, { proposal: pid });
      if (notes.length) out.reconsider = notes.map((n) => n.text);
      const said = await this.prose(pid, uri, added);
      if (said) out.prose = said;
    }
    return out;
  }

  /** What reads as if a machine had written it in the changes just added (`prose.js`), so that the agent corrects it before the
   * person sees it: twice at most for a proposal, a third pass makes a text worse. Nothing in an app without it. */
  async prose(pid, uri, changes) {
    const rounds = this.prosed.get(pid) ?? 0;
    if (rounds >= 2) return null;
    let places = [];
    try {
      const { written, genreOfThing } = await import("./prose.js");
      places = written(changes.filter((c) => c.op === "set"), { genre: genreOfThing(uri) });
    } catch { return null; }
    if (!places.length) return null;
    this.prosed.set(pid, rounds + 1);
    return { places, attempt: rounds + 1, of: 2, do: "Before proposal_ready, correct those places and add those changes again: the new one takes the place of the first. Leave them if the request asked for those words." };
  }

  * keep(group, changes, byId, by, result) {
    const docs = new Map(); const ready = [];
    for (const change of group) {
      const needs = change.depends_on.filter((d) => byId.has(d) && byId.get(d).status !== KEPT);
      if (needs.length) { result.failed.push({ id: change.id, code: "dependency", error: "It depends on a change that is not kept.", needs }); continue; }
      const [why, now = null] = yield* this.check(change, docs, byId);
      if (why) { this.save(change, { status: STALE, stale_reason: why, current: now }); result.stale.push({ id: change.id, stale_reason: why, current: now }); } else ready.push(change);
    }
    if (!ready.length) return;
    let applied;
    try { applied = yield* this.write(ready, changes, docs); } catch (error) {
      for (const change of ready) this.save(change, { applied: undefined });
      result.failed.push(...ready.map((c) => ({ id: c.id, code: error?.code ?? "failed", error: String(error?.message ?? error).slice(0, 300) })));
      return;
    }
    ready.forEach((change, i) => {
      this.save(change, { status: KEPT, stale_reason: null, current: null, applied: applied[i], decided_ts: this.clock(), decided_by: by });
      result.kept.push(change.id);
    });
    if (this.deciding) this.db.run("UPDATE decisions SET kept = ? WHERE id = ?", dump(result.kept), this.deciding.decision);
  }

  // ---- writing with the app's functions

  put(uri, where, op, value, after = null, change = {}) {
    const { kind } = this.kindOf(uri);
    if (!where && !kind.whole) throw fail("unsupported", `${this.app} cannot create or delete a ${kind.name} from a proposal.`);
    return kind.apply(this.ref(uri, where, op, after, change), value);
  }

  * place(change, docs) {
    const parts = splitPath(change.path);
    const items = parts.length ? yield* this.value(change.uri, joinPath(parts.slice(0, -1)), docs) : null;
    const wanted = change.position?.after;
    if (!Array.isArray(items) || !items.length || gone(wanted)) return null;
    if (indexOf(items, wanted) >= 0) return wanted;
    const at = Math.max(0, Math.min(Number(change.position.index) || items.length, items.length));
    return at ? items[at - 1].id : null;
  }

  /** Write a group of changes that fit and say, for each, what is needed to take it back. */
  * write(group, changes, docs) {
    const [first] = group; let { uri } = first; let where = first.path;
    if (first.op === "call") return [yield* this.runCall(first)];
    if (first.op === "set" && first.anchor) {
      const text = yield* this.value(uri, where, docs);
      const spots = group.map((c) => [locate(text, c.anchor), c.after ?? ""]);
      let [now, moved] = splice(text, spots);
      this.going(group, moved.map((m) => ({ anchor: makeAnchor(now, ...m) })));
      yield this.put(uri, where, "set", now, null, first);
      const fresh = yield* this.value(uri, where, new Map());
      if (ignored(text, now, fresh)) throw this.notKept(first);
      if (typeof fresh === "string" && fresh !== now) {             // the app tidied the text: find each passage again
        const wrote = now;
        moved = moved.map((m) => { const s = locate(fresh, makeAnchor(wrote, ...m)); return s.why ? m : [s.start, s.end]; });
        now = fresh;
      }
      this.shift(uri, where, text, now, spots, new Set(group.map((c) => c.id)), changes);
      return moved.map((m) => ({ anchor: makeAnchor(now, ...m) }));
    }
    const record = {}; const home = first.op === "insert" ? null : homeOf(first);
    if (home) {                                                     // where the item was, to put it back there
      const items = yield* this.value(uri, joinPath(home.parts), docs); const at = Array.isArray(items) ? indexOf(items, home.item) : -1;
      if (at >= 0) record.place = position(items, at);
    }
    const before = first.op !== "insert" && where ? yield* this.value(uri, where, docs) : MISSING;
    if (first.op === "set" && before === MISSING) record.created = true;
    const after = first.op === "insert" ? yield* this.place(first, docs) : null;
    const beside = first.op === "insert" && where ? yield* this.value(uri, joinPath(splitPath(where).slice(0, -1)), docs) : null;
    this.going([first], [{ ...record, ...(Array.isArray(beside) ? { items: beside.map((i) => String(i?.id)) } : {}) }]);
    const made = yield this.put(uri, where, first.op, first.op === "delete" ? MISSING : first.after, after, first);
    if (first.op === "insert" && !where) {
      const named = made ? this.uri(this.kindOf(uri).kind.name, made) : uri;
      if (named !== uri) {                                             // the app gave the new thing its own id
        const [pid] = first.id.split("-");
        this.db.run("UPDATE proposals SET uri = ? WHERE id = ? AND uri = ?", named, pid, uri);
        for (const c of changes.filter((x) => x.uri === uri)) this.save(c, { uri: named });
        uri = named;
      }
    } else if (first.op === "insert" && typeof made === "string" && made && made !== where) { record.path = made; this.rename(changes, first, made); where = made; }
    if (where || first.op !== "delete") {
      const now = yield* this.value(uri, where, new Map());
      if (where && ignored(before, first.op === "delete" ? MISSING : first.after, now)) {
        const items = first.op === "insert" ? yield* this.value(uri, joinPath(splitPath(where).slice(0, -1)), new Map()) : null;
        if (!Array.isArray(items) || same(items, Array.isArray(beside) ? beside : [])) throw this.notKept(first);       // else an item under another id is there
      }
      if (first.op !== "delete" && now !== MISSING && !same(now, first.after)) record.value = now;       // the app stored it its own way
    }
    return [record];
  }

  /** The app answered that all was well and the thing is as it was: it does not keep that place. */
  notKept(change) {
    const what = change.label || change.path;
    return fail("not_kept", `The app left «${what}» as it was: it does not keep that change.`, { hint: "Look at the places of the thing with proposal_document.", details: { path: change.path, label: what } });
  }

  /** The other passages of this text (in any proposal) get the context they have now. */
  shift(uri, where, old, now, spots, own, live = []) {
    for (const row of this.db.all("SELECT * FROM changes WHERE uri = ? AND path = ? AND anchor IS NOT NULL AND status IN (?, ?)", uri, where, PENDING, KEPT)) {
      const change = Proposals.change(row);
      if (own.has(change.id)) continue;
      const anchor = change.status === KEPT ? change.applied?.anchor : change.anchor;
      const spot = anchor ? locate(old, anchor) : { why: "changed" };
      if (spot.why || spots.some(([s]) => s.start < spot.end && spot.start < s.end)) continue;
      const by = spots.filter(([s]) => s.end <= spot.start).reduce((n, [s, text]) => n + text.length - (s.end - s.start), 0);
      const fresh = makeAnchor(now, spot.start + by, spot.end + by);
      if (fresh.quote !== anchor.quote) continue;
      const values = change.status === KEPT ? { applied: { ...change.applied, anchor: fresh } } : { anchor: fresh };
      this.save(change, values);
      const twin = live.find((c) => c.id === change.id);
      if (twin) Object.assign(twin, values);
    }
  }

  /** The app gave a new item another id: what pointed at the proposed one points at it. */
  rename(changes, source, where) {
    const old = splitPath(source.path); const now = splitPath(where);
    if (!old.length || !now.length) return;
    const [was, is] = [old[old.length - 1], now[now.length - 1]];
    const swap = (v) => (Array.isArray(v) ? v.map(swap) : isObject(v) ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, swap(x)])) : v === was ? is : v);
    for (const change of changes) {
      const leans = change.depends_on.includes(source.id);
      if (change.id === source.id || !WAITS.has(change.status) || (!leans && change.uri !== source.uri)) continue;
      const parts = splitPath(change.path); const values = {};
      if (under(parts, old)) values.path = joinPath([...now, ...parts.slice(old.length)]);
      if (change.position) values.position = swap(change.position);
      if (parts[parts.length - 1] === AFTER || (leans && (change.op === "insert" || change.op === "set"))) values.after = swap(change.after);
      if (change.arguments && leans) values.arguments = swap(change.arguments);
      if (Object.keys(values).length) this.save(change, values);
    }
  }

  /** Run a stored call. A tool with `undo(record)` (and `capture(args)`, what it needs from before) can be taken back. */
  * runCall(change) {
    const tool = this.toolIndex.get(change.tool);
    if (!this.callFn || !tool) throw fail("unsupported", "This app cannot run stored calls.");
    const args = change.arguments ?? {};
    const before = typeof tool.undo === "function" && tool.capture ? yield tool.capture(args) : null;
    this.going([change], [{}]);
    const result = plain(yield this.callFn(change.tool, args)) ?? null;
    return { result: JSON.stringify(result).slice(0, 300), ...(typeof tool.undo === "function" ? { undo: { tool: change.tool, args, before, result } } : {}) };
  }

  // ---- undoing a decision

  /** Take back decisions: a kept change is written back, a discarded one waits again. Without `changes`, the last decision. */
  undo(pid, changes = null) {
    return this.run(function* work() {
      this.row(pid);
      const rows = this.changesOf(pid); const byId = new Map(rows.map((c) => [c.id, c]));
      let last = null; let chosen;
      if (gone(changes) || changes === "" || (Array.isArray(changes) && !changes.length)) {
        last = this.db.get("SELECT * FROM decisions WHERE proposal_id = ? AND undone = 0 AND (kept <> '[]' OR discarded <> '[]') ORDER BY id DESC LIMIT 1", pid);
        if (!last) throw fail("not_found", "There is no decision to undo.");
        chosen = [...parse(last.kept, []), ...parse(last.discarded, [])].map((i) => byId.get(i)).filter((c) => c && (c.status === KEPT || c.status === DISCARDED));
      } else chosen = this.pick(rows, changes, [KEPT, DISCARDED]);
      const more = [];
      const lean = (c) => { for (const o of rows) if (o.depends_on.includes(c.id) && o.status === KEPT && !chosen.includes(o) && !more.includes(o)) { more.push(o); lean(o); } };
      chosen.filter((c) => c.status === KEPT).forEach(lean);
      const result = { ok: true, undone: [], also_undone: [], conflicts: [] };
      const firm = []; const kept = this.asKept(pid, ordered(rows));
      let left = kept.filter((c) => chosen.includes(c) || more.includes(c)).reverse();
      for (let size = Infinity; left.length && left.length < size;) {  // one that does not fit may fit once the others are back
        size = left.length; result.conflicts = [];
        const again = [];
        for (const change of left) {
          if (change.status === KEPT) {
            try { yield* this.takeBack(change, kept); } catch (error) {
              const said = { id: change.id, code: error?.code ?? "failed", error: String(error?.message ?? error).slice(0, 300) };
              if (change.op === "call") firm.push(said); else { result.conflicts.push(said); again.push(change); }
              continue;
            }
          }
          this.save(change, { status: PENDING, stale_reason: null, current: null, applied: undefined, why: "", decided_ts: null, decided_by: null });
          result[more.includes(change) ? "also_undone" : "undone"].push(change.id);
        }
        left = again;
      }
      result.conflicts.unshift(...firm);
      if (last && !result.conflicts.length) this.db.run("UPDATE decisions SET undone = 1 WHERE id = ?", last.id);
      yield* this.refresh(pid);
      if (result.conflicts.length && !result.undone.length) {
        throw fail("conflict", result.conflicts[0].error, { hint: "Look at it as it is now: undoing would lose a later edit.", details: { conflicts: result.conflicts } });
      }
      result.proposal = this.settle(pid);
      return result;
    }.bind(this));
  }

  /** The changes in the order they were kept. */
  asKept(pid, changes) {
    const turns = new Map(); let turn = 0;
    for (const row of this.db.all("SELECT kept FROM decisions WHERE proposal_id = ? ORDER BY id", pid)) for (const id of parse(row.kept, [])) turns.set(id, turn += 1);
    return [...changes].sort((a, b) => (turns.get(a.id) ?? 0) - (turns.get(b.id) ?? 0));
  }

  /** An item is in its list again: what was kept later and stood where it is now follows it, and what named it by an id it
   *  no longer has names the new one. */
  cameBack(source, after, where, made, rows) {
    const old = splitPath(where); const now = splitPath(made); const [was, is] = [old[old.length - 1], now[now.length - 1]];
    const home = homeOf(source).list; const moved = (parts) => joinPath([...now, ...parts.slice(old.length)]);
    let later = false;
    for (const change of rows) {
      if (change.id === source.id) { later = true; continue; }
      if (change.uri !== source.uri) continue;
      const parts = splitPath(change.path); const values = {}; let applied = change.applied ?? {};
      const mine = homeOf(change)?.list === home;
      if (later && mine && change.status === KEPT && applied.place && String(applied.place.after) === String(after)) {
        values.applied = applied = { ...applied, place: { after: is, index: applied.place.index + 1 } };
      }
      if (is !== was) {
        if (under(parts, old)) values.path = moved(parts);
        if (applied.path && under(splitPath(applied.path), old)) values.applied = applied = { ...applied, path: moved(splitPath(applied.path)) };
        if (mine) {
          if (applied.place && String(applied.place.after) === was) values.applied = { ...applied, place: { ...applied.place, after: is } };
          if (change.position && String(change.position.after) === was) values.position = { ...change.position, after: is };
          if (parts[parts.length - 1] === AFTER) for (const k of ["before", "after"]) if (String(change[k]) === was) values[k] = is;
        }
      }
      if (Object.keys(values).length) this.save(change, values);
    }
  }

  * takeBack(change, rows) {
    const applied = change.applied ?? {}; const docs = new Map();
    const edited = () => fail("conflict", `«${change.label || change.path}» was edited after it was kept.`);
    if (change.op === "call") {
      const tool = this.toolIndex.get(change.tool);
      if (!applied.undo || typeof tool?.undo !== "function") throw fail("unsupported", `${change.tool} cannot be undone.`);
      yield tool.undo(applied.undo);
      return;
    }
    const { uri } = change; const where = applied.path || change.path; const parts = splitPath(where);
    const now = yield* this.value(uri, where, docs);
    if (change.op === "set" && change.anchor) {
      const spot = typeof now === "string" ? locate(now, applied.anchor) : { why: "changed" };
      if (spot.why) { if (typeof now === "string" && !locate(now, change.anchor).why) return; throw edited(); }       // it is back already
      const back = change.before ?? "";
      const [text] = splice(now, [[spot, back]]);
      yield this.put(uri, where, "set", text, null, change);
      this.shift(uri, where, now, text, [[spot, back]], new Set([change.id]), rows);
      this.save(change, { anchor: makeAnchor(text, spot.start, spot.start + back.length) });
      return;
    }
    if (change.op === "delete") {
      if (now !== MISSING) { if (same(now, change.before)) return; throw fail("conflict", "There is something in its place again."); }
      const after = change.position ? yield* this.place(applied.place ? { ...change, position: applied.place } : change, docs) : null;
      const made = yield this.put(uri, where, change.position ? "insert" : "set", change.before, after, change);
      if (change.position) this.cameBack(change, after, where, typeof made === "string" && made ? made : where, rows);
      if (typeof made === "string" && made && made !== where) { const p = splitPath(made); this.save(change, { path: made, before: { ...change.before, id: p[p.length - 1] } }); }
      return;
    }
    if (parts[parts.length - 1] === AFTER) {
      if (now === MISSING) throw edited();
      const items = yield* this.value(uri, joinPath(parts.slice(0, -2)), docs);
      const back = applied.place ? applied.place.after : change.before;
      if (!gone(back) && (!Array.isArray(items) || indexOf(items, back) < 0)) throw fail("conflict", "The item it followed is gone.");
      yield this.put(uri, where, "set", back, null, change);
      return;
    }
    if (!same(now, "value" in applied ? applied.value : change.after)) {
      if (change.op === "insert" || applied.created ? now === MISSING : same(now, change.before)) return;       // the app stopped before noting that it was back
      throw edited();
    }
    if (change.op === "insert" || applied.created) yield this.put(uri, where, "delete", MISSING, null, change);
    else yield this.put(uri, where, "set", change.before, null, change);
  }

  settle(pid) {
    const before = this.row(pid); const counts = this.counts(pid);
    this.touch(pid, before.status === READY || before.status === CLOSED ? { status: counts.pending ? READY : CLOSED } : {});
    const row = this.row(pid);
    this.emit("proposal.changed", { proposal: pid, uri: row.uri, counts });
    if (row.status === CLOSED) this.emit("proposal.closed", { proposal: pid, uri: row.uri, status: CLOSED });
    return this.summary(row);
  }

  // ---- a normal call, as a proposal

  /** How to answer a tool call that belongs to a proposal, or null to run it as always. Takes `_mode` and `_proposal` out of `args`. */
  plan(name, args, { write, agent = "", session = "", mode = "", proposal = "", reason = "" } = {}) {
    const how = String(args._mode || mode || "").trim().toLowerCase();
    const wanted = String(args._proposal || proposal || "").trim();
    delete args._mode; delete args._proposal;
    if (how === "apply" || how === "direct") return null;
    let bound = null;
    if (wanted) bound = this.row(wanted);
    else if (session) bound = this.db.get("SELECT * FROM proposals WHERE session = ? AND bound = 1 AND status IN (?, ?, ?) ORDER BY created_ts DESC LIMIT 1", session, OPEN, READY, CLOSED) ?? null;
    if (!write) return bound && this.sandbox && this.rehearse(name) && this.counts(bound.id).pending ? () => this.run(() => this.branchRead(bound.id, name, args)) : null;
    if (!bound && how !== "propose") return null;
    return async () => {
      const result = await this.run(() => this.proposing(bound, name, args, { agent, session, reason }));
      return { ...result, proposal: { ...result.proposal, ...await this.advice(result.proposal.id, result.proposal.changes) } };
    };
  }

  touched(name, args, result, extra = []) {
    const found = [...extra];
    if (this.things) found.push(...(this.things(name, { ...args }, result) ?? []));
    else {
      for (const source of [args, isObject(result) ? result : {}]) for (const kind of this.kinds.keys()) {
        const value = source[`${kind}_id`] ?? source[`${kind}Id`];
        if ((typeof value === "string" && value) || typeof value === "number") found.push(this.uri(kind, value));
      }
    }
    return [...new Set(found.filter(Boolean).map((u) => this.norm(u)))];
  }

  * target(bound, name, args, { agent, session, reason }, about = "") {
    if (bound) {
      if (bound.status === WITHDRAWN) throw fail("conflict", "That proposal was withdrawn.", { hint: "Open another one with proposal_open." });
      return bound;
    }
    const uris = about ? [this.norm(about)] : this.touched(name, args, null);
    for (const uri of uris) {
      const row = this.db.get("SELECT * FROM proposals WHERE uri = ? AND status = ? AND agent = ? AND session = ? ORDER BY created_ts DESC LIMIT 1", uri, OPEN, agent, session);
      if (row) return row;
    }
    const mine = session ? this.db.get("SELECT * FROM proposals WHERE session = ? AND status = ? ORDER BY created_ts DESC LIMIT 1", session, OPEN) : null;
    if (mine) return mine;
    if (!uris.length) {                                                // maybe it makes something new: seen once it is rehearsed
      const pid = newUlid(); const now = this.clock();
      this.db.run("INSERT INTO proposals(id, uri, request, agent, session, bound, created_ts, updated_ts) VALUES (?, '', ?, ?, ?, ?, ?, ?)",
        pid, this.asked(name, args, reason), agent, session, session ? 1 : 0, now, now);
      return this.row(pid);
    }
    return this.row((yield* this.opening(uris[0], this.asked(name, args, reason), { agent, session })).id);
  }

  /** What a proposal opened by a call says it is for: its reason, or the app's own words for that call. Never the tool's name;
   *  with neither, "" and `proposing` names what changes. */
  asked(name, args, reason) {
    if (reason) return reason;
    try { return String(this.says?.(name, { ...args }) || "").trim(); } catch { return ""; }
  }

  /** The places a proposal changes, for one that was opened without saying what for (`proposals.js` has the same). */
  named(pid) {
    const labels = [...new Set(this.changesOf(pid).map((c) => c.label).filter(Boolean))];
    return labels.slice(0, 3).join(", ") + (labels.length > 3 ? ` (+${labels.length - 3})` : "");
  }

  * proposing(bound, name, args, who) {
    const { schema } = this.toolIndex.get(name) ?? {};                 // a call that could never run is refused now, not when it is kept
    if (typeof schema?.parse === "function") schema.parse(args);
    let said = this.translate ? yield this.translate(name, { ...args }, who) : null;
    let about = "";
    if (isObject(said)) { about = String(said.uri || ""); said = said.changes ?? []; }
    const row = yield* this.target(bound, name, args, who, about);
    const pid = row.id; let result = { ok: true, proposed: true }; let made;
    const unsaid = row.request === this.named(pid);
    if (said) made = said.length ? (yield* this.adding(pid, said.map((c) => ({ reason: who.reason, ...(about ? { uri: about } : {}), ...c })))).added : [];
    else {
      const tool = this.toolIndex.get(name);
      let run;
      try {
        run = this.sandbox && tool && tool.run?.constructor?.name !== "AsyncFunction" && this.rehearse(name) ? this.rehearsal(pid, name, args) : null;
        if (!row.uri && ![...(run?.steps.values() ?? [])].some((s) => s.length)) {
          throw fail("invalid_arguments", `${name} does not say what it changes.`, { hint: "Open a proposal first with proposal_open and pass its id." });
        }
      } catch (error) { if (!row.uri) this.db.run("DELETE FROM proposals WHERE id = ?", pid); throw error; }
      if (run) { result = run.result; made = this.db.tx(() => this.fold(pid, run, who.reason)); } else made = [this.storeCall(pid, row, name, args, who.reason)];
      if (!row.uri && made.length) {                                   // a proposal is about what its first call made
        const [{ uri }] = made; const { kind, id } = this.kindOf(uri); const doc = run.after.get(uri) ?? {};
        this.touch(pid, { uri, title: String(doc.title || doc.name || "").slice(0, 200), url: String(kind.url?.(id, "") ?? "").slice(0, 500) });
      }
    }
    this.touch(pid, { ...(row.status === CLOSED ? { status: OPEN, ready_ts: null } : {}), ...(unsaid ? { request: this.named(pid) } : {}) });
    this.schedule();
    return { ...(isObject(result) ? result : { result: result ?? null }), proposal: { id: pid, changes: made.map((c) => c.n), pending: this.counts(pid).pending, applied: false } };
  }

  storeCall(pid, row, name, args, reason) {
    const [uri = row.uri] = this.touched(name, args, null);
    const inside = JSON.stringify(args);
    const needs = this.changesOf(pid).filter((c) => c.op === "insert" && WAITS.has(c.status) && c.path && inside.includes(JSON.stringify(splitPath(c.path).pop()))).map((c) => c.id);
    const label = String(this.says?.(name, { ...args }) || this.toolIndex.get(name)?.description || name).trim().split("\n")[0].slice(0, 200);
    return this.insert(pid, { uri, op: "call", path: "", label, reason, tool: name, arguments: args, after: inside.slice(0, 300), depends_on: needs });
  }

  /** The app's transaction, always rolled back, with the family silent. */
  inside(work) {
    let out;
    rehearsals += 1;
    try {
      muted(() => { try { this.sandbox(() => { out = work(); throw ROLLBACK; }); } catch (error) { if (error !== ROLLBACK) throw error; } });
    } finally { rehearsals -= 1; }
    return out;
  }

  /** Put the waiting changes of a proposal in place (only inside `inside`). */
  * materialise(pid) {
    const changes = this.changesOf(pid); const byId = new Map(changes.map((c) => [c.id, c]));
    for (const group of groups(ordered(changes.filter((c) => c.status === PENDING && c.op !== "call")))) {
      const docs = new Map(); const [first] = group;
      if (first.op === "set" && first.anchor) {
        const text = yield* this.value(first.uri, first.path, docs);
        const spots = typeof text === "string" ? group.map((c) => [locate(text, c.anchor), c.after ?? ""]).filter(([s]) => !s.why) : [];
        if (spots.length) yield this.put(first.uri, first.path, "set", splice(text, spots)[0], null, first);
        continue;
      }
      if ((yield* this.check({ ...first, depends_on: [] }, docs, byId))[0]) continue;
      yield this.put(first.uri, first.path, first.op, first.op === "delete" ? MISSING : first.after, first.op === "insert" ? yield* this.place(first, docs) : null, first);
    }
  }

  now(name, args) {
    const result = this.callFn(name, { ...args });
    if (promised(result)) { result.catch?.(() => {}); throw new Error(`${name} is asynchronous: it cannot be in «rehearse»`); }
    return plain(result);
  }

  /** `work()` (synchronous) with the waiting changes of a proposal in place: how the thing would look. Nothing it writes stays. */
  within(pid, work) {
    if (!this.sandbox) return Promise.reject(fail("unsupported", "This app cannot show a proposal in place."));
    return this.run(function* look() { this.row(pid); return this.inside(() => { driveNow(this.materialise(pid)); return work(); }); }.bind(this));
  }

  * branchRead(pid, name, args) {
    const result = this.inside(() => { driveNow(this.materialise(pid)); return this.now(name, args); });
    return { ...(isObject(result) ? result : { result: result ?? null }), proposal: { id: pid, applied: false } };
  }

  /** Run the tool in the sandbox: what it did to each thing, or null when it reaches outside it. */
  rehearsal(pid, name, args) {
    const known = this.changesOf(pid).filter((c) => c.status === PENDING && c.op !== "call").map((c) => c.uri);
    const uris = this.touched(name, args, null, [this.row(pid).uri, ...known]);                  // touched() leaves an empty one out
    const read = (u) => driveNow(this.document(u));
    let start; let after; let result;
    try {
      this.inside(() => {
        driveNow(this.materialise(pid));
        start = new Map(uris.map((u) => [u, read(u)]));
        result = this.now(name, args);
        after = new Map(this.touched(name, args, result, uris).map((u) => [u, read(u)]));
      });
    } catch (error) { if (error instanceof Muted) return null; throw error; }
    const base = new Map([...after.keys()].map((u) => [u, read(u)]));
    const steps = new Map();
    for (const [uri, doc] of after) {
      const before = start.has(uri) ? start.get(uri) : base.get(uri);
      if (before !== MISSING && doc !== MISSING) { steps.set(uri, diff(before, doc)); continue; }
      if (before === doc) continue;
      if (!this.kindOf(uri).kind.whole) return null;
      steps.set(uri, [{ op: before === MISSING ? "insert" : "delete", parts: [], before, after: doc }]);
    }
    return { result, steps, base, after };
  }

  /** Turn what a rehearsed tool did into changes of the proposal, joined with those it already had. */
  fold(pid, { steps, base, after }, reason) {
    const touched = new Map();
    for (const [uri, found] of steps) {
     const lists = new Map();
     for (const step of found) {
      const { parts } = step; const where = joinPath(parts);
      const waiting = this.changesOf(pid).filter((c) => c.uri === uri && WAITS.has(c.status) && c.op !== "call");
      const above = waiting.find((c) => (c.op === "insert" || (c.op === "set" && !c.anchor)) && under(parts, splitPath(c.path)) && (c.path !== where || c.op === "insert"));
      if (above) {                                                   // inside something already proposed: that value grows
        const there = splitPath(above.path); const value = walk(after.get(uri), there);
        if (value === MISSING) { for (const c of waiting) if (c === above || c.depends_on.includes(above.id)) this.drop(c); } else {
          const items = above.op === "insert" && there.length ? walk(after.get(uri), there.slice(0, -1)) : null;
          this.save(above, { after: value, ...(Array.isArray(items) ? { position: position(items, indexOf(items, there[there.length - 1])) } : {}) });
          touched.set(above.id, above);
        }
        continue;
      }
      if (parts[parts.length - 1] === AFTER) { lists.set(joinPath(parts.slice(0, -2)), parts.slice(0, -2)); continue; }
      if (step.position) lists.set(joinPath(parts.slice(0, -1)), parts.slice(0, -1));
      const here = waiting.filter((c) => under(splitPath(c.path), parts));
      const before = walk(base.get(uri), parts); const value = walk(after.get(uri), parts);
      if (same(before, value) && (before === MISSING) === (value === MISSING)) { here.forEach((c) => this.drop(c)); continue; }
      let fresh;
      if (value === MISSING) fresh = [{ op: "delete", before, position: step.position }];
      else if (before === MISSING && (step.op === "insert" || !parts.length)) fresh = [{ op: "insert", after: value, position: step.position }];
      else fresh = setSteps(before, value, true);
      for (const c of here) {
        const twin = fresh.findIndex((s) => c.path === where && c.op === s.op && same(c.after, s.after) && same(c.before, s.before) && quoteOf(c) === quoteOf(s));
        if (twin >= 0) fresh.splice(twin, 1); else this.drop(c);
      }
      const label = this.label(uri, where, (value === MISSING ? null : after.get(uri)) ?? base.get(uri)); const current = this.changesOf(pid);
      for (const one of fresh) {
        const change = { uri, path: where, label, reason, ...one };
        const made = this.insert(pid, { ...change, depends_on: implied(change, current) });
        touched.set(made.id, made);
      }
     }
     for (const home of lists.values()) for (const made of this.foldOrder(pid, uri, home, walk(base.get(uri), home), walk(after.get(uri), home), after.get(uri) ?? base.get(uri), reason)) touched.set(made.id, made);
    }
    return [...touched.values()];
  }

  /** The moves of a list, all of them again: where each item goes depends on the others. */
  foldOrder(pid, uri, home, before, after, doc, reason, said = new Map()) {
    if (!Array.isArray(before) || !Array.isArray(after) || !isItems(before) || !isItems(after)) return [];
    const list = JSON.stringify([uri, ...home]);
    const here = this.changesOf(pid).filter((c) => WAITS.has(c.status) && homeOf(c)?.list === list);
    for (const c of here) {
      const at = c.op === "insert" ? indexOf(after, homeOf(c).item) : -1;
      if (at >= 0 && !same(c.position, position(after, at))) this.save(c, { position: position(after, at) });
    }
    const want = movesOf(before, after).map(([key, was, is]) => ({ path: joinPath([...home, key, AFTER]), before: was, after: is }));
    const have = here.filter((c) => c.op === "set");
    while (want.length && have.length && have[0].path === want[0].path && same([have[0].before, have[0].after], [want[0].before, want[0].after])) { want.shift(); have.shift(); }
    have.forEach((c) => this.drop(c));
    return want.map((one) => {
      const own = said.get(one.path); const change = { uri, label: this.label(uri, one.path, doc), reason: own?.reason || reason, op: "set", ...one };
      return this.insert(pid, { ...change, depends_on: [...new Set([...(own?.needs ?? []), ...implied(change, this.changesOf(pid))])] });
    });
  }

  // ---- the common tools

  /** The thing as its changes address it. Without `path`, its tables (lists whose rows have an id), a few places and, if it is
   * short or with `whole`, the document; with the `path` of a table, a page of its rows; with any other, the value there. */
  async read(uri, path = "", { offset = 0, limit = 200, whole = false } = {}) {
    const { kind, id } = this.kindOf(uri);
    let doc = MISSING;
    try { const found = await kind.load(id); if (!gone(found)) doc = plain(found); } catch (error) {
      if (error?.code !== "not_found" && error?.status !== 404) throw error;
    }
    if (doc === MISSING) throw fail("not_found", `${uri} does not exist.`);
    const title = String((kind.title ? await kind.title(id) : "") || (isObject(doc) ? doc.title || doc.name : "") || "");
    const out = { ok: true, uri: this.uri(kind.name, id), kind: kind.name, title,
      revision: crypto.createHash("sha256").update(canon(doc)).digest("hex").slice(0, 12) };
    const parts = splitPath(path);
    if (!parts.length) {
      const shown = whole || (!Array.isArray(doc) && JSON.stringify(doc).length <= DOCUMENT_CHARS);
      return { ...out, tables: tablesIn(doc), places: places(doc).split(", ").filter(Boolean), ...(shown ? { document: doc } : {}) };
    }
    const value = walk(doc, parts);
    if (value === MISSING) throw fail("not_found", "That place does not exist.", { hint: nearby(doc, parts) });
    if (!isItems(value) && !(Array.isArray(value) && !value.length)) return { ...out, path: joinPath(parts), value };
    const from = Math.max(0, Math.trunc(Number(offset) || 0)), size = Math.max(1, Math.min(Math.trunc(Number(limit) || 200), 1000));
    return { ...out, path: joinPath(parts), columns: columnsOf(value), rows: value.slice(from, from + size), offset: from, total: value.length, next: from + size < value.length ? from + size : null };
  }

  /** The catalogue entries of the common tools, marked so that whoever joins the catalogues of several apps shows them once. */
  catalog() {
    const kinds = [...this.kinds.keys()].map((k) => `hoard://${this.app}/${k}/<id>`).join(", ");
    return Object.entries(COMMON_TOOLS).map(([name, t]) => ({ name, description: t.description.replace("{kinds}", kinds), inputSchema: t.inputSchema, "x-common": "proposals",
      annotations: { readOnlyHint: t.readOnly, destructiveHint: false, idempotentHint: t.readOnly, openWorldHint: false } })).concat(this.extra.flatMap((one) => one.catalog()));
  }

  hasTool(name) { return Object.hasOwn(COMMON_TOOLS, name) || this.extra.some((one) => one.hasTool(name)); }

  async callTool(name, args = {}, { agent = "", session = "" } = {}) {
    const other = this.extra.find((one) => one.hasTool(name));
    if (other) return other.callTool(name, args);
    const pid = String(args.proposal ?? "");
    if (name === "proposal_document") return this.read(await this.address(args.uri), args.path ?? "", { offset: args.offset ?? 0, limit: args.limit ?? 200 });
    if (!["proposal_open", "proposal_list"].includes(name) && !pid) throw fail("invalid_arguments", "Say which proposal.", { hint: "proposal_list gives the ids." });
    switch (name) {
      case "proposal_open": {
        const made = await this.open(await this.address(args.uri), args.request, { title: args.title ?? "", agent, session, changes: args.changes });
        return { ...made, ...await this.advice(made.id, made.changes.map((c) => c.n)) };
      }
      case "proposal_add": {
        const added = await this.add(pid, args.changes);
        return { ...added, ...await this.advice(pid, added.changes.map((c) => c.n)) };
      }
      case "proposal_ready": return this.ready(pid, args.summary ?? "");
      case "proposal_list": return this.list({ uri: args.uri ?? "", status: args.status ?? "", limit: args.limit ?? 50 });
      case "proposal_get": return this.get(pid);
      case "proposal_decide":
        if (args.why && !args.keep && !args.discard) return this.sayWhy(pid, args.why, args.changes);
        return this.decide(pid, { keep: args.keep, discard: args.discard, by: agent || "agent", why: args.why });
      case "proposal_undo": return this.undo(pid, args.changes);
      default: throw fail("not_found", `Unknown tool: ${name}`);
    }
  }
}

const oneLine = (text) => String(text ?? "").split(/\s+/).filter(Boolean).join(" ").slice(0, 400);
const over = (text, passage) => typeof text === "string" && typeof passage === "string" && !!text && !!passage && (text.includes(passage) || passage.includes(text));

/** What there is now between the words that surrounded a passage; null when it cannot be told. */
function between(text, { prefix = "", suffix = "", quote = "", start = 0 }) {
  const head = prefix.slice(-24); const tail = suffix.slice(0, 24);
  const starts = [];
  if (!prefix) starts.push(0);
  else if (head.trim()) for (let at = text.indexOf(head); at >= 0; at = text.indexOf(head, at + 1)) starts.push(at + head.length);
  for (const from of starts.sort((a, b) => Math.abs(a - start) - Math.abs(b - start))) {
    const end = !suffix ? text.length : tail.trim() ? text.indexOf(tail, from) : -1;
    if (end >= from && end <= from + 3 * quote.length + 200) return text.slice(from, end);
  }
  return null;
}

const brief = (c) => Object.fromEntries(["id", "n", "op", "path", "label", "before", "after", "status"].filter((k) => !gone(c[k])).map((k) => [k, c[k]]));

/** Down: the waiting changes that depend on `start`. Up: the waiting ones it depends on. */
function closure(start, changes, down) {
  const byId = new Map(changes.map((c) => [c.id, c])); const seen = new Set(start.map((c) => c.id)); const todo = [...start]; const out = [];
  while (todo.length) {
    const one = todo.pop();
    for (const c of down ? changes.filter((x) => x.depends_on.includes(one.id)) : one.depends_on.map((d) => byId.get(d)).filter(Boolean)) {
      if (!seen.has(c.id) && WAITS.has(c.status)) { seen.add(c.id); out.push(c); todo.push(c); }
    }
  }
  return out;
}

/** Passages of one text are written together, so that the app keeps one revision and not ten. */
function groups(changes) {
  const out = []; const where = new Map();
  for (const change of changes) {
    const key = `${change.uri}\n${change.path}`;
    if (change.op === "set" && change.anchor && !change.depends_on.length) {
      if (where.has(key)) { where.get(key).push(change); continue; }
      const group = [change]; where.set(key, group); out.push(group);
    } else out.push([change]);
  }
  return out;
}

export const createProposals = (options) => new Proposals(options);

/** The common tools for a Node MCP bridge (`createBridge({ tools: [...TOOLS, ...proposalTools(z)] })`): `{ name, description, schema, annotations }`. */
export function proposalTools(z) {
  const of = (s) => {
    let t;
    if (s.anyOf) t = z.union(s.anyOf.map(of));
    else if (s.enum) t = z.enum(s.enum);
    else if (s.type === "array") { t = z.array(of(s.items ?? {})); if (s.minItems) t = t.min(s.minItems); if (s.maxItems) t = t.max(s.maxItems); }
    else if (s.type === "object") t = s.properties ? z.object(shape(s)) : z.record(z.string(), z.any());
    else t = { string: () => z.string(), integer: () => z.number().int(), boolean: () => z.boolean() }[s.type]?.() ?? z.any();
    return s.description ? t.describe(s.description) : t;
  };
  const shape = (s) => Object.fromEntries(Object.entries(s.properties ?? {}).map(([k, v]) => [k, (s.required ?? []).includes(k) ? of(v) : of(v).optional()]));
  return Object.entries(COMMON_TOOLS).map(([name, t]) => ({ name, description: t.description.replace("{kinds}", "hoard://<app>/<type>/<id>, or the id its own tools give"), schema: z.object(shape(t.inputSchema)),
    annotations: { readOnlyHint: t.readOnly, destructiveHint: false, idempotentHint: t.readOnly, openWorldHint: false } }));
}

/** The browser script (`<hoard-proposal>` and the marks), read from the file beside this one. */
export const proposalsScript = () => fs.readFileSync(new URL("./proposals.js", import.meta.url), "utf8");

const MIME = /^(image\/(png|jpeg|webp|gif|svg\+xml|avif)|audio\/[\w.+-]+|video\/[\w.+-]+|text\/plain)$/;

/** Add the routes of the contract to an Express app (after express.json(), before the SPA) and the web element. */
export function installProposals(app, proposals, { path: base = PATH, script = true } = {}) {
  const one = (v) => String((Array.isArray(v) ? v[0] : v) ?? "");
  const answer = (work) => async (req, res) => {
    res.set("Cache-Control", "no-store");
    try { res.json(await work(req, isObject(req.body) ? req.body : {})); } catch (error) {
      const status = error?.status ?? 500;
      res.status(status).json({ ok: false, error: String(error?.message ?? error), code: error?.code ?? "internal", ...(error?.hint ? { hint: error.hint } : {}), ...(error?.details ?? {}) });
    }
  };
  app.get(base, answer((req) => proposals.list({ uri: one(req.query.uri), status: one(req.query.status), limit: Number(one(req.query.limit)) || 50, check: !!one(req.query.uri) })));
  app.post(base, answer((_req, b) => proposals.open(b.uri, b.request, { title: b.title ?? "", agent: b.agent ?? "", session: b.session ?? "", changes: b.changes })));
  app.get(`${base}/blob/:sha`, (req, res) => {
    let file;
    try { file = proposals.blobPath(req.params.sha); } catch (error) { return res.status(404).json({ ok: false, error: error.message, code: "not_found" }); }
    const mime = one(req.query.mime);
    res.set({ "Cache-Control": "private, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox" });
    return res.type(MIME.test(mime) ? mime : "application/octet-stream").send(fs.readFileSync(file));
  });
  app.get(`${base}/document`, answer((req) => proposals.read(one(req.query.uri), one(req.query.path), { offset: one(req.query.offset), limit: one(req.query.limit), whole: one(req.query.whole) === "1" })));
  app.post(`${base}/document`, answer((_req, b) => proposals.toward(b.uri, b.document, b.request, { title: b.title ?? "", agent: b.agent ?? "" })));
  app.get(`${base}/:pid`, answer((req) => proposals.get(req.params.pid)));
  const act = (verb, work) => app.post(`${base}/:pid/${verb}`, answer((req, b) => work(req.params.pid, b)));
  act("changes", (pid, b) => proposals.add(pid, b.changes));
  act("ready", (pid, b) => proposals.ready(pid, b.summary ?? ""));
  act("decide", (pid, b) => proposals.decide(pid, { keep: b.keep, discard: b.discard, why: b.why }));
  act("why", (pid, b) => proposals.sayWhy(pid, b.why, b.changes));
  act("undo", (pid, b) => proposals.undo(pid, b.changes));
  act("withdraw", (pid) => proposals.withdraw(pid));
  if (script) app.get(SCRIPT_PATH, (_req, res) => { res.set("Cache-Control", "no-cache").type("application/javascript").send(proposalsScript()); });
  return { installed: true, path: base, script: script ? SCRIPT_PATH : null };
}
