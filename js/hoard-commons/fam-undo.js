// fam-undo.js — what each agent changed in a Node app, place by place, so that the person sees it and takes back any part of
// it (docs/commons/undo.md). It writes the same record as hoard_link/fam_undo.py: a line per write in
// <data>/agent_journal.jsonl, with every place before and after. The reckoning of an undo (what clashes, what goes, what an
// undo that was cut left) is done by the Hub over that record; this side reads a thing, writes one place and keeps the line.
//
// An app with proposals has nothing to write: makeAgentRoutes({ ..., proposals }) records and serves the routes. Worth adding:
//   proposals.tools(TOOLS, { rehearse: [...], creates: { deck_create: "deck" } });   // tools that make a whole thing
//   creates: { note_keep: (result) => (result.created ? "note" : "") }               // one that may find it already there: "" wrote nothing, null it is not known
//   await proposals.changes.recording({ tool, agent, session, reason, uris }, async () => { ... });   // a background job

import { AsyncLocalStorage } from "node:async_hooks";
import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import { emit as familyEmit, status as family } from "../hoard-link.js";
import { checkBearer, newUlid, writeFileAtomic } from "./server.js";
import { AFTER, MISSING, diff, joinPath, makeAnchor, placeIn, same, sentences, splice, splitPath, textSteps, walk } from "./fam-proposals.js";
import { locate } from "./proposals.js";

export const PATH = "/api/agent/changes";
export const JOURNAL = "agent_journal.jsonl";
const FOLDER = "agent_changes";                     // the steps of a line that is too long for the journal
const ORDER = "@order";                             // the place of a list's own order: slides/@order
const [MAX_BYTES, KEEP] = [5_000_000, 3];           // of the journal, and how many old files stay
const [MAX_INLINE, MAX_STEPS] = [96 * 1024, 4000];
const MAX_BODY = 64 * 1024 * 1024;
const SPLIT_FROM = 160;
const SLACK_MS = 2000;
const NOTED = new Set(["undo", "undoing", "op"]);   // the lines the Hub may add
const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const plain = (v) => (v === undefined ? undefined : JSON.parse(JSON.stringify(v)));
const fail = (code, message, more = {}) => Object.assign(new Error(message), { code, status: { not_found: 404, conflict: 409 }[code] ?? 400, expose: true }, more);
const idsOf = (items) => (Array.isArray(items) ? items.filter(isObject).map((i) => String(i.id)) : []);

// ------------------------------------------------------------------------------------------------ what a write changed

/** {@link diff} with every move inside one list told as one change, its order. */
function tidy(before, after) {
  const out = []; const seen = new Set();
  for (const step of diff(before, after)) {
    if (step.parts.at(-1) !== AFTER) { out.push(step); continue; }
    const where = step.parts.slice(0, -2); const key = joinPath(where);
    if (seen.has(key)) continue;
    seen.add(key);
    const [old, now] = [walk(before, where), walk(after, where)];
    const names = Object.fromEntries([...old, ...now].map((i) => [String(i.id), String(i.title || i.name || i.text || i.id).slice(0, 60)]));
    out.push({ op: "order", parts: [...where, ORDER], before: idsOf(old), after: idsOf(now), names });
  }
  return out;
}

function passages(old, now) {
  if (!old.trim() || !now.trim() || (old.length < SPLIT_FROM && !old.trim().includes("\n") && sentences(old).length < 2)) return [];
  const found = textSteps(old, now);
  if (!found.length || found.reduce((n, [s, e]) => n + e - s, 0) >= old.length) return [];
  const [text, moved] = splice(old, found.map(([start, end, words]) => [{ start, end }, words]));
  if (text !== now) return [];
  return found.map(([start, end, words], i) => ({ before: old.slice(start, end), after: words, anchor: makeAnchor(old, start, end), back: makeAnchor(now, ...moved[i]) }));
}

/** What turned one reading of a thing into another. A long text gives one step per passage, found from both sides: `anchor` in the
 * old text and `back` in the new one. A key that is not in a step means «nothing there». */
export function stepsBetween(before, after, uri, whole = false) {
  if (before === MISSING || after === MISSING) {
    if (before === after) return [];
    return [{ uri, op: before === MISSING ? "insert" : "delete", path: "", whole: !!whole, ...(before === MISSING ? { after } : { before }) }];
  }
  const out = [];
  for (const step of tidy(before, after)) {
    const base = { uri, op: step.op, path: joinPath(step.parts) };
    if (step.op === "set" && typeof step.before === "string" && typeof step.after === "string") {
      const cut = passages(step.before, step.after);
      if (cut.length) { out.push(...cut.map((p) => ({ ...base, ...p }))); continue; }
    }
    if (step.before !== MISSING) base.before = step.before;
    if (step.after !== MISSING) base.after = step.after;
    for (const key of ["position", "names"]) if (step[key]) base[key] = step[key];
    out.push(base);
  }
  return out;
}

