// fam-related.js — the Node twin of hoard_link/fam_related.py: «Related across the family» for Express Hoards.
// ESM, no npm dependencies, Node 18+. The contract (question, exclusions, scope, grouping, cache, reasons, routes) is the
// Python one; tests/vectors/related.json holds the cases both twins must agree on.
//
//   import { related, installRelated } from "./hoard-commons/fam-related.js";
//   installRelated(app);          // before installSpa: GET /api/family/related, /api/family/related/open, /api/family/related.js
//   const got = await related({ uri, title, text, scope: { sphere: "work" } });
//
// Never throws: a slow or absent memory gives { ok: false, reason } within timeoutS (1.5 s by default).

import fs from "node:fs";
import { status as familyStatus } from "../hoard-link.js";
import { knowRecall } from "./fam-services.js";
import { installKnown } from "./fam-known.js";
import { openInApp, openTarget as openTargetFull, pageOrigin, START_TIMEOUT_S } from "./fam-open.js";
import { createHash } from "node:crypto";

export const RELATED_PATH = "/api/family/related";
export const OPEN_SUFFIX = "/open";
export const SCRIPT_PATH = "/api/family/related.js";
export const RELATED_PUBLIC_PATHS = Object.freeze([SCRIPT_PATH, "/api/family/known.js"]);
export const DEFAULT_LIMIT = 6;
export const MAX_LIMIT = 20;
export const MAX_QUERY_CHARS = 200;
export const MAX_TITLE_CHARS = 120;
export const MAX_TERMS = 8;
export const TEXT_SCAN_CHARS = 20000;
export const MAX_TEXT_PARAM = 4000;
export const SNIPPET_CHARS = 280;
export const CACHE_S = 20;
export const FAIL_CACHE_S = 5;
export const APPS_CACHE_S = 60;
const CACHE_SIZE = 256;
const DEFAULT_SCOPE = Object.freeze({ sphere: "personal", project: null, world: null });
export const ALL_SCOPE = "all";

export const STOPWORDS = new Set(`
a al algo algun alguna algunas alguno algunos ante antes aqui asi aun aunque bajo bien cada casi como con contra cual
cuales cuando de del desde donde dos el ella ellas ello ellos en entre era eran es esa esas ese eso esos esta estaba
estado estan estar estas este esto estos fue fueron ha habia han hasta hay la las le les lo los mas me mi mis mucho
muy nada ni no nos nosotros nuestra nuestro o otra otras otro otros para pero poco por porque que quien se sea ser si
sido sin sobre solo son su sus tambien tanto te tiene tienen todo todos tras tu tus un una uno unos usted ya yo
cosa cosas hace hacer puede pueden segun sera seran sino tener toda todas vez veces aqui ahora entonces mismo misma
the of and to in is it that for on with as was were be been are by this these those from at or an but not have has
had will would can could should may might must shall do does did done its their there they them then than which
who whom whose what when where why how all any each other some such only own same so too very just also into over
under about after before between through during without within upon your yours you our ours we he she his her him
more most much many few here every both either neither one two new used using use page pages
`.split(/\s+/).filter(Boolean));

