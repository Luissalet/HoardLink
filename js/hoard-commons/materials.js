// materials.js — the Node twin of hoard_link/fam_materials.py: what an app has, takes and gives, so the Hub can work out
// the way between any two apps. ESM, no npm dependencies, Node 18+. The contract is docs/commons/materials.md; the
// vocabulary (family-materials.json, beside this file) is generated from the Python module.
//
//   import { installMaterials, thing, image, text, file, content } from "./hoard-commons/materials.js";
//   installMaterials(app, {                        // before installSpa
//     app: "links",
//     things: (q) => rows(q).map((r) => thing("link", r.id, r.title, { updated: r.updated_at, summary: r.site })),
//     preview: (ref) => [image(coverPath(ref.id)), text(markdown(ref.id), { format: "markdown" })],   // null: not found
//     material: (ref, type) => (type === "link/url" ? url(urlOf(ref.id)) : content(markdown(ref.id))),
//   });
//
//   node server/hoard-commons/materials.js check faustus-plugin.json
//   node server/hoard-commons/materials.js probe http://127.0.0.1:5181 --token data/mcp-token

import { execFile } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const VOCABULARY = JSON.parse(fs.readFileSync(path.join(HERE, "family-materials.json"), "utf8"));
export const VERSION = VOCABULARY.v;
export const THINGS_PATH = "/api/family/things";
export const PREVIEW_PATH = `${THINGS_PATH}/preview`;
export const ASSET_PATH = `${THINGS_PATH}/asset`;
export const MATERIAL_PATH = "/api/family/material";
const MAX_TEXT = 6000, MAX_ROWS = 50, MAX_IMAGES = 24, MAX_PEAKS = 400, MAX_FACTS = 12, MAX_THINGS = 500, DEFAULT_THINGS = 100;
const { types: TYPES, kin: KIN, extensions: EXTENSIONS, mime: MIME, suffix: SUFFIX } = VOCABULARY;

// ---- the vocabulary -------------------------------------------------------------------------------------------------
/** ["mesh", "stl"] of "mesh/stl", ["mesh", ""] of "mesh"; null when it is not in the vocabulary. */
export function splitType(value) {
  const clean = String(value ?? "").trim().toLowerCase();
  const slash = clean.indexOf("/");
  const kind = slash < 0 ? clean : clean.slice(0, slash);
  const fmt = slash < 0 ? "" : clean.slice(slash + 1);
  if (!Object.hasOwn(TYPES, kind) || !/^([a-z0-9][a-z0-9+._-]{0,30}|)$/.test(fmt)) return null;
  return [kind, { jpg: "jpeg", stp: "step" }[fmt] ?? fmt];
}
export const isType = (value) => splitType(value) !== null;
const same = (have, want) => {
  const a = splitType(have), b = splitType(want);
  return !!a && !!b && a[0] === b[0] && (!b[1] || a[1] === b[1]);
};
/** Whether a material `have` can go where `want` is asked, as it is or by kinship. */
export function fits(have, want) {
  if (same(have, want)) return true;
  const ways = [...(KIN[have] ?? []), ...(/\/(?!zip$)/.test(String(have)) ? KIN[String(have).split("/")[0]] ?? [] : [])];   // a folder of code is not a text
  return ways.some((w) => same(w, want));
}
export const typeOfFile = (name) => EXTENSIONS[path.extname(String(name)).toLowerCase().slice(1)] ?? "data";
export const mimeOf = (type) => MIME[splitType(type)?.[1] ?? ""] ?? "application/octet-stream";
export const suffixOf = (type) => { const fmt = splitType(type)?.[1] ?? ""; return SUFFIX[fmt] ?? (fmt || "bin"); };

// ---- the manifest ---------------------------------------------------------------------------------------------------
const CONTENT_MARKS = ["path", "text", "url", "json"];
const MARKS = new Set([...CONTENT_MARKS, "uri", "origin", "source", "source_url", "author", "license", "id", "revision", "title", "name", "type", "format", "into", "project", "lang", "folder", "job"]);
/** The names of the marks anywhere in `value`. */
export function marksIn(value) {
  if (typeof value === "string") {
    const whole = /^\$([a-z_]+)(\?)?$/.exec(value);
    return new Set(whole ? [whole[1]] : [...value.matchAll(/\$\{([a-z_]+)\}/g)].map((m) => m[1]));
  }
  if (value && typeof value === "object") return new Set(Object.values(value).flatMap((v) => [...marksIn(v)]));
  return new Set();
}
const both = (v) => (v && typeof v === "object" && ["es", "en"].every((k) => typeof v[k] === "string" && v[k].trim()) ? { es: v.es.trim(), en: v.en.trim() } : null);
const list = (v) => (Array.isArray(v) ? v : v === undefined || v === null ? [] : [v]);
const PLACES = ["path", "text", "url", "json", "uri", "id"];