/** `doc` with a step done: how another call's change is kept out of the one being watched. */
function forward(doc, step) {
  const parts = splitPath(step.path);
  if (!parts.length) return step.after;
  if (doc === MISSING) return doc;
  try {
    if (step.op === "order") {
      const where = parts.slice(0, -1); const items = walk(doc, where);
      if (!Array.isArray(items)) return doc;
      const rank = new Map(step.after.map((id, i) => [id, i]));
      return placeIn(doc, where, [...items].sort((a, b) => (rank.get(String(a.id)) ?? 1e9) - (rank.get(String(b.id)) ?? 1e9)));
    }
    if (step.anchor) {
      const text = walk(doc, parts); const spot = typeof text === "string" ? locate(text, step.anchor) : { why: "gone" };
      return spot.why ? doc : placeIn(doc, parts, splice(text, [[spot, step.after ?? ""]])[0]);
    }
    return placeIn(doc, parts, step.after, step.position?.after ?? null);
  } catch { return doc; }
}

// ------------------------------------------------------------------------------------------------ the line

const SECRET_KEY = /password|passwd|passphrase|secret|token|apikey|authorization|cookie|credential|privatekey|bearer|accesskey|signature|sessionkey|^auth$/;
const SECRETS = [[/\bbearer\s+[\w.~+/=-]{8,}/gi, "Bearer ***"], [/\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*/g, "***"], [/\b(?:sk|pk|rk)-[\w-]{12,}/g, "***"], [/\bgh[pousr]_[A-Za-z0-9]{16,}/g, "***"],
  [/\bxox[abprs]-[A-Za-z0-9-]{10,}/g, "***"], [/\bAKIA[0-9A-Z]{16}\b/g, "***"], [/\bhat_[\w-]{16,}/g, "***"], [/(?<=:\/\/)[^\s/@:]+:[^\s/@]+@/g, "***@"],
  [/\b(password|passwd|secret|token|api[_-]?key|authorization)(\s*[=:]\s*)(?!\*\*\*)[^\s,;&"']{3,}/gi, "$1$2***"]];
const masked = (text) => SECRETS.reduce((t, [find, put]) => t.replace(find, put), String(text ?? ""));
function brief(value, depth = 0) {
  if (typeof value === "string") { const t = masked(value); return t.length <= 60 ? t : `${t.slice(0, 57)}…`; }
  if (depth > 8) return "…";
  if (Array.isArray(value)) return [...value.slice(0, 6).map((v) => brief(v, depth + 1)), ...(value.length > 6 ? [`…(+${value.length - 6})`] : [])];
  if (isObject(value)) return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, v && SECRET_KEY.test(k.toLowerCase().replace(/[^a-z0-9]/g, "")) ? "***" : brief(v, depth + 1)]));
  return value;
}
const summary = (args) => { const t = JSON.stringify(brief(args ?? {})) ?? ""; return t.length <= 400 ? t : `${t.slice(0, 399)}…`; };
function namedIds(result) {
  if (!isObject(result)) return [];
  return Object.entries(result).filter(([k]) => /^id$|(_id|Id|_ids)$/.test(k)).flatMap(([k, v]) => (Array.isArray(v) ? v : [v]).filter((x) => typeof x === "string" || typeof x === "number").map((x) => `${k}=${String(x).slice(0, 80)}`)).slice(0, 20);
}
const objectsOf = (args, result) => [...new Set([...Object.entries(isObject(args) ? args : {}).filter(([k, v]) => /_id$|Id$/.test(k) && (typeof v === "string" || typeof v === "number") && v !== "").map(([k, v]) => `${k.replace(/_id$|Id$/, "")}:${v}`),
  ...namedIds(result).filter((x) => /(_id|Id)=/.test(x)).map((x) => x.replace(/(_id|Id)=/, ":"))])].slice(0, 20);
const shown = (v) => { const t = typeof v === "string" ? v : JSON.stringify(v) ?? ""; return t.length <= 400 ? v : `${t.slice(0, 399)}…`; };
const short = (step) => ({ ...Object.fromEntries(["uri", "op", "path", "label", "whole"].filter((k) => k in step).map((k) => [k, step[k]])), cut: true,
  ...Object.fromEntries(["before", "after"].filter((k) => step[k] !== undefined).map((k) => [k, shown(step[k])])) });