const WORD = /[\p{L}\p{N}]+/gu;
const HOARD_URI = /^hoard:\/\/([^/?#]+)\//i;
const HTTP = /^https?:\/\/\S+$/i;
const WHEN_KEYS = ["valid_from", "created_at", "recorded_from"];
const SOURCE_WHEN_KEYS = ["saved_at", "created_at", "date", "published", "updated_at", "fetched_at", "first_seen", "at"];
const UNAVAILABLE = new Set(["hub_down", "app_down", "app_missing", "tool_missing"]);

/** How long a question goes on after its caller stopped waiting: its answer is kept for the next one (Python twin). */
export const LATE_S = 12;

const cache = new Map();
const appsCache = new Map();
/** Questions in flight by key: whoever asks the same one waits for it instead of asking twice. */
const pending = new Map();

export const fold = (word) => String(word ?? "").toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "");
const collapse = (text) => String(text ?? "").replace(/\s+/g, " ").trim();

function cut(text, limit) {
  if (text.length <= limit) return text;
  const head = text.slice(0, limit);
  const space = head.lastIndexOf(" ");
  return (space > Math.floor(limit / 2) ? head.slice(0, space) : head).trimEnd();
}

const isUpper = (ch) => ch !== "" && ch === ch.toUpperCase() && ch !== ch.toLowerCase();

/** The most distinctive words of `text` (lower case, as first written), best first; see the Python twin. */
export function distinctiveTerms(text, { exclude = [], maxTerms = MAX_TERMS } = {}) {
  const skip = new Set([...exclude].map(fold));
  const counts = new Map(); const capitals = new Map(); const first = new Map(); const shown = new Map();
  let index = 0;
  for (const match of String(text ?? "").slice(0, TEXT_SCAN_CHARS).matchAll(WORD)) {
    const word = match[0];
    const key = fold(word);
    const at = index++;
    if (key.length < 4 || STOPWORDS.has(key) || skip.has(key)) continue;
    if (/^\d+$/.test(key) && !(key.length === 4 && ["19", "20"].includes(key.slice(0, 2)))) continue;
    counts.set(key, (counts.get(key) || 0) + 1);
    if (isUpper(word[0])) capitals.set(key, (capitals.get(key) || 0) + 1);
    if (!first.has(key)) { first.set(key, at); shown.set(key, word.toLowerCase()); }
  }
  const weight = (key) => counts.get(key) * (1 + Math.min(key.length, 12) / 6) * ((capitals.get(key) || 0) * 2 >= counts.get(key) ? 1.5 : 1);
  const ranked = [...counts.keys()].sort((a, b) => (weight(b) - weight(a)) || (first.get(a) - first.get(b)));
  return ranked.slice(0, Math.max(0, Math.trunc(maxTerms))).map((key) => shown.get(key));
}

/** { query, terms }: what is sent to the memory for this title and text. */
export function queryFor(title = null, text = null) {
  const head = cut(collapse(title), MAX_TITLE_CHARS);
  const titleWords = [...head.matchAll(WORD)].map((m) => m[0]).filter((w) => fold(w).length >= 3 && !STOPWORDS.has(fold(w)))
    .map((w) => w.toLowerCase());
  const extra = distinctiveTerms(text, { exclude: titleWords });
  let query = head;
  const used = [];
  for (const term of extra) {
    const candidate = `${query} ${term}`.trim();
    if (candidate.length > MAX_QUERY_CHARS) break;
    query = candidate;
    used.push(term);
  }
  query = cut(query, MAX_QUERY_CHARS);
  const seen = new Set();
  const terms = [];
  for (const word of [...titleWords, ...used]) {
    if (!seen.has(fold(word))) { seen.add(fold(word)); terms.push(word); }
  }
  return { query, terms };
}

/** { sphere, project, world } from an object, a JSON object string or a sphere name; ALL_SCOPE for all scopes, null for no scope. Throws on anything else. */
export function normalizeScope(scope) {
  if (scope === null || scope === undefined || (typeof scope === "string" && !scope.trim())) return null;
  if (typeof scope === "string") {
    const text = scope.trim();
    if (text === ALL_SCOPE || text === "todos") return ALL_SCOPE;
    if (text.startsWith("{")) {
      try { scope = JSON.parse(text); } catch { throw new Error("scope is not valid JSON"); }
    } else {
      scope = { sphere: text };
    }
  }
  if (!scope || typeof scope !== "object" || Array.isArray(scope)) throw new Error("scope must be an object or a sphere name");
  const out = {};
  for (const name of ["sphere", "project", "world"]) {
    const value = scope[name];
    if (value !== null && value !== undefined && typeof value !== "string") throw new Error(`scope.${name} must be a string`);
    out[name] = typeof value === "string" && value.trim() ? value.trim() : null;
  }
  out.sphere = out.sphere || "personal";
  return out;
}

const scopeArgs = (scope) => Object.fromEntries(Object.entries(scope).filter(([, v]) => v !== null));

function hitScope(scope) {
  if (!scope || typeof scope !== "object" || Array.isArray(scope)) return null;
  try { return normalizeScope(scope); } catch { return null; }
}

/** The app of a hoard://<app>/... URI (lower case), else `fallback`. */
export function appOf(uri, fallback = "") {
  const match = HOARD_URI.exec(String(uri ?? ""));
  return (match ? match[1] : String(fallback ?? "")).trim().toLowerCase();
}

function iso(value) {
  if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}/.test(value.trim())) return value.trim();
  if (typeof value === "number" && Number.isFinite(value) && value > 0 && value < 1e13) {
    const ms = value > 1e11 ? value : value * 1000;
    return new Date(Math.floor(ms / 1000) * 1000).toISOString().replace(".000Z", "Z");
  }
  return null;
}

