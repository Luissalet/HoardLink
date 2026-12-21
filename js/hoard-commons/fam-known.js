// fam-known.js — the Node twin of hoard_link/fam_known.py: what the central memory already knows about the thing on screen.
// ESM, no npm dependencies, Node 18+.
//
//   import { installKnown, known, note, settle } from "./hoard-commons/fam-known.js";
//   installKnown(app);            // POST /api/family/known, /known/note, /known/settle and GET /api/family/known.js
//
// installRelated (fam-related.js) already adds these routes, with the same `scope`. Never throws.

import fs from "node:fs";
import { createHash } from "node:crypto";
import { call, status as familyStatus } from "../hoard-link.js";

export const PATH = "/api/family/known";
export const SCRIPT_PATH = "/api/family/known.js";
export const PUBLIC_PATHS = Object.freeze([SCRIPT_PATH]);
export const PARTS = Object.freeze(["names", "facts", "differs", "links", "mentions", "ahead", "notes"]);
export const MAX_TEXT = 40000;
export const CACHE_S = 15;
export const FAIL_CACHE_S = 5;
const MEMORY = "mopple";
const UNAVAILABLE = new Set(["hub_down", "app_down", "app_missing", "tool_missing", "unreachable"]);
const cache = new Map();

/** Drop the kept answers. */
export const forget = () => cache.clear();

async function ask(tool, args, timeoutS) {
  let answer;
  try { answer = await call(MEMORY, tool, args, { timeoutMs: Math.round(timeoutS * 1000) }); }
  catch (e) { return { ok: false, reason: "error", error: String((e && e.message) || e).slice(0, 300) }; }
  if (!answer || answer.ok !== true) {
    const kind = String((answer && (answer.kind || answer.reason)) || "");
    return { ok: false, reason: !kind || UNAVAILABLE.has(kind) ? "memory_unavailable" : kind, error: String((answer && answer.error) || "").slice(0, 300) };
  }
  let result = answer.result;
  if (result && typeof result === "object" && !("ok" in result) && result.result && typeof result.result === "object") result = result.result;
  if (!result || typeof result !== "object" || Array.isArray(result)) return { ok: false, reason: "memory_error" };
  if (result.ok === false) return { ok: false, reason: String(result.kind || "memory_error"), error: String(result.error || "").slice(0, 300) };
  return result;
}

function scopeOf(scope) {
  if (scope === null || scope === undefined || scope === "" || scope === "all" || scope === "todos") return null;
  if (typeof scope === "string") {
    if (scope.trim().startsWith("{")) { try { scope = JSON.parse(scope); } catch { return null; } } else scope = { sphere: scope.trim() };
  }
  const pick = (v) => (typeof v === "string" && v.trim() ? v.trim() : null);
  return { sphere: pick(scope.sphere) || "personal", project: pick(scope.project), world: pick(scope.world) };
}

/** What the memory knows about `uri`, or about `title` and `text` as they are on screen (also unsaved). */
export async function known({ uri = "", title = "", text = "", scope = null, parts = null, limit = 6, lang = "es", timeoutS = 2.5 } = {}) {
  const args = { lang: String(lang).toLowerCase().startsWith("en") ? "en" : "es" };
  if (String(uri || "").trim()) args.uri = String(uri).trim();
  const head = String(title || "").replace(/\s+/g, " ").trim().slice(0, 600);
  if (head) args.title = head;
  if (String(text || "")) args.text = String(text).slice(0, MAX_TEXT);
  if (Object.keys(args).length === 1) return { ok: false, reason: "no_query" };
  const wanted = scopeOf(scope);
  if (wanted) args.scope = wanted;
  const chosen = (Array.isArray(parts) ? parts : []).filter((p) => PARTS.includes(p));
  if (chosen.length) args.parts = chosen;
  args.limit = Math.max(1, Math.min(30, Math.trunc(Number(limit)) || 6));
  const key = createHash("sha256").update(JSON.stringify([familyStatus().hub, args])).digest("hex");
  const saved = cache.get(key);
  if (saved && saved.until > performance.now()) return { ...saved.value, cached: true };
  const answer = await ask("mopple_known", args, Math.max(0.3, Math.min(Number(timeoutS) || 2.5, 30)));
  while (cache.size >= 200) cache.delete(cache.keys().next().value);
  cache.set(key, { until: performance.now() + (answer.ok ? CACHE_S : FAIL_CACHE_S) * 1000, value: answer });
  return answer;
}

/** File a note about `uri`; it shows from then on wherever that thing is open. */
export async function note(uri, text, { about = "", timeoutS = 8 } = {}) {
  const done = await ask("mopple_note", { uri: String(uri || ""), text: String(text || "").slice(0, 20000), about: String(about || "").slice(0, 300) }, timeoutS);
  forget();
  return done;
}

/** Say which value of a clashing figure holds, for the things that disagree. */
export async function settle(label, value, uris, { source = "", timeoutS = 8 } = {}) {
  const done = await ask("mopple_settle", { label: String(label || ""), value: String(value || "").slice(0, 300),
    uris: (Array.isArray(uris) ? uris : []).filter(Boolean).map(String).slice(0, 20), source: String(source || "") }, timeoutS);
  forget();
  return done;
}

/** The <hoard-known> element's script (the browser file next to this module). */
export const knownScript = () => fs.readFileSync(new URL("./known.js", import.meta.url), "utf8");

async function bodyOf(req) {
  if (req.body && typeof req.body === "object" && !Buffer.isBuffer(req.body)) return req.body;
  if (req.readableEnded || req.complete) return {};
  return new Promise((resolve) => {
    let size = 0; const chunks = [];
    req.on("data", (c) => { size += c.length; if (size <= 600000) chunks.push(c); });
    req.on("end", () => { try { const b = JSON.parse(Buffer.concat(chunks).toString("utf8")); resolve(b && typeof b === "object" && !Array.isArray(b) ? b : {}); } catch { resolve({}); } });
    req.on("error", () => resolve({}));
  });
}

/** Add the routes to an Express app, before installSpa. `scope(req)` may decline as in installRelated. */
export function installKnown(app, { path = PATH, scope = undefined, script = true, timeoutS = 2.5 } = {}) {
  const scopeFor = (req, body) => (typeof scope === "function" ? scope(req) : scope !== undefined && scope !== null ? scope : body.scope || null);
  const refused = (req, body) => {
    try { const s = scopeFor(req, body); return s && s.declined === true ? { no: true } : { scope: s }; }
    catch (e) { if (e && e.name === "Declined") return { no: true }; throw e; }
  };
  const send = (res, body) => res.set("Cache-Control", "no-store").json(body);
  app.post(path, async (req, res) => {
    const body = await bodyOf(req);
    const { no, scope: wanted } = refused(req, body);
    if (no) return send(res, { ok: false, reason: "declined" });
    send(res, await known({ uri: body.uri, title: body.title, text: body.text, scope: wanted, parts: body.parts, limit: body.limit, lang: body.lang, timeoutS }));
  });
  app.post(`${path}/note`, async (req, res) => {
    const body = await bodyOf(req);
    if (refused(req, body).no) return send(res, { ok: false, reason: "declined" });
    send(res, await note(body.uri, body.text, { about: body.about }));
  });
  app.post(`${path}/settle`, async (req, res) => {
    const body = await bodyOf(req);
    send(res, await settle(body.label, body.value, body.uris, { source: body.source }));
  });
  if (script) app.get(SCRIPT_PATH, (req, res) => { res.set("Cache-Control", "no-cache").type("application/javascript").send(knownScript()); });
  return { installed: true, path, script: script ? SCRIPT_PATH : null };
}
