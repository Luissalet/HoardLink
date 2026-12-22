// milestones.js — the Node twin of hoard_link/fam_milestones.py: what the person did with an app between two dates, told by
// the app that has it. ESM, no npm dependencies, Node 18+. The contract is docs/commons/milestones.md.
//
//   import { installMilestones, milestone, thread, version, byMonth } from "./hoard-commons/milestones.js";
//   installMilestones(app, { app: "links", milestones: (q) => [            // q.start, q.end (Date), q.about (Set), q.has(when)
//     thread("collection", c.id, c.title, { unit: "links", months: byMonth(readDates(c)), started: c.created_at }),
//     milestone("read", "link", r.id, r.title, { at: r.read_at, note: ["38 minutos", "38 minutes"], rank: 3 }),
//   ] });                                                                    // before installSpa
//
// Only what the person would call theirs; no invented dates; money, health and mail only when q.about has them.

import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { findManifest, iso, mimeOf, readDeclaration, typeOfFile, uriOf } from "./materials.js";

export const VERSION = 1;
export const PATH = "/api/family/milestones";
export const PICTURE_PATH = `${PATH}/picture`;
export const WHAT = ["started", "finished", "made", "arrived", "went", "read", "played", "learned", "published", "resumed", "dropped"];
export const ABOUT = ["money", "health", "mail"];
const STATES = ["open", "finished", "dropped"], MAX_MILESTONES = 600, MAX_THREADS = 80, MAX_QUOTE = 700, MAX_NOTE = 160;
export const UNITS = {
  words: ["palabra", "palabras", "word", "words"], pages: ["página", "páginas", "page", "pages"], hours: ["hora", "horas", "hour", "hours"],
  minutes: ["minuto", "minutos", "minute", "minutes"], days: ["día", "días", "day", "days"], prints: ["impresión", "impresiones", "print", "prints"],
  photos: ["foto", "fotos", "photo", "photos"], recipes: ["receta", "recetas", "recipe", "recipes"], meals: ["plato", "platos", "dish", "dishes"],
  links: ["lectura", "lecturas", "read", "reads"], cards: ["tarjeta", "tarjetas", "card", "cards"], exercises: ["ejercicio", "ejercicios", "exercise", "exercises"],
  sessions: ["sesión", "sesiones", "session", "sessions"], versions: ["versión", "versiones", "version", "versions"],
  commits: ["cambio", "cambios", "change", "changes"], things: ["cosa", "cosas", "thing", "things"],
};

const two = (n) => String(n).padStart(2, "0");
/** A date as the contract writes it: 2026-03-14 when only the day is known, else ISO in UTC. */
export function whenOf(value) {
  if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value.trim())) return Number.isNaN(Date.parse(value.trim())) ? null : value.trim();
  return iso(value) ?? null;
}
/** The day something happened where the person is: "2026-03-14". */
export function dayOf(value) {
  const text = whenOf(value);
  if (!text) return null;
  if (text.length === 10) return text;
  const d = new Date(text);
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
}
/** {"2026-03": 21450} of [when, amount] pairs, or of plain dates (one each). */
export function byMonth(rows) {
  const out = {};
  for (const row of rows) {
    const [when, amount] = Array.isArray(row) ? row : [row, 1];
    const month = dayOf(when)?.slice(0, 7), n = Number(amount);
    if (month && n > 0) out[month] = Math.round(((out[month] ?? 0) + n) * 100) / 100;
  }
  return Object.fromEntries(Object.entries(out).sort(([a], [b]) => a.localeCompare(b)));
}
export function spanOf(first, last, about = []) {
  const a = dayOf(first), b = dayOf(last);
  if (!a || !b || b < a) throw new Error("from and to are dates, in order");
  const [y, m, d] = b.split("-").map(Number), [y0, m0, d0] = a.split("-").map(Number);
  const start = new Date(y0, m0 - 1, d0), end = new Date(y, m - 1, d + 1);
  return { start, end, firstDay: a, lastDay: b, startIso: iso(start), endIso: iso(end), about: new Set(about.filter((x) => ABOUT.includes(x))),
    has: (value) => { const day = dayOf(value); return !!day && a <= day && day <= b; } };
}

/** How something was one day: a short text or a picture file. */
export const version = (at, { text = null, picture = null, uri = null } = {}) => ({ at, text, picture, uri });
/** Something that happened to a thing one day. more: until, of ([kind, id] or address), note ([es, en]), quote, rank (1-5), first, picture, about, type, uri. */
export const milestone = (what, kind, id, title, more = {}) => ({ row: "milestone", what, kind, id, title, ...more });
/** Something that goes on for weeks. more: months (byMonth), unit, started, last, ended, state, total, where ([es, en]), first, latest, picture, about, type, uri. */
export const thread = (kind, id, title, more = {}) => ({ row: "thread", kind, id, title, ...more });

const clean = (v, most) => String(v ?? "").replace(/\s+/g, " ").trim().slice(0, most);
function both(value) {
  const [es, en] = Array.isArray(value) ? value : value && typeof value === "object" ? [value.es, value.en] : [value, value];
  const a = clean(es || en, MAX_NOTE), b = clean(en || es, MAX_NOTE);
  return a ? { es: a, en: b } : null;
}
function unitOf(value) {
  if (Array.isArray(value?.es) && Array.isArray(value?.en)) return { es: value.es.slice(0, 2).map(String), en: value.en.slice(0, 2).map(String) };
  const u = UNITS[value] ?? UNITS.things;
  return { es: [u[0], u[1]], en: [u[2], u[3]] };
}