function when(hit) {
  for (const name of WHEN_KEYS) { const found = iso(hit[name]); if (found) return found; }
  const source = hit.source;
  if (source && typeof source === "object" && !Array.isArray(source)) {
    for (const name of SOURCE_WHEN_KEYS) { const found = iso(source[name]); if (found) return found; }
  }
  return null;
}

const score = (v) => (typeof v === "number" && Number.isFinite(v) ? Math.round(v * 10000) / 10000 : null);

function item(hit) {
  const uri = String(hit.uri || "");
  return {
    uri, title: collapse(hit.title) || uri, app: appOf(uri, hit.by_app), kind: String(hit.kind || ""),
    snippet: cut(collapse(hit.snippet), SNIPPET_CHARS), when: when(hit),
    locator: typeof hit.locator === "string" && hit.locator ? hit.locator : null, score: score(hit.score),
    scope: hitScope(hit.scope),
  };
}

export const perAppCap = (limit) => Math.max(2, Math.ceil(limit / 2));

/** The items to show for these memory hits; see the Python twin `select`. */
export function select(hits, { uri = null, exclude = [], scope = null, limit = DEFAULT_LIMIT } = {}) {
  const wanted = scope || DEFAULT_SCOPE;
  const banned = new Set([...exclude].map((a) => String(a ?? "").trim().toLowerCase()).filter(Boolean));
  const me = String(uri ?? "").trim();
  const cap = perAppCap(limit);
  const taken = new Map(); const seen = new Set(); const chosen = [];
  for (const hit of hits || []) {
    if (!hit || typeof hit !== "object" || Array.isArray(hit) || !hit.uri) continue;
    const it = item(hit);
    if (me && (it.uri === me || hit.chunk_uri === me || it.uri.startsWith(me + "#"))) continue;
    if (!it.app || banned.has(it.app) || seen.has(it.uri)) continue;
    if (wanted !== ALL_SCOPE && (!it.scope || it.scope.sphere !== wanted.sphere ||
      it.scope.project !== wanted.project || it.scope.world !== wanted.world)) continue;
    seen.add(it.uri);
    if ((taken.get(it.app) || 0) >= cap) continue;
    taken.set(it.app, (taken.get(it.app) || 0) + 1);
    chosen.push(it);
    if (chosen.length >= limit) break;
  }
  const order = new Map();
  for (const it of chosen) if (!order.has(it.app)) order.set(it.app, order.size);
  return chosen.map((it, i) => [it, i]).sort((a, b) => (order.get(a[0].app) - order.get(b[0].app)) || (a[1] - b[1])).map(([it]) => it);
}

function client() {
  const st = familyStatus();
  let token = "";
  try { token = st.tokenFile ? fs.readFileSync(st.tokenFile, "utf8").trim() : ""; } catch { token = ""; }
  const headers = { Accept: "application/json", ...(token ? { Authorization: `Bearer ${token}`, ...(st.app ? { "X-Hoard-App": st.app } : {}) } : {}) };
  return { hub: String(st.hub || "").replace(/\/+$/, ""), app: String(st.app || ""), headers };
}

async function getJson(url, headers, timeoutMs) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), Math.max(1, timeoutMs));
  try {
    const res = await fetch(url, { headers, signal: ctl.signal });
    let body = null;
    try { body = await res.json(); } catch { body = null; }
    return { status: res.status, body };
  } catch { return { status: null, body: null }; } finally { clearTimeout(timer); }
}

async function apps(timeoutS) {
  const { hub, headers } = client();
  const saved = appsCache.get(hub);
  if (saved && saved.until > performance.now()) return saved.value;
  if (timeoutS <= 0) return {};
  const { status, body } = await getJson(`${hub}/api/apps`, headers, timeoutS * 1000);
  const listing = {};
  if (status === 200 && body && Array.isArray(body.apps)) {
    for (const row of body.apps) {
      if (row && typeof row.id === "string") {
        const url = String(row.url || "").replace(/\/+$/, "");
        listing[row.id.toLowerCase()] = { name: String(row.name || row.id), url: HTTP.test(url) ? url : "" };
      }
    }
  }
  appsCache.set(hub, { until: performance.now() + (Object.keys(listing).length ? APPS_CACHE_S : FAIL_CACHE_S) * 1000, value: listing });
  return listing;
}