/** x-family.materials checked: { declared, things, accepts, delivers, errors, warnings } (the Python one is the reference). */
export function readDeclaration(manifest) {
  const family = manifest?.["x-family"] ?? manifest?.x_family ?? manifest ?? {};
  const raw = family.materials;
  const out = { declared: !!raw && typeof raw === "object", things: [], accepts: [], delivers: [], errors: [], warnings: [] };
  if (raw === undefined || raw === null) return out;
  if (typeof raw !== "object" || Array.isArray(raw)) { out.errors.push("materials: an object {v, things, accepts, delivers}"); return out; }
  const kinds = new Map();
  list(raw.things).forEach((row, i) => {
    const at = `things[${i}]${row?.kind ? ` (${row.kind})` : ""}`;
    if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(String(row?.kind ?? ""))) return out.errors.push(`${at}: kind is required (as in hoard://<app>/<kind>/<id>)`);
    if (!isType(row.type)) return out.errors.push(`${at}: type ${JSON.stringify(row.type)} is not in the vocabulary`);
    if (!both(row.label)) return out.errors.push(`${at}: label needs es and en`);
    const bad = list(row.formats).filter((f) => !isType(f) || !String(f).includes("/"));
    if (bad.length) return out.errors.push(`${at}: formats ${bad} must be type/format`);
    if (kinds.has(row.kind)) return out.errors.push(`${at}: declared twice`);
    kinds.set(row.kind, { kind: row.kind, type: splitType(row.type).filter(Boolean).join("/"), label: both(row.label), formats: list(row.formats).map((f) => splitType(f).join("/")) });
  });
  out.things = [...kinds.values()];
  for (const side of ["accepts", "delivers"]) {
    list(raw[side]).forEach((row, i) => {
      const at = `${side}[${i}]${row?.tool ? ` (${row.tool})` : ""}`;
      const bad = [];
      const marks = marksIn(row?.args ?? {});
      if (!row?.tool) bad.push("tool is required");
      if (side === "accepts") {
        for (const t of list(row?.type)) if (!isType(t)) bad.push(`type ${JSON.stringify(t)} is not in the vocabulary`);
        if (!list(row?.type).length && !list(row?.kinds).length) bad.push("type (or kinds) is required");
        if (![...CONTENT_MARKS, "uri", "origin", ...(list(row?.kinds).length ? ["id"] : [])].some((m) => marks.has(m))) bad.push("args: the material goes in no argument ($path, $text, $url, $json, $uri or $origin)");
      } else {
        for (const k of list(row?.kind)) if (!kinds.has(k)) bad.push(`kind ${JSON.stringify(k)} is not one of things`);
        if (!list(row?.kind).length) bad.push("kind is required");
        if (!["id", "uri", "origin"].some((m) => marks.has(m))) bad.push("args: the thing goes in no argument ($id, $uri or $origin)");
      }
      const unknown = [...marks].filter((m) => !MARKS.has(m));
      if (unknown.length) bad.push(`args: unknown marks ${unknown.map((m) => `$${m}`)}`);
      if (row?.into !== undefined && row.into !== null) {
        if (!kinds.has(row.into)) bad.push(`into ${JSON.stringify(row.into)} is not one of things`);
        if (!marks.has("into")) bad.push("args: $into is missing");
      } else if (marks.has("into")) bad.push("args: $into needs into");
      if (row?.gives === undefined && !row?.into) bad.push("gives is required");
      for (const g of list(row?.gives)) {
        const places = PLACES.filter((p) => g?.[p]);
        if (g?.kind) {
          if (!kinds.has(g.kind)) bad.push(`gives: kind ${JSON.stringify(g.kind)} is not one of things`);
          else if (!places.includes("id") && !places.includes("uri")) bad.push("gives: a thing needs id or uri (where they are in the answer)");
          else if (list(g.formats).some((f) => !isType(f) || !String(f).includes("/"))) bad.push("gives: formats is a list of type/format");
        } else if (g?.type) {
          if (!isType(g.type) || !String(g.type).includes("/")) bad.push(`gives: type ${JSON.stringify(g.type)} must be type/format`);
          else if (!CONTENT_MARKS.some((p) => places.includes(p))) bad.push("gives: a material needs path, text, url or json (where it is in the answer)");
        } else bad.push("gives: kind or type is required");
      }
      if (!both(row?.does)) bad.push("does needs es and en");
      if (!VOCABULARY.times.includes(row?.time ?? "seconds")) bad.push(`time must be one of ${VOCABULARY.times.join(", ")}`);
      if (!VOCABULARY.qualities.includes(row?.quality ?? "exact")) bad.push(`quality must be one of ${VOCABULARY.qualities.join(", ")}`);
      if (list(row?.needs).some((n) => !VOCABULARY.needs.includes(n))) bad.push(`needs can hold ${VOCABULARY.needs.join(", ")}`);
      for (const a of list(row?.asks)) if (!a?.arg || !both(a.label)) bad.push("asks: [{arg, label: {es, en}, required}]");
      if (row?.wait && !(row.wait.job && row.wait.tool && row.wait.state && row.wait.done && row.wait.args)) bad.push("wait: {job, tool, args, state, done, failed?, every_s?}");
      if (bad.length) out.errors.push(...bad.map((b) => `${at}: ${b}`));
      else out[side].push({ ...row, side, asks: list(row.asks), id: row.id || row.tool });
    });
  }
  return out;
}