const running = new AsyncLocalStorage();            // the watch of the call this code runs for

export class Changes {
  constructor(proposals) { Object.assign(this, { proposals, watches: new Set(), recent: new Map() }); }

  get app() { return this.proposals.app; }
  get dataDir() { return this.proposals.dataDir; }
  get file() { return path.join(this.dataDir, JOURNAL); }

  /** `yes`, `partly` or `no`: whether what a tool does can be taken back, known before it is called. */
  promise(name, annotations = {}) {
    if (this.proposals.rehearse(name)) return "yes";
    return annotations?.openWorldHint || !this.proposals.kinds.size ? "no" : "partly";
  }

  async read(uri) { return this.proposals.look(uri); }

  title(uri, ...docs) {
    try { const { kind, id } = this.proposals.kindOf(uri); const named = kind.title?.(id); if (typeof named === "string" && named) return named.slice(0, 200); } catch { /* it may be gone */ }
    const doc = docs.find((d) => isObject(d) && (d.title || d.name));
    return doc ? String(doc.title || doc.name).slice(0, 200) : "";
  }

  things(name, args, result = null) { try { return this.proposals.touched(name, args ?? {}, result); } catch { return []; } }

  /** An agent read something: the next write of its session that names only a part is probably about it. */
  looked(name, args, session) { if (session) this.remember(session, this.things(name, args)); }

  remember(session, uris) {
    if (!uris.length) return;
    const had = this.recent.get(session) ?? [];
    this.recent.delete(session); this.recent.set(session, [...new Set([...uris, ...had])].slice(0, 4));
    if (this.recent.size > 200) this.recent.delete(this.recent.keys().next().value);
  }

  /** Read the things a write may touch, just before it runs. `session` (or the agent) is who writes. */
  async begin(name, args, { session = "", uris = [] } = {}) {
    if (!this.proposals.kinds.size) return null;
    let near = []; try { near = [...(this.proposals.near?.(name, args ?? {}) ?? [])]; } catch { /* the call goes on */ }
    let wanted = [...new Set([...uris, ...this.things(name, args), ...near])];
    if (!wanted.length && session) wanted = [...(this.recent.get(session) ?? [])];     // it names a part and not the thing: the last ones of this session
    const watch = { docs: new Map(), started: Date.now(), session };
    this.watches.add(watch);
    for (const uri of wanted.slice(0, 12)) { try { watch.docs.set(uri, await this.read(uri)); } catch { /* the write goes on; its line will say it was not seen */ } }
    return watch;
  }

  drop(watch) { this.watches.delete(watch); }

  /** For an app that only knows what a call touches when it writes: `uri` was `doc` until now (null or undefined, not there). */
  was(uri, doc) {
    const watch = running.getStore();
    if (watch && !watch.docs.has(uri)) watch.docs.set(uri, doc === null ? MISSING : plain(doc));
  }

  born(uri, name, started, args, result) {
    const [, , , kind, id] = uri.split("/").map(decodeURIComponent);
    if (this.makes(name, args, result) === kind) return true;
    const made = this.proposals.kinds.get(kind)?.made;
    if (made) { const when = made(id); return when !== null && when !== undefined && Number(when) * 1000 >= started - SLACK_MS; }
    if (typeof this.proposals.creates?.[name] === "function") return false;           // the app looked at the answer: that thing was there
    return /^[0-7][0-9A-HJKMNP-TV-Z]{25}$/i.test(id) && [...id.slice(0, 10).toUpperCase()].reduce((n, c) => n * 32 + "0123456789ABCDEFGHJKMNPQRSTVWXYZ".indexOf(c), 0) >= started - SLACK_MS;
  }

  /** The type of thing a call made, as the app says it ("": the call wrote nothing). */
  makes(name, args, result) { const says = this.proposals.creates?.[name]; return typeof says === "function" ? says(isObject(result) ? result : {}, args ?? {}) ?? null : says ?? null; }