// One row per app; `icon` (on the hub's origin, which pages with img-src 'self' block) only with icons: true.
function appRows(items, listing, icons = false) {
  const { hub } = client();
  const rows = new Map();
  for (const it of items) {
    if (!rows.has(it.app)) {
      const known = listing[it.app] || null;
      const row = { app: it.app, name: (known && known.name) || it.app.charAt(0).toUpperCase() + it.app.slice(1),
        url: (known && known.url) || "" };
      if (icons) row.icon = known ? `${hub}/api/apps/${encodeURIComponent(it.app)}/icon` : "";
      row.count = 0;
      rows.set(it.app, row);
    }
    rows.get(it.app).count += 1;
  }
  return [...rows.values()];
}

export const DEFAULT_OVERFETCH = 2;
export const MAX_OVERFETCH = 4;
export const ASK_MARGIN = 2;
export const MAX_ASK = 40;

/** Passages asked to show `limit` items: limit * overfetch + ASK_MARGIN, at most MAX_ASK (the Python `ask_size`). */
export const askSize = (limit, overfetch = DEFAULT_OVERFETCH) => Math.min(MAX_ASK, limit * overfetch + ASK_MARGIN);

function reasonOf(kind) {
  if (UNAVAILABLE.has(kind)) return "memory_unavailable";
  if (kind === "timeout") return "timeout";
  if (kind === "auth") return "auth";
  if (kind === "tool_error") return "memory_error";
  return "error";
}

const failure = (reason, started, extra = {}) => ({ ok: false, items: [], apps: [], terms: [],
  took_ms: Math.trunc(performance.now() - started), reason, ...extra });

/** What `scope(req)` of installRelated returns (or related() gets as `scope`) to refuse this item on purpose: the answer
 * is { ok: false, reason: "declined" } with HTTP 200 and the element shows nothing (or its private-label). */
export const DECLINE = Object.freeze({ declined: true });

/** Thrown by `scope(req)` to refuse this item on purpose, like returning DECLINE; `reason` travels as `detail`. */
export class Declined extends Error {
  constructor(reason = "") { super(String(reason || "declined")); this.name = "Declined"; this.reason = String(reason || ""); }
}

/** The stable answer to a refused item. */
export const declined = (detail = "") => ({ ok: false, items: [], apps: [], terms: [], took_ms: 0, reason: "declined",
  ...(detail ? { detail } : {}) });

/** Drop the kept answers and app list. */
export function forget() { cache.clear(); appsCache.clear(); pending.clear(); }

async function ask(query, terms, uri, scope, exclude, limit, timeoutS, started, overfetch = DEFAULT_OVERFETCH, icons = false) {
  const deadline = started + timeoutS * 1000;
  const scopeOptions = scope === ALL_SCOPE ? { options: { scope_mode: ALL_SCOPE } } : { scope: scope ? scopeArgs(scope) : undefined };
  const answer = await knowRecall(query, { ...scopeOptions, limit: askSize(limit, overfetch),
    granularity: "passage", perDocument: 1, timeoutS: Math.max(LATE_S, timeoutS) });
  if (!answer || !answer.ok) {
    const kind = answer && answer.kind;
    return failure(reasonOf(kind), started, UNAVAILABLE.has(kind) ? { detail: String(kind) } : {});
  }
  const result = answer.result;
  const hits = result && !Array.isArray(result) && typeof result === "object" ? result.hits : result;
  const items = select(Array.isArray(hits) ? hits : [], { uri, exclude, scope, limit });
  const left = (deadline - performance.now()) / 1000;
  const listing = items.length ? await apps(left > 0 ? Math.min(0.5, left) : 0.5) : {};      // a late answer still gets the names
  return { ok: true, items, apps: appRows(items, listing, icons), terms, took_ms: Math.trunc(performance.now() - started), reason: null,
    ...(answer.cached ? { cached: true } : {}) };
}