/** A declaration against the app's live catalogue. */
export function checkTools(declaration, tools) {
  const byName = new Map(tools.map((t) => [t?.name, t]));
  const bad = [];
  for (const entry of [...declaration.accepts, ...declaration.delivers]) {
    for (const [name, args] of [[entry.tool, entry.args ?? {}], ...(entry.wait ? [[entry.wait.tool, entry.wait.args]] : [])]) {
      const tool = byName.get(name);
      if (!tool) { bad.push(`${entry.side} ${entry.id}: the app has no tool ${name}`); continue; }
      const props = tool.inputSchema?.properties ?? {};
      const asked = name === entry.tool ? entry.asks.map((a) => a.arg.split(".")[0]) : [];
      for (const key of [...Object.keys(args), ...asked]) if (Object.keys(props).length && !(key in props)) bad.push(`${entry.side} ${entry.id}: ${name} takes no argument ${key}`);
      for (const key of tool.inputSchema?.required ?? []) {
        if (!(key in args) && !asked.includes(key) && !["reason", "request_id", "flow_id", "v"].includes(key)) bad.push(`${entry.side} ${entry.id}: ${name} needs ${key} and nothing fills it`);
      }
    }
  }
  return bad;
}

// ---- what the app's functions return ----------------------------------------------------------------------------------
export const uriOf = (app, kind, id) => `hoard://${[app, kind, String(id)].map((p) => encodeURIComponent(p)).join("/")}`;
/** { app, kind, id, locator, uri } of a family address, or null. */
export function parseUri(uri) {
  const m = /^hoard:\/\/([^/?#\s]+)\/([^/?#\s]+)\/([^?#\s]+)(?:#(.*))?$/.exec(String(uri ?? "").trim());
  if (!m) return null;
  try {
    const [app, kind, id] = [m[1], m[2], m[3]].map(decodeURIComponent);
    return { app, kind, id, locator: m[4] ? decodeURIComponent(m[4]) : null, uri: String(uri).trim().split("#")[0] };
  } catch { return null; }
}
/** Whether two addresses name the same thing, however their id is written (its bars encoded or plain). */
export function sameThing(a, b) {
  const one = parseUri(a), two = parseUri(b);
  return !!one && !!two && one.app === two.app && one.kind === two.kind && one.id === two.id;
}
/** Any date an app keeps, as ISO in UTC; a date with no zone is read as UTC, as SQLite writes it. */
export function iso(value) {
  if (value === undefined || value === null || value === "" || value === 0) return null;
  let when;
  if (value instanceof Date) when = value;
  else if (typeof value === "number" || /^\d{9,16}(\.\d+)?$/.test(String(value).trim())) when = new Date(Number(value) > 1e11 ? Number(value) : Number(value) * 1000);
  else {
    const clean = String(value).trim().replace(" ", "T");
    when = new Date(/([zZ]|[+-]\d\d:?\d\d)$/.test(clean) || /^\d{4}-\d\d-\d\d$/.test(clean) ? clean : `${clean}Z`);
  }
  return Number.isNaN(when.getTime()) ? null : when.toISOString().replace(/\.\d+Z$/, "Z");
}
/** One row of `things`: `more` can hold updated, created, touched (when somebody last did something with it, for an app that rewrites its things by itself), revision, summary, project ({ uri, title }), type, uri. */
export const thing = (kind, id, title, more = {}) => ({ ...more, kind, id: String(id), title });
const src = (source) => (source && typeof source === "object" ? source : /^(https?:\/\/|\/api\/|data:)/.test(String(source)) ? { src: String(source) } : { file: path.resolve(String(source)) });
export const image = (source, alt = "", { width, height } = {}) => ({ as: "image", ...src(source), alt: String(alt ?? ""), ...(width && height ? { width, height } : {}) });
/** What a cut block leaves out, kept out of sight beside it for whoever asks for it whole (`?full=1`, to compare it). */
const WHOLE = Symbol.for("hoard.whole");
const withRest = (block, rest) => (rest ? Object.defineProperty(block, WHOLE, { value: rest, enumerable: false }) : block);
const uncut = (block) => (block[WHOLE] ? { ...block, ...block[WHOLE], ...("truncated" in block ? { truncated: false } : {}) } : block);
export const text = (value, { format = "plain" } = {}) => { const body = String(value ?? ""), long = body.length > MAX_TEXT; return withRest({ as: "text", text: body.slice(0, MAX_TEXT), format: format === "markdown" ? "markdown" : "plain", truncated: long }, long && { text: body.slice(0, 2e6) }); };
export const code = (value, language = "") => { const body = String(value ?? ""), long = body.length > MAX_TEXT; return withRest({ as: "code", text: body.slice(0, MAX_TEXT), language, truncated: long }, long && { text: body.slice(0, 2e6) }); };
export function gallery(images, { total } = {}) {
  const rows = images.filter(Boolean).map((i) => (typeof i === "object" ? i : image(i))).map(({ as, ...rest }) => rest);
  return withRest({ as: "gallery", images: rows.slice(0, MAX_IMAGES), total: total ?? rows.length }, rows.length > MAX_IMAGES && { images: rows.slice(0, 2000) });
}
const cell = (v) => (v === null || v === undefined ? null : typeof v === "number" || typeof v === "boolean" ? v : String(v).slice(0, 300));
export const table = (columns, rows, { total } = {}) => withRest({ as: "table", columns: columns.map(String), rows: rows.slice(0, MAX_ROWS).map((r) => r.map(cell)), total: total ?? rows.length },
  rows.length > MAX_ROWS && { rows: rows.slice(0, 20000).map((r) => r.map(cell)) });
/** Sound: the waveform and the length are worked out from a local file when they are not given (may return a promise). */
export function audio(source, { seconds, peaks } = {}) {
  const block = { as: "audio", ...src(source) };
  const done = (s, p) => ({ ...block, seconds: s ? Math.round(s * 100) / 100 : null, peaks: (p ?? []).slice(0, MAX_PEAKS).map((v) => Math.round(Math.max(0, Math.min(1, v)) * 1000) / 1000) });
  if (!block.file || (seconds !== undefined && peaks !== undefined)) return done(seconds, peaks);
  return waveform(block.file).then(([s, p]) => done(seconds ?? s, peaks ?? p));
}
export const video = (source, { poster, seconds } = {}) => ({ as: "video", ...src(source), seconds: seconds ?? null, ...(poster ? { poster: src(poster) } : {}) });
export function mesh(source, { sizeMm, image: photo } = {}) {
  const block = { as: "mesh", ...src(source) };
  const name = block.file ?? block.src;
  block.format = /\.stl/i.test(name) ? "stl" : path.extname(name).slice(1).toLowerCase() || "glb";
  const size = sizeMm ?? (block.file && block.format === "stl" ? stlSize(block.file) : null);
  if (size) block.size_mm = size.slice(0, 3).map((v) => Math.round(v * 100) / 100);
  if (photo) block.image = src(photo);
  return block;
}
export const document = (source, { pages, image: photo } = {}) => ({ as: "document", ...src(source), pages: pages ?? null, ...(photo ? { image: src(photo) } : {}) });
export const colors = (items) => ({ as: "colors", items: (Array.isArray(items) ? items.map((i) => (typeof i === "string" ? { name: "", value: i } : i)) : Object.entries(items).map(([name, value]) => ({ name, value }))).filter((i) => i.value).slice(0, 48) });
/** [[label, value]]; a label is { es, en } or a pair ["Importe", "Amount"]. */
export const facts = (items) => ({ as: "facts", items: items.map((i) => (Array.isArray(i) ? i : [i.label, i.value])).filter(([, v]) => v !== null && v !== undefined && v !== "").slice(0, MAX_FACTS)
  .map(([label, value]) => ({ label: Array.isArray(label) ? { es: label[0], en: label[1] } : typeof label === "object" ? label : { es: String(label), en: String(label) }, value: String(value).slice(0, 300) })) });
export const link = (href, title = "", { site, image: photo } = {}) => ({ as: "link", url: String(href), title: String(title || href), ...(site ? { site } : {}), ...(photo ? { image: src(photo) } : {}) });
export const place = (lat, lon, label = "", { image: photo } = {}) => ({ as: "place", lat: Number(lat), lon: Number(lon), label, ...(photo ? { image: src(photo) } : {}) });

export const file = (name, type = null, more = {}) => ({ name: path.basename(String(name)), ...more, path: path.resolve(String(name)), type });
export const content = (value, type = null, more = {}) => ({ ...more, text: String(value ?? ""), type });
export const url = (value, more = {}) => ({ ...more, url: String(value), type: "link/url" });
export const data = (value, type = null, more = {}) => ({ ...more, json: value, type });

const looked = new Map();
function once(name, full, work) {
  const info = fs.statSync(full, { throwIfNoEntry: false });
  if (!info) return null;
  const key = `${name}|${full}|${info.mtimeMs}|${info.size}`;
  if (!looked.has(key)) {
    let got = null;
    try { got = work(info); } catch { got = null; }
    looked.set(key, got);
    if (looked.size > 256) looked.delete(looked.keys().next().value);
  }
  return looked.get(key);
}
function peaksOf(samples, most = 240) {
  const buckets = Math.min(most, samples.length), out = [];
  for (let b = 0; b < buckets; b++) {
    const start = Math.floor((b * samples.length) / buckets), end = Math.floor(((b + 1) * samples.length) / buckets);
    let top = 0;
    for (let i = start, step = Math.max(1, Math.floor((end - start) / 400)); i < end; i += step) top = Math.max(top, Math.abs(samples[i]));
    out.push(top);
  }
  const highest = Math.max(...out, 0) || 1;
  return out.map((v) => v / highest);
}
/** [seconds, peaks] of a sound file: WAV by itself, anything else through ffmpeg when it is installed. */
export async function waveform(full) {
  const got = once("wave", full, (info) => {
    if (info.size < 200e6) {
      const buf = fs.readFileSync(full);
      if (buf.toString("latin1", 0, 4) === "RIFF" && buf.toString("latin1", 8, 12) === "WAVE") {
        let at = 12, fmt = null;
        while (at + 8 <= buf.length) {
          const id = buf.toString("latin1", at, at + 4), size = buf.readUInt32LE(at + 4);
          if (id === "fmt ") fmt = { channels: buf.readUInt16LE(at + 10), rate: buf.readUInt32LE(at + 12), bits: buf.readUInt16LE(at + 22) };
          if (id === "data" && fmt?.bits === 16) {
            const frames = Math.floor(Math.min(size, buf.length - at - 8) / (2 * fmt.channels));
            const samples = new Int16Array(Math.min(frames, 4e6));
            const step = Math.max(1, frames / samples.length);
            for (let i = 0; i < samples.length; i++) samples[i] = buf.readInt16LE(at + 8 + Math.floor(i * step) * 2 * fmt.channels);
            return Promise.resolve([frames / fmt.rate, peaksOf(samples)]);
          }
          at += 8 + size + (size % 2);
        }
      }
    }
    return new Promise((resolve) => {
      execFile(process.env.FFMPEG_PATH || "ffmpeg", ["-v", "error", "-i", full, "-ac", "1", "-ar", "2000", "-f", "s16le", "-"],
        { encoding: "buffer", maxBuffer: 256e6, timeout: 30000, windowsHide: true }, (error, out) => {
          if (error || !out?.length) return resolve([null, []]);
          const samples = new Int16Array(Math.floor(out.length / 2)).map((_, i) => out.readInt16LE(i * 2));
          resolve([samples.length / 2000, peaksOf(samples)]);
        });
    });
  });
  return (await got) ?? [null, []];
}
/** [x, y, z] of a binary STL in its own units, or null. */
export function stlSize(full) {
  return once("stl", full, (info) => {
    if (info.size > 200e6) return null;
    const buf = fs.readFileSync(full);
    const count = buf.length >= 84 ? buf.readUInt32LE(80) : 0;
    if (!count || buf.length !== 84 + count * 50) return null;
    const low = [Infinity, Infinity, Infinity], high = [-Infinity, -Infinity, -Infinity];
    for (let i = 0; i < count; i++) for (let v = 0; v < 9; v++) {
      const n = buf.readFloatLE(84 + i * 50 + 12 + v * 4), axis = v % 3;
      if (n < low[axis]) low[axis] = n;
      if (n > high[axis]) high[axis] = n;
    }
    return high.map((h, a) => h - low[a]);
  });
}

// ---- the routes -------------------------------------------------------------------------------------------------------
const fold = (v) => String(v ?? "").normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
const hash = (v) => crypto.createHash("sha1").update(v).digest("hex").slice(0, 16);
/** The app's faustus-plugin.json: the nearest one above this (vendored) copy, or above `start`. */
export function findManifest(start = globalThis[Symbol.for("hoard.installed")] || HERE) {        // the app, also when the Hub hosts it
  for (let dir = path.resolve(start), i = 0; i < 7; i++, dir = path.dirname(dir)) {
    const candidate = path.join(dir, "faustus-plugin.json");
    if (fs.existsSync(candidate)) return candidate;
  }
  return null;
}
export function rawBytes(m) {
  if (m.text !== undefined) return Buffer.from(m.text, "utf8");
  if (m.url !== undefined) return Buffer.from(m.url, "utf8");
  return Buffer.from(JSON.stringify(m.json ?? null), "utf8");
}

/** Adds the four routes of the contract to an Express app; call it before installSpa. The functions may be async. */
export function installMaterials(app, { app: appId, things, preview = null, material = null, manifest = null, past = null, log = console } = {}) {
  if (!appId || typeof things !== "function") throw new Error("installMaterials(app, { app, things, preview, material }): app and things are required");
  const where = manifest ?? findManifest();
  let known = new Map(), readAt = 0;
  const kinds = () => {
    const when = where ? fs.statSync(where, { throwIfNoEntry: false })?.mtimeMs ?? 0 : 0;
    if (when && when !== readAt) {
      try { known = new Map(readDeclaration(JSON.parse(fs.readFileSync(where, "utf8").replace(/^\uFEFF/, ""))).things.map((t) => [t.kind, t])); readAt = when; } catch { /* keep the last good one */ }
    }
    return known;
  };
  const row = (raw) => {
    if (!raw?.kind || raw.id === undefined || raw.id === null || raw.id === "") return null;
    const decl = kinds().get(raw.kind) ?? {};
    const title = String(raw.title ?? "").replace(/\s+/g, " ").trim().slice(0, 300);
    const { id, file: _file, ...rest } = raw;
    return { ...rest, uri: raw.uri ?? uriOf(appId, raw.kind, id), type: raw.type ?? decl.type ?? "data", title: title || String(id), updated: iso(raw.updated) ?? iso(raw.created),
      created: iso(raw.created), ...(raw.touched ? { touched: iso(raw.touched) } : {}), revision: raw.revision ? String(raw.revision) : `r-${hash(`${raw.updated}|${title}`)}`, summary: String(raw.summary ?? "").replace(/\s+/g, " ").trim().slice(0, 160),
      project: typeof raw.project === "string" ? { uri: raw.project, title: "" } : raw.project ?? null, formats: raw.formats ? list(raw.formats).filter(isType) : decl.formats ?? [] };
  };
  const rows = async (q) => [...((await things({ text: "", since: null, limit: DEFAULT_THINGS, kinds: null, id: null, wants: (k) => !q.kinds || q.kinds.includes(k), ...q })) ?? [])].map(row).filter(Boolean);
  const one = async (ref) => (await rows({ limit: MAX_THINGS, kinds: [ref.kind], id: ref.id })).find((r) => sameThing(r.uri, ref.uri)) ?? null;
  const assets = new Map();
  const served = (node, uri, at) => {
    if (Array.isArray(node)) return node.map((v, i) => served(v, uri, `${at}.${i}`));
    if (!node || typeof node !== "object") return node;
    const out = {};
    for (const [key, value] of Object.entries(node)) {
      if (key === "file") {
        assets.delete(`${uri} ${at}`);
        assets.set(`${uri} ${at}`, value);
        if (assets.size > 4000) assets.delete(assets.keys().next().value);
        out.src = `${ASSET_PATH}?uri=${encodeURIComponent(uri)}&n=${encodeURIComponent(at)}`;
      } else if ((key === "poster" || key === "image") && value && typeof value === "object") out[key] = served(value, uri, `${at}.${key}`).src;
      else out[key] = key === "images" ? served(value, uri, at) : value;
    }
    return out;
  };
  const ownRef = (uri) => { const ref = parseUri(uri); return ref && ref.app === appId ? ref : null; };
  /** What a thing looks like; with `revision` or `at`, what it looked like then, if the app keeps it (`past(ref, {revision, at})`). */
  const view = async (ref, { revision = "", at = "", full = false } = {}) => {
    if (revision && !at && (await one(ref))?.revision === revision) revision = "";      // the one of now
    const old = revision || at;
    const got = old ? (past ? await past(ref, { revision, at }) : null) : preview ? await preview(ref) : null;
    if (!got) return null;
    const mark = !old ? "" : revision ? `r~${revision}!` : `a~${at}!`;                     // its files have their own addresses: today's are others
    const blocks = await Promise.all(Array.isArray(got) ? got : got.blocks ?? [got]);
    const info = (await one(ref)) ?? {}, uri = info.uri ?? ref.uri;
    return { ok: true, v: VERSION, uri, title: got.title ?? info.title ?? ref.id, type: info.type ?? kinds().get(ref.kind)?.type ?? "data",
      ...(old ? { revision: String(got.revision ?? revision), summary: String(got.summary ?? ""), updated: iso(got.updated), asked: old } : { revision: info.revision ?? null, summary: info.summary ?? "", updated: info.updated ?? null }),
      blocks: blocks.filter((b) => b && VOCABULARY.blocks.includes(b.as)).map((b, i) => served(full ? uncut(b) : b, uri, `${mark}${i}`)) };
  };
  const first = (v) => String((Array.isArray(v) ? v[0] : v) ?? "");
  const send = (res, status, body) => res.set("Cache-Control", "no-store").status(status).json(body);
  const guarded = (fn) => async (req, res) => {
    try { await fn(req, res); } catch (error) {
      log.error?.(`${req.path} failed:`, error);
      if (!res.headersSent) send(res, 500, { ok: false, reason: "error", error: String(error?.message ?? error).slice(0, 300) });
    }
  };

  app.get(THINGS_PATH, guarded(async (req, res) => {
    const q = req.query ?? {}, head = { ok: true, v: VERSION, app: appId };
    if (q.uri) {
      const ref = ownRef(first(q.uri));
      if (!ref) return send(res, 400, { ok: false, reason: "bad_uri" });
      const found = await one(ref);
      return found ? send(res, 200, { ...head, things: [found], more: false }) : send(res, 404, { ok: false, reason: "not_found" });
    }
    const limit = Math.max(1, Math.min(first(q.all) === "1" ? 20000 : MAX_THINGS, Number.parseInt(first(q.limit), 10) || DEFAULT_THINGS));
    const since = iso(first(q.since));
    let wanted = first(q.kind).split(",").filter(Boolean);
    wanted = wanted.length ? wanted : null;
    const asked = first(q.type).split(",").filter(isType);
    const words = fold(first(q.q)).split(/\s+/).filter(Boolean);
    const ask = (some, most) => rows({ text: first(q.q).trim().slice(0, 200), since: since ? new Date(since) : null, limit: most, kinds: some });
    let found = [];
    if (asked.length) {                                                                    // a row may say another type than its kind: those are looked at too
      const named = [...kinds().values()].filter((k) => !wanted || wanted.includes(k.kind)), fit = (type) => asked.some((t) => same(type, t));
      const [yes, no] = [named.filter((k) => fit(k.type)), named.filter((k) => !fit(k.type))].map((some) => some.map((k) => k.kind));
      if (yes.length) found.push(...await ask(yes, limit + 1));
      if (no.length) found.push(...await ask(no, MAX_THINGS));
      found = found.filter((r) => fit(r.type));
    } else found = await ask(wanted, limit + 1);
    found = found.filter((r) => (!wanted || wanted.includes(r.kind)) && (!since || (r.updated ?? "") >= since)
      && (!words.length || r.matched || words.every((w) => fold(`${r.title} ${r.summary}`).includes(w))));
    found.sort((a, b) => String(b.updated ?? "").localeCompare(String(a.updated ?? "")));
    return send(res, 200, { ...head, things: found.slice(0, limit), more: found.length > limit });
  }));
  app.get(PREVIEW_PATH, guarded(async (req, res) => {
    const ref = ownRef(first(req.query?.uri));
    if (!ref) return send(res, 400, { ok: false, reason: "bad_uri" });
    const want = { revision: first(req.query?.revision), at: first(req.query?.at), full: first(req.query?.full) === "1" };
    const body = await view(ref, want);
    return body ? send(res, 200, body) : send(res, 404, { ok: false, reason: want.revision || want.at ? "no_version" : "not_found" });
  }));
  app.get(ASSET_PATH, guarded(async (req, res) => {
    const ref = ownRef(first(req.query?.uri));
    if (!ref) return send(res, 400, { ok: false, reason: "bad_uri" });
    const key = `${ref.uri} ${first(req.query?.n) || "0"}`;
    const [, kind, old] = /^([ra])~(.*)!/.exec(first(req.query?.n)) ?? [];                // a file of an earlier version
    if (!assets.has(key) || !fs.existsSync(assets.get(key))) await view(ref, kind === "r" ? { revision: old } : kind ? { at: old } : {});
    const full = assets.get(key);
    if (!full || !fs.existsSync(full)) return send(res, 404, { ok: false, reason: "not_found" });
    return res.set("Cache-Control", "private, max-age=60").type(mimeOf(typeOfFile(full))).sendFile(full, { dotfiles: "allow", cacheControl: false });
  }));
  app.get(MATERIAL_PATH, guarded(async (req, res) => {
    const ref = ownRef(first(req.query?.uri));
    if (!ref) return send(res, 400, { ok: false, reason: "bad_uri" });
    const info = await one(ref);                                                           // what this very thing comes in, when its row says it
    const formats = info?.formats ?? kinds().get(ref.kind)?.formats ?? [], wanted = first(req.query?.type), asked = wanted.split(",").filter(isType);
    if (wanted && !asked.length) return send(res, 400, { ok: false, reason: "bad_type", formats });
    const pick = (test) => { for (const t of asked) for (const f of formats) if (test(f, t)) return f; return null; };
    const chosen = asked.length ? pick(same) ?? pick(fits) : formats[0];
    if (!chosen) return send(res, 406, { ok: false, reason: "no_format", formats });
    let got = material ? await material(ref, chosen) : null;
    if (got === null || got === undefined || got === false) return send(res, 404, { ok: false, reason: "not_found" });
    if (typeof got === "string") got = chosen === "link/url" ? url(got) : content(got);
    const type = got.type ?? chosen, title = got.title ?? info?.title ?? ref.id;
    const body = { ok: true, v: VERSION, uri: ref.uri, revision: got.revision ?? info?.revision ?? null, type, title,
      name: got.name ?? `${title.replace(/[<>:|?*/\\"\u0000-\u001f]+/g, " ").trim().slice(0, 120) || "material"}.${suffixOf(type)}`,
      src: `${MATERIAL_PATH}?uri=${encodeURIComponent(ref.uri)}&type=${encodeURIComponent(chosen)}&raw=1` };
    if (got.path) {
      if (!fs.existsSync(got.path)) return send(res, 404, { ok: false, reason: "not_found", error: "the exported file is not there" });
      Object.assign(body, { path: got.path, bytes: fs.statSync(got.path).size });
    } else {
      for (const k of ["text", "url", "json"]) if (got[k] !== undefined && got[k] !== null) body[k] = got[k];
      body.bytes = rawBytes(body).length;
    }
    if (!["1", "true"].includes(first(req.query?.raw))) return send(res, 200, body);
    res.set({ "Cache-Control": "no-store", "X-Material-Type": type, "X-Material-Revision": encodeURIComponent(body.revision ?? ""),
      "Content-Disposition": `attachment; filename*=UTF-8''${encodeURIComponent(body.name)}` }).type(mimeOf(type));
    return got.path ? res.sendFile(got.path, { dotfiles: "allow", cacheControl: false }) : res.send(rawBytes(body));
  }));
  return { installed: true, app: appId, manifest: where };
}

// ---- the checker --------------------------------------------------------------------------------------------------------
export async function probe(base, token, declaration, say = console.log) {
  const bad = [], root = base.replace(/\/+$/, "");
  const ask = async (where) => {
    const started = performance.now();
    const res = await fetch(root + where, { headers: { accept: "application/json", ...(token ? { authorization: `Bearer ${token}` } : {}) } });
    const buf = Buffer.from(await res.arrayBuffer());
    let body = null;
    try { body = JSON.parse(buf.toString("utf8")); } catch { body = null; }
    return { status: res.status, body, bytes: buf.length, ms: Math.round(performance.now() - started) };
  };
  if (declaration) {
    const got = await ask("/api/agent/tools"), tools = got.body?.tools ?? got.body;
    bad.push(...(Array.isArray(tools) ? checkTools(declaration, tools) : [`/api/agent/tools answered ${got.status}`]));
  }
  const all = await ask(`${THINGS_PATH}?limit=200`);
  if (all.status !== 200 || !all.body?.ok) return [...bad, `${THINGS_PATH} answered ${all.status}`];
  say(`things: ${all.body.things.length} in ${all.ms} ms`);
  if (all.ms > 400) bad.push(`${THINGS_PATH} took ${all.ms} ms (200 at most)`);
  const byKind = new Map();
  for (const r of all.body.things) {
    for (const key of ["uri", "kind", "type", "title", "revision", "updated"]) if (!r[key]) bad.push(`${r.uri}: no ${key}`);
    if (!isType(r.type)) bad.push(`${r.uri}: type ${r.type} is not in the vocabulary`);
    if (parseUri(r.uri)?.kind !== r.kind) bad.push(`${r.uri}: the address and the kind do not match`);
    if (!byKind.has(r.kind)) byKind.set(r.kind, r);
  }
  for (const t of declaration?.things ?? []) {
    if (byKind.has(t.kind)) continue;
    const got = await ask(`${THINGS_PATH}?limit=1&kind=${encodeURIComponent(t.kind)}`);
    if (got.body?.things?.[0]) byKind.set(t.kind, got.body.things[0]); else say(`  ${t.kind}: nothing to look at`);
  }
  for (const [kind, r] of byKind) {
    if (declaration && !declaration.things.some((t) => t.kind === kind)) bad.push(`${kind}: the app lists it and the manifest does not declare it`);
    const where = encodeURIComponent(r.uri), single = await ask(`${THINGS_PATH}?uri=${where}`);
    if (single.body?.things?.[0]?.revision !== r.revision) bad.push(`${r.uri}: asked by its address it answers ${single.status} or another revision`);
    const seen = await ask(`${PREVIEW_PATH}?uri=${where}`), blocks = seen.body?.blocks ?? [];
    if (seen.status !== 200 || !blocks.length) bad.push(`${r.uri}: preview answered ${seen.status} with no blocks`);
    for (const source of blocks.flatMap((b) => [b.src, b.image, b.poster, ...(b.images ?? []).map((i) => i.src)]).filter((s) => typeof s === "string" && s.startsWith("/")).slice(0, 6)) {
      const got = await ask(source);
      if (got.status !== 200 || !got.bytes) bad.push(`${r.uri}: ${source} answered ${got.status}`);
    }
    say(`  ${kind}: preview ${blocks.map((b) => b.as).join("+") || "-"} in ${seen.ms} ms`);
    for (const fmt of r.formats ?? []) {
      const got = await ask(`${MATERIAL_PATH}?uri=${where}&type=${encodeURIComponent(fmt)}`);
      const fine = got.status === 200 && got.body?.ok && ["path", "text", "url", "json"].some((k) => got.body[k] !== undefined);
      say(`    ${fmt}: ${fine ? `ok, ${got.body.bytes} bytes` : got.status} in ${got.ms} ms`);
      if (!fine) bad.push(`${r.uri}: material ${fmt} answered ${got.status}: ${JSON.stringify(got.body)?.slice(0, 200)}`);
    }
  }
  return bad;
}

async function main(argv) {
  const [action, target, ...rest] = argv, option = (name) => (rest.includes(name) ? rest[rest.indexOf(name) + 1] : null);
  if (!["check", "probe"].includes(action) || !target) { console.log("materials.js check faustus-plugin.json | probe http://127.0.0.1:PORT --token FILE [--manifest FILE]"); return 2; }
  const where = action === "check" ? target : option("--manifest") ?? findManifest(process.cwd()) ?? findManifest();
  const declaration = where ? readDeclaration(JSON.parse(fs.readFileSync(where, "utf8").replace(/^\uFEFF/, ""))) : null;
  const bad = [...(declaration?.errors ?? [])];
  if (declaration) console.log(`${where}: ${declaration.things.length} things, ${declaration.accepts.length} accepts, ${declaration.delivers.length} delivers`);
  if (declaration && !declaration.declared) bad.push("x-family.materials is missing");
  if (action === "probe") {
    const given = option("--token") ?? "";
    bad.push(...await probe(target, given && fs.existsSync(given) ? fs.readFileSync(given, "utf8").trim() : given, declaration?.declared ? declaration : null));
  }
  for (const line of bad) console.log("error:", line);
  console.log(bad.length ? `${bad.length} to fix` : "ok");
  return bad.length ? 1 : 0;
}
// No await at the top level: an app may bundle this file as CommonJS.
if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) main(process.argv.slice(2)).then((exit) => { process.exitCode = exit; });