  /** What the write changed, ready for its line. */
  async end(watch, name, args, result, annotations = {}) {
    const out = annotations?.openWorldHint ? { outside: true } : {};
    if (!watch) return { ...out, seen: "none" };
    const steps = []; const titles = {}; let missed = false;
    try {
      for (const uri of new Set([...watch.docs.keys(), ...this.things(name, args, result)])) {
        if (!watch.docs.has(uri) && !this.born(uri, name, watch.started, args, result)) { missed ||= this.makes(name, args, result) !== ""; continue; }
        const old = watch.docs.get(uri); const now = await this.read(uri);
        const found = stepsBetween(old, now, uri, this.proposals.kindOf(uri).kind.whole);
        for (const step of found) step.label = this.proposals.label(uri, step.path, step.op === "delete" || now === MISSING ? old : now);
        if (found.length) { titles[uri] = this.title(uri, now, old); steps.push(...found); }
      }
      for (const other of this.watches) if (other !== watch) for (const s of steps) if (other.docs.has(s.uri)) other.docs.set(s.uri, forward(other.docs.get(s.uri), s));
    } finally { this.drop(watch); }
    if (watch.session) this.remember(watch.session, [...Object.keys(titles), ...[...watch.docs.keys()].filter((u) => !(u in titles))]);
    return { ...out, ...this.packed(steps, MAX_STEPS), titles, seen: this.proposals.rehearse(name) && !missed ? "all" : steps.length ? "part" : "none" };
  }

  /** The steps as a line keeps them; long ones go to a file and the line keeps how they begin. */
  packed(steps, most = 0) {
    if (!steps.length) return {};
    if (most && steps.length > most) return { changes: steps.slice(0, 20).map(short), count: steps.length, lost: true };
    const text = JSON.stringify(steps);
    if (Buffer.byteLength(text) <= MAX_INLINE) return { changes: steps };
    const name = `${newUlid()}.json.gz`;
    fs.mkdirSync(path.join(this.dataDir, FOLDER), { recursive: true });
    writeFileAtomic(path.join(this.dataDir, FOLDER, name), zlib.gzipSync(text, { level: 5 }));
    return { changes: steps.slice(0, 200).map(short), count: steps.length, changes_file: name };
  }

  /** The line of a call that {@link begin} was watching. */
  async note(watch, name, args, result, { agent = "", session = "", reason = "", ok = true, error = "", ms = 0, annotations = {} } = {}) {
    const seen = await this.end(watch, name, args, ok ? result : null, annotations);
    const row = this.append({ kind: "write", tool: name, agent, session, reason: masked(reason).slice(0, 300), ok, args_summary: summary(args), ids: namedIds(result),
      objects: objectsOf(args, result), error: masked(error).slice(0, 300), ms, undoable: false, ...seen });
    const event = { journal_id: row.id, tool: name, ok, agent, session, reason: row.reason.slice(0, 200), undoable: false, objects: row.objects.slice(0, 8) };
    try { (this.proposals.emitFn ?? familyEmit)("agent.write", error ? { ...event, error: row.error.slice(0, 200) } : event); } catch { /* an event never breaks a write */ }
    return row;
  }

  /** Around the moment a background job writes: what changes in `uris` is recorded as that agent's. */
  async recording({ tool, uris, agent = "", session = "", reason = "" }, work) {
    const watch = await this.begin(tool, {}, { uris }); const t0 = Date.now();
    try { return await (watch ? running.run(watch, work) : work()); } finally {
      const seen = await this.end(watch, tool, {}, null).catch(() => ({}));
      if (seen.changes) this.append({ kind: "write", tool, agent, session, reason: masked(reason).slice(0, 300), ok: true, ms: Date.now() - t0, objects: [], undoable: false, ...seen, seen: "all" });
    }
  }

  append(entry) {
    const row = { v: 1, id: newUlid(), ts: Math.round(this.proposals.clock() * 1000) / 1000, app: this.app, ...entry };
    const line = Buffer.from(`${JSON.stringify(row)}\n`);
    fs.mkdirSync(this.dataDir, { recursive: true });
    let size = 0;
    try { size = fs.statSync(this.file).size; } catch { /* the first line */ }
    if (size && size + line.length > MAX_BYTES) this.rotate();
    const fd = fs.openSync(this.file, "a", 0o600);
    try { fs.writeSync(fd, line); } finally { fs.closeSync(fd); }
    return row;
  }

  rotate() {
    const old = (n) => `${this.file}.${n}`;
    fs.rmSync(old(KEEP), { force: true });
    for (let n = KEEP - 1; n > 0; n -= 1) if (fs.existsSync(old(n))) fs.renameSync(old(n), old(n + 1));
    fs.renameSync(this.file, old(1));
    const folder = path.join(this.dataDir, FOLDER);                    // and the files of lines that are no longer kept
    if (!fs.existsSync(folder)) return;
    const kept = [1, 2, 3].map(old).filter((f) => fs.existsSync(f)).map((f) => fs.readFileSync(f, "utf8")).join("\n");
    for (const name of fs.readdirSync(folder)) if (name.endsWith(".json.gz") && !kept.includes(name) && Date.now() - fs.statSync(path.join(folder, name)).mtimeMs > 864e5) fs.rmSync(path.join(folder, name), { force: true });
  }