/** Items of other apps related to the one being viewed. Never throws. `icons` adds each app's icon URL (off by default);
 * `overfetch` (1-4, default 2): passages asked per item shown (askSize). */
export async function related({ uri = null, title = null, text = null, scope = null, excludeApp = null, limit = DEFAULT_LIMIT,
  timeoutS = 1.5, icons = false, overfetch = DEFAULT_OVERFETCH } = {}) {
  const started = performance.now();
  if (scope === DECLINE) return declined();
  try {
    let wanted;
    try { wanted = normalizeScope(scope); } catch (e) { return failure("bad_scope", started, { error: String(e.message || e) }); }
    limit = Number.isFinite(Number(limit)) ? Math.max(1, Math.min(Math.trunc(Number(limit)), MAX_LIMIT)) : DEFAULT_LIMIT;
    timeoutS = Number.isFinite(Number(timeoutS)) ? Math.max(0.2, Math.min(Number(timeoutS), 30)) : 1.5;
    overfetch = Number.isFinite(Number(overfetch)) ? Math.max(1, Math.min(Math.trunc(Number(overfetch)), MAX_OVERFETCH)) : DEFAULT_OVERFETCH;
    icons = Boolean(icons);
    const own = client().app;
    const raw = excludeApp === null || excludeApp === undefined ? [own] : (typeof excludeApp === "string" ? [excludeApp] : [...excludeApp]);
    const exclude = [...new Set(raw.map((a) => String(a ?? "").trim().toLowerCase()).filter(Boolean))].sort();
    const built = queryFor(title, text);
    if (!built.query) return { ok: true, items: [], apps: [], terms: [], took_ms: 0, reason: "no_query" };
    uri = uri ? String(uri).trim() : null;
    // The title and the excerpt are part of the key even with a uri: a renamed item or a new excerpt asks again.
    const digest = createHash("sha256").update(`${collapse(title)}\0${String(text ?? "").slice(0, TEXT_SCAN_CHARS)}`).digest("hex");
    const identity = (uri ? `uri:${uri}\0` : "") + "h:" + digest;
    const key = JSON.stringify([client().hub, own, identity, wanted, exclude, limit, icons, overfetch]);
    const saved = cache.get(key);
    if (saved && saved.until > performance.now()) return { ...JSON.parse(saved.value), took_ms: 0, cached: true };
    cache.delete(key);
    let timer;
    const late = new Promise((resolve) => { timer = setTimeout(() => resolve(failure("timeout", started)), Math.max(50, started + timeoutS * 1000 - performance.now())); });
    // The question goes on when the caller stops waiting, and its answer is kept whenever it comes.
    let question = pending.get(key);
    if (!question) {
      question = ask(built.query, built.terms, uri, wanted, exclude, limit, timeoutS, started, overfetch, icons)
        .catch((e) => failure("error", started, { error: String(e && e.message || e).slice(0, 300) }))
        .then((answer) => {
          if (pending.get(key) === question) {
            pending.delete(key);
            if (cache.size >= CACHE_SIZE) cache.delete(cache.keys().next().value);
            cache.set(key, { until: performance.now() + (answer.ok ? CACHE_S : FAIL_CACHE_S) * 1000, value: JSON.stringify(answer) });
          }
          return answer;
        });
      pending.set(key, question);
    }
    const answer = await Promise.race([question, late]);
    clearTimeout(timer);
    return answer;
  } catch (e) {
    return failure("error", started, { error: `${e && e.name || "Error"}: ${e && e.message || e}`.slice(0, 300) });
  }
}

/** Where to open `uri` (at `locator`): { ok, url, app, state, exact } from the hub's /api/open, else the app's address. */
export async function openTarget(uri, locator = null, { timeoutS = 1.5 } = {}) {
  try {
    uri = String(uri ?? "").trim();
    if (!uri) return { ok: false, reason: "no_uri" };
    const app = appOf(uri);
    const { hub, headers } = client();
    const started = performance.now();
    const query = `uri=${encodeURIComponent(uri)}${locator ? `&locator=${encodeURIComponent(String(locator))}` : ""}`;
    const { status, body } = await getJson(`${hub}/api/open?${query}`, headers, Math.max(0.2, timeoutS) * 1000);
    if (status === 200 && body && typeof body === "object" && HTTP.test(String(body.url || ""))) {
      return { ok: true, url: String(body.url), app: String(body.app || app), state: String(body.state || ""), exact: Boolean(body.exact), via: "hub" };
    }
    const known = (await apps(Math.max(0.2, timeoutS - (performance.now() - started) / 1000)))[app] || {};
    if (known.url) return { ok: true, url: known.url, app, state: "unknown", exact: false, via: "app" };
    return { ok: false, app, reason: "no_target" };
  } catch (e) {
    return { ok: false, reason: "error", error: String(e && e.message || e).slice(0, 300) };
  }
}