/** The app's function behind the contract: answer(params) → [status, body], and picture(key) → a file. */
export function provider({ app: appId, milestones, manifest = null }) {
  if (!appId || typeof milestones !== "function") throw new Error("milestones: app and milestones are required");
  const where = manifest ?? findManifest();
  let types = {}, readAt = 0;
  const typeOf = (kind) => {
    const when = where ? fs.statSync(where, { throwIfNoEntry: false })?.mtimeMs ?? 0 : 0;
    if (when && when !== readAt) {
      try { types = Object.fromEntries(readDeclaration(JSON.parse(fs.readFileSync(where, "utf8").replace(/^\uFEFF/, ""))).things.map((t) => [t.kind, t.type])); readAt = when; } catch { /* keep the last good one */ }
    }
    return types[kind];
  };
  const pictures = new Map();
  const picture = (file) => {
    if (!file || !fs.existsSync(String(file))) return null;
    const key = crypto.createHash("sha1").update(path.resolve(String(file))).digest("hex").slice(0, 24);
    pictures.delete(key);
    pictures.set(key, path.resolve(String(file)));
    if (pictures.size > 4000) pictures.delete(pictures.keys().next().value);
    return `${PICTURE_PATH}?k=${key}`;
  };
  const versionRow = (raw) => {
    if (!raw || !whenOf(raw.at)) return null;
    const text = clean(raw.text, MAX_QUOTE) || null, shown = picture(raw.picture);
    return text || shown ? { at: whenOf(raw.at), text, picture: shown, uri: raw.uri || null } : null;
  };
  const rowOf = (raw, span) => {
    if (!raw?.kind || raw.id === undefined || raw.id === null || raw.id === "") return null;
    if (raw.about && !span.about.has(raw.about)) return null;
    const title = clean(raw.title, 300);
    if (!title) return null;
    const out = { uri: raw.uri || uriOf(appId, raw.kind, raw.id), kind: raw.kind, title, type: raw.type || typeOf(raw.kind) || "data", picture: picture(raw.picture), about: raw.about || null };
    if (raw.row === "thread") {
      const months = Object.fromEntries(Object.entries(raw.months ?? {}).filter(([k, v]) => /^\d{4}-\d{2}$/.test(k) && typeof v === "number" && v > 0).sort(([a], [b]) => a.localeCompare(b)));
      const started = whenOf(raw.started), last = whenOf(raw.last), low = span.firstDay.slice(0, 7), high = span.lastDay.slice(0, 7);
      if (!Object.keys(months).some((m) => low <= m && m <= high) && ![started, last, raw.ended].some(span.has)) return null;
      return { ...out, months, unit: unitOf(raw.unit), started, last, ended: whenOf(raw.ended), state: STATES.includes(raw.state) ? raw.state : "open",
        total: raw.total ?? null, where: both(raw.where), first: versionRow(raw.first), latest: versionRow(raw.latest) };
    }
    const at = whenOf(raw.at), until = whenOf(raw.until);
    if (!at || !WHAT.includes(raw.what) || !(span.has(at) || (until && span.has(until)))) return null;
    return { ...out, what: raw.what, at, until, of: Array.isArray(raw.of) ? uriOf(appId, raw.of[0], raw.of[1]) : raw.of || null, note: both(raw.note),
      quote: String(raw.quote ?? "").trim().slice(0, MAX_QUOTE) || null, rank: Math.max(1, Math.min(5, Math.trunc(Number(raw.rank)) || 3)), first: !!raw.first };
  };
  const answer = async (params) => {
    const one = (v) => String((Array.isArray(v) ? v[0] : v) ?? "");
    let span;
    try { span = spanOf(one(params.from), one(params.to), one(params.about).split(",")); } catch (error) { return [400, { ok: false, reason: "bad_dates", error: error.message }]; }
    const threads = [], marks = [];
    for (const raw of (await milestones(span)) ?? []) {
      const row = rowOf(raw, span);
      if (row) (raw.row === "thread" ? threads : marks).push(row);
    }
    const sum = (t) => Object.values(t.months).reduce((a, b) => a + b, 0);
    threads.sort((a, b) => sum(b) - sum(a));
    const kept = [...marks].sort((a, b) => b.rank - a.rank || Number(b.first) - Number(a.first)).slice(0, MAX_MILESTONES).sort((a, b) => a.at.localeCompare(b.at));
    return [200, { ok: true, v: VERSION, app: appId, from: span.firstDay, to: span.lastDay, threads: threads.slice(0, MAX_THREADS), milestones: kept,
      left: marks.length - kept.length + Math.max(0, threads.length - MAX_THREADS) }];
  };
  return { answer, picture: (key) => { const file = pictures.get(String(key ?? "")); return file && fs.existsSync(file) ? file : null; } };
}

/** Adds the route to an Express app; call it before installSpa. */
export function installMilestones(app, { app: appId, milestones, manifest = null, log = console } = {}) {
  const own = provider({ app: appId, milestones, manifest });
  app.get(PATH, async (req, res) => {
    let status, body;
    try { [status, body] = await own.answer(req.query ?? {}); } catch (error) {
      log.error?.(`${PATH} failed:`, error);
      [status, body] = [500, { ok: false, reason: "error", error: String(error?.message ?? error).slice(0, 300) }];
    }
    res.set("Cache-Control", "no-store").status(status).json(body);
  });
  app.get(PICTURE_PATH, (req, res) => {
    const file = own.picture(req.query?.k);
    if (!file) return res.set("Cache-Control", "no-store").status(404).json({ ok: false, reason: "not_found" });
    return res.set("Cache-Control", "private, max-age=60").type(mimeOf(typeOfFile(file))).sendFile(file, { dotfiles: "allow", cacheControl: false });
  });
  return own;
}