  /** What an agent's call goes through: `run()`, with its line written afterwards. Recording never fails a call. */
  async around(name, args, { agent = "", session = "", reason = "" }, annotations, run) {
    if (annotations?.readOnlyHint) { this.looked(name, args, session || agent); return run(); }
    const t0 = Date.now(); const given = plain(args); let watch = null; let result; let error = null;
    try { watch = await this.begin(name, given, { session: session || agent }); } catch { /* its line will say it was not seen */ }
    try { result = await (watch ? running.run(watch, run) : run()); } catch (e) { error = e; }
    try {
      await this.note(watch, name, given, plain(result), { agent, session, reason, ok: !error, error: error ? String(error.message ?? error) : "", ms: Date.now() - t0, annotations });
    } catch (e) { this.drop(watch); console.error(`the changes of ${name} could not be recorded:`, e?.message ?? e); }
    if (error) throw error;
    return result;
  }

  // ---- for the Hub

  about() { return { ok: true, app: this.app, reckons: "hub", kinds: Object.fromEntries([...this.proposals.kinds.values()].map((k) => [k.name, { whole: !!k.whole }])) }; }

  async thing(uri) { const doc = await this.read(uri); return { ok: true, found: doc !== MISSING, ...(doc === MISSING ? {} : { document: doc, title: this.title(uri, doc) }) }; }

  /** Write one place; with `check`, only if it still holds `was`, which is what the Hub read. */
  async put({ uri, path: where = "", op = "set", value = MISSING, was = MISSING, check = false, after = null, change = {} }) {
    return this.proposals.run(function* write() {
      const now = walk(yield* this.document(uri), splitPath(where));
      if (check && (!same(now, was) || (now === MISSING) !== (was === MISSING))) throw fail("conflict", "It changed at this very moment.");
      return { ok: true, made: (yield this.put(uri, where, op, value, after, { ...change, op, undo: true })) ?? null };
    }.bind(this.proposals));
  }

  /** Lines about an undo: what it is about to write, what came of it. */
  keep(row) {
    if (!isObject(row) || !NOTED.has(row.kind)) throw fail("invalid_arguments", "Not a line of an undo.");
    const pack = (o) => { const { changes, ...rest } = o; return { ...rest, ...(Array.isArray(changes) ? this.packed(changes) : {}) }; };
    const made = pack(row);
    if (isObject(made.net)) made.net = pack(made.net);
    if (isObject(made.rest?.net)) made.rest = { ...made.rest, net: pack(made.rest.net) };
    return { ok: true, row: this.append(made) };
  }
}

/** The record of an app without proposals: which tool wrote, who and why. There is nothing to take back from it. */
export function journalOnly() {
  const { app, dataDir } = family();
  return app && dataDir ? new Changes({ app, dataDir, kinds: new Map(), clock: () => Date.now() / 1000, rehearse: () => false, touched: () => [] }) : null;
}

/** The routes the Hub uses, with the app's token. Their bodies are read here: they may be longer than what the app lets in. */
export function installChanges(app, changes, { token = () => "" } = {}) {
  const body = async (req) => {
    if (isObject(req.body) && Object.keys(req.body).length) return req.body;
    const parts = []; let size = 0;
    for await (const part of req) { size += part.length; if (size > MAX_BODY) throw fail("too_large", "That is too long.", { status: 413 }); parts.push(part); }
    try { return parts.length ? JSON.parse(Buffer.concat(parts).toString("utf8")) : {}; } catch { throw fail("invalid_arguments", "Not JSON."); }
  };
  const answer = (work) => async (req, res) => {
    res.set("Cache-Control", "no-store");
    if (!checkBearer(req.headers.authorization, token())) return res.status(401).json({ ok: false, error: "Invalid MCP token.", code: "unauthorized" });
    try { return res.json(await work(req)); } catch (error) {
      return res.status(error?.status ?? 500).json({ ok: false, error: String(error?.message ?? error), code: error?.code ?? "internal" });
    }
  };
  app.get(PATH, answer(() => changes.about()));
  app.get(`${PATH}/thing`, answer((req) => changes.thing(String(req.query.uri ?? ""))));
  app.post(`${PATH}/put`, answer(async (req) => changes.put(await body(req))));
  app.post(`${PATH}/note`, answer(async (req) => changes.keep((await body(req)).row)));
}