async function relatedJsonBody(req) {
  if (req.body && typeof req.body === "object" && !Buffer.isBuffer(req.body)) return req.body;
  if (req.readableEnded || req.complete) return null;
  return new Promise((resolve) => {
    let size = 0; const chunks = [];
    req.on("data", (c) => { size += c.length; if (size <= 16384) chunks.push(c); });
    req.on("end", () => { if (size > 16384) return resolve(null); try { resolve(JSON.parse(Buffer.concat(chunks).toString("utf8"))); } catch { resolve(null); } });
    req.on("error", () => resolve(null));
  });
}

/** The <hoard-related> element's script (the browser file next to this module). */
export const relatedScript = () => fs.readFileSync(new URL("./related.js", import.meta.url), "utf8");

/** Add the three routes to an Express app; call it before installSpa so the catch-all does not shadow them. */
export function installRelated(app, { path = RELATED_PATH, scope = undefined, excludeApp = null, timeoutS = 1.5, script = true,
  icons = false, overfetch = DEFAULT_OVERFETCH } = {}) {
  // What the memory already knows about the thing goes with its related items: same rules, same panel.
  if (typeof app.post === "function") installKnown(app, { scope, script });
  const scopeFor = (req) => (typeof scope === "function" ? scope(req) : (scope !== undefined && scope !== null ? scope : (req.query.scope || null)));
  const one = (v) => (Array.isArray(v) ? v[0] : v);
  app.get(path, async (req, res) => {
    const q = req.query || {};
    let asked;
    try { asked = scopeFor(req); } catch (e) {
      if (e instanceof Declined) return res.set("Cache-Control", "no-store").status(200).json(declined(e.reason));
      throw e;
    }
    if (asked === DECLINE) return res.set("Cache-Control", "no-store").status(200).json(declined());
    const body = await related({ uri: one(q.uri) || null, title: one(q.title) || null,
      text: String(one(q.text) || "").slice(0, MAX_TEXT_PARAM) || null, scope: one(asked), excludeApp,
      limit: Number(one(q.limit)) || DEFAULT_LIMIT, timeoutS, icons, overfetch });
    res.set("Cache-Control", "no-store").status(body.reason === "bad_scope" ? 400 : 200).json(body);
  });
  app.get(path + OPEN_SUFFIX, async (req, res) => {
    const q = req.query || {};
    // with the Hub's action (open | start | unavailable), app_name and note: the element asks before starting an app
    const full = await openTargetFull(one(q.uri), one(q.locator) || null, { timeoutS, full: true });
    res.set("Cache-Control", "no-store").json(full && full.reason === "bad_uri" ? { ...full, ok: false } : full);
  });
  // The Hub opens it, as Buscar and the palette do: its window, the app's bridge, a start only with start: true.
  if (typeof app.post === "function") app.post(path + OPEN_SUFFIX, async (req, res) => {
    const payload = await relatedJsonBody(req);
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
      return res.set("Cache-Control", "no-store").status(400).json({ ok: false, reason: "bad_request" });
    }
    const start = payload.start === true;
    const body = await openInApp(payload.uri, payload.locator ?? null, { start, mode: ["browser", "page"].includes(payload.mode) ? payload.mode : "window",
      timeoutS: start ? START_TIMEOUT_S : Math.max(timeoutS, 3), title: payload.title, origin: pageOrigin(payload.origin, req.headers?.referer) });
    res.set("Cache-Control", "no-store").status(Number(body.status) || 200).json(body);
  });
  if (script) {
    app.get(SCRIPT_PATH, (req, res) => {
      res.set("Cache-Control", "no-cache").type("application/javascript").send(relatedScript());
    });
  }
  return { installed: true, path, script: script ? SCRIPT_PATH : null };
}
