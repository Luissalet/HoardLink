// fam-open.js — the Node twin of hoard_link/fam_open.py: «family links» for Express Hoards. Resolves and opens a
// hoard://<app>/<type>/<id> URI through the hub with the app's token, names it from the central memory, and serves the
// browser script (uri-links.js, beside this file). ESM, no npm dependencies, Node 18+. The contract (routes, shapes,
// reasons, caches, deadlines) is the Python one.
//
//   import { installOpen, openTarget, describe, findUris } from "./hoard-commons/fam-open.js";
//   installOpen(app);   // before installSpa: GET/POST /api/family/open, GET /api/family/open/describe, GET /api/family/uri-links.js
//
// Never throws: a slow or absent hub or memory gives { ok: false, reason } (or a describe without a title) in time.

import fs from "node:fs";
import { status as familyStatus } from "../hoard-link.js";
import { knowWhere } from "./fam-services.js";

export const OPEN_PATH = "/api/family/open";
export const DESCRIBE_SUFFIX = "/describe";
export const SCRIPT_PATH = "/api/family/uri-links.js";
export const OPEN_PUBLIC_PATHS = Object.freeze([SCRIPT_PATH]);
/** Where this process says it serves the «family links» script (set by installOpen); copilot.js reads it for the info. */
export const LINKS_MARK = Symbol.for("hoard.family.links-script");
/** The address of the script this process serves, or null (the Python twin: installed_script()). */
export const installedScript = () => globalThis[LINKS_MARK] || null;
export const URI_RE = /^hoard:\/\/([a-z0-9][a-z0-9_-]{0,63})\/([^#\s]+)(?:#(.*))?$/;
export const MAX_URI = 2048;
export const MAX_LOCATOR = 512;
export const MAX_TITLE = 200;
export const DEFAULT_TIMEOUT_S = 1.5;
export const DESCRIBE_TIMEOUT_S = 1.2;
export const DESCRIBE_CACHE_S = 300;
export const DESCRIBE_FAIL_CACHE_S = 15;
export const APPS_CACHE_S = 60;
export const FAIL_CACHE_S = 5;
export const START_TIMEOUT_S = 45;
export const MAX_INFLIGHT = 8;
const CACHE_SIZE = 512;
const HTTP = /^https?:\/\/\S+$/i;
const PASS_STATUS = new Set([200, 400, 401, 403, 404, 409, 502]);
const SEG = "[^\\s/#<>\"'`()\\[\\]{}|\\\\^«»“”]+";
/** A family URI inside free text (the browser script uri-links.js uses the same expression). */
export const TEXT_URI_SOURCE = `(?<![A-Za-z0-9_.+-])hoard://([a-z0-9][a-z0-9_-]{0,63})/(${SEG}(?:/${SEG})+)(?:#([^\\s<>"'\`()\\[\\]{}|\\\\^«»“”]*))?`;
const TRAILING = /[.,;:!?…*~]+$/;
const SHAPE = /^hoard:\/\/[a-z0-9][a-z0-9_-]{0,63}\/[^/]+\/./;

const appsCache = new Map();
const describeCache = new Map();
let inflight = 0;

const decode = (text) => { try { return decodeURIComponent(text); } catch { return text; } };

/** { uri, app, kind, id, locator } of a family URI (the hub's grammar), or null. */
export function parse(uri) {
  const text = String(uri ?? "").trim();
  if (!text || text.length > MAX_URI) return null;
  const m = URI_RE.exec(text);
  if (!m) return null;
  const body = m[2];
  const slash = body.indexOf("/");
  const kind = slash < 0 ? body : body.slice(0, slash);
  const rest = slash < 0 ? "" : body.slice(slash + 1);
  return { uri: `hoard://${m[1]}/${body}`, app: m[1], kind: decode(kind), id: decode(rest), locator: m[3] ? decode(m[3]) : null };
}

/** Every family URI written in `text`: [{ uri, locator, start, end }] (see the Python twin). */
export function findUris(text) {
  const value = String(text ?? "");
  const out = [];
  if (!value.includes("hoard://")) return out;
  const re = new RegExp(TEXT_URI_SOURCE, "g");
  let m;
  while ((m = re.exec(value))) {
    let raw = m[0].replace(TRAILING, "");
    if (raw.endsWith("#")) raw = raw.slice(0, -1);
    if (raw.length > MAX_URI) continue;
    const hash = raw.indexOf("#");
    const uri = hash < 0 ? raw : raw.slice(0, hash);
    if (!SHAPE.test(uri)) continue;
    const fragment = hash < 0 ? "" : raw.slice(hash + 1);
    out.push({ uri, locator: fragment ? decode(fragment) : null, start: m.index, end: m.index + raw.length });
  }
  return out;
}

function client() {
  const st = familyStatus();
  let token = "";
  try { token = st.tokenFile ? fs.readFileSync(st.tokenFile, "utf8").trim() : ""; } catch { token = ""; }
  const headers = { Accept: "application/json", ...(token ? { Authorization: `Bearer ${token}`, ...(st.app ? { "X-Hoard-App": st.app } : {}) } : {}) };
  return { hub: String(st.hub || "").replace(/\/+$/, ""), app: String(st.app || ""), headers };
}

async function request(url, { headers, timeoutMs, method = "GET", body = undefined }) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), Math.max(1, timeoutMs));
  try {
    const res = await fetch(url, { method, headers: body === undefined ? headers : { ...headers, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body), signal: ctl.signal });
    let parsed = null;
    try { parsed = await res.json(); } catch { parsed = null; }
    return { status: res.status, body: parsed };
  } catch { return { status: null, body: null }; } finally { clearTimeout(timer); }
}

const locatorOf = (value) => {
  const text = value === null || value === undefined ? "" : String(value).trim();
  return text ? text.slice(0, MAX_LOCATOR) : null;
};

const appOf = (uri) => { const m = /^hoard:\/\/([^/?#]+)\//i.exec(uri); return m ? m[1].toLowerCase() : ""; };

/** Drop the cached app list and descriptions. */
export function forget() { appsCache.clear(); describeCache.clear(); }

/** { app_id: { name, url } } from the hub's app list, kept APPS_CACHE_S seconds ({} when unknown). */
export async function apps(timeoutS = DEFAULT_TIMEOUT_S) {
  try {
    const { hub, headers } = client();
    const saved = appsCache.get(hub);
    if (saved && saved.until > performance.now()) return saved.value;
    if (timeoutS <= 0) return {};
    const { status, body } = await request(`${hub}/api/apps`, { headers, timeoutMs: Math.max(0.2, timeoutS) * 1000 });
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
  } catch { return {}; }
}

const noteOf = (value) => (value && typeof value.es === "string" && typeof value.en === "string"
  ? { es: value.es.slice(0, 300), en: value.en.slice(0, 300) } : null);

/** Where to open `uri` (at `locator`): { ok, url, app, state, exact, via }; full: true adds uri, locator, app_name,
 *  action, note, reason (see the Python twin). */
export async function openTarget(uri, locator = null, { timeoutS = DEFAULT_TIMEOUT_S, full = false } = {}) {
  try {
    uri = String(uri ?? "").trim();
    if (!uri) return { ok: false, reason: "no_uri" };
    locator = locatorOf(locator);
    const app = appOf(uri);
    const { hub, headers } = client();
    const started = performance.now();
    const query = `uri=${encodeURIComponent(uri)}${locator ? `&locator=${encodeURIComponent(locator)}` : ""}`;
    const { status, body } = await request(`${hub}/api/open?${query}`, { headers, timeoutMs: Math.max(0.2, timeoutS) * 1000 });
    if (status === 200 && body && typeof body === "object" && HTTP.test(String(body.url || ""))) {
      const out = { ok: true, url: String(body.url), app: String(body.app || app), state: String(body.state || ""), exact: Boolean(body.exact), via: "hub" };
      if (full) {
        const action = String(body.action || "open");
        Object.assign(out, { uri, locator, app_name: String(body.app_name || "") || null,
          action: ["open", "start", "unavailable"].includes(action) ? action : "open", note: noteOf(body.note), reason: body.reason ?? null });
      }
      return out;
    }
    if (full && status === 400) return { ok: false, uri, app, reason: "bad_uri" };
    const known = (await apps(Math.max(0.2, timeoutS - (performance.now() - started) / 1000)))[app] || {};
    if (known.url) {
      const out = { ok: true, url: known.url, app, state: "unknown", exact: false, via: "app" };
      if (full) Object.assign(out, { uri, locator, app_name: known.name || null, action: "open", note: null, reason: "hub_unknown" });
      return out;
    }
    return { ok: false, app, reason: "no_target", ...(full ? { uri } : {}) };
  } catch (e) {
    return { ok: false, reason: "error", error: String(e && e.message || e).slice(0, 300) };
  }
}

/** Where the page that opens something is, for the way back: what it sends, or the page the browser names in Referer. */
export function pageOrigin(origin, referer = null) {
  if (origin && typeof origin === "object" && String(origin.page || "").startsWith("/")) {
    return Object.fromEntries(["page", "title", "uri", "row", "scroll", "view"].filter((k) => origin[k]).map((k) => [k, origin[k]]));
  }
  if (HTTP.test(String(referer || ""))) {
    const at = new URL(String(referer));
    if (at.pathname.length > 1 || at.search) return { page: at.pathname + at.search };      // "/" may be any page of an app that routes with #
  }
  return {};
}

/** Open `uri` in the owning app's usual window: the hub's POST /api/open relayed with the app's token. `origin` (pageOrigin) and `title` let the page that opens offer the way back. */
export async function openInApp(uri, locator = null, { start = false, mode = "window", timeoutS = null, origin = null, title = null } = {}) {
  try {
    if (!parse(uri)) return { ok: false, status: 400, reason: "bad_uri" };
    const body = { uri: String(uri).trim(), start: start === true };
    const loc = locatorOf(locator);
    if (loc !== null) body.locator = loc;
    if (mode === "browser" || mode === "page") body.mode = mode;
    const back = pageOrigin(origin);
    if (back.page) body.origin = back;
    if (title) body.title = String(title).slice(0, MAX_TITLE);
    const wait = timeoutS ?? (start ? START_TIMEOUT_S : DEFAULT_TIMEOUT_S);
    const { hub, headers } = client();
    const { status, body: answer } = await request(`${hub}/api/open`, { headers, method: "POST", body, timeoutMs: Math.max(0.2, wait) * 1000 });
    if (status === null || !answer || typeof answer !== "object" || Array.isArray(answer)) {
      return { ok: false, status: 502, reason: "hub_unavailable", uri: body.uri };
    }
    const out = { ...answer };
    delete out.pattern;
    if (out.url && !HTTP.test(String(out.url))) delete out.url;
    out.status = PASS_STATUS.has(status) ? status : 502;
    out.ok = Boolean(answer.ok ?? status === 200) && status === 200;
    if (status === 401 && out.reason === undefined) out.reason = "auth";
    return out;
  } catch (e) {
    return { ok: false, status: 502, reason: "error", error: String(e && e.message || e).slice(0, 300) };
  }
}

function titleOf(answer) {
  if (!answer || !answer.ok) return null;
  const t = answer.result && typeof answer.result.title === "string" ? answer.result.title.split(/\s+/).filter(Boolean).join(" ") : "";
  return t.slice(0, MAX_TITLE) || null;
}

async function askMemory(uri, timeoutS) {
  if (inflight >= MAX_INFLIGHT) return ["busy", null];
  inflight += 1;
  const call = Promise.resolve()
    .then(() => knowWhere(uri, { timeoutS: Math.max(1, timeoutS) }))
    .catch((e) => ({ ok: false, kind: "client_error", error: String(e) }))
    .finally(() => { inflight -= 1; });
  let timer;
  const late = new Promise((resolve) => { timer = setTimeout(() => resolve(undefined), Math.max(50, timeoutS * 1000)); });
  const answer = await Promise.race([call, late]);
  clearTimeout(timer);
  if (answer === undefined) return ["timeout", null];
  const title = titleOf(answer);
  if (title !== null) return ["ok", title];
  if (answer && answer.ok) return ["not_found", null];
  const kind = String((answer && answer.kind) || "");
  if (kind === "tool_error" && answer.result && answer.result.kind === "not_found") return ["not_found", null];
  if (kind === "timeout") return ["timeout", null];
  return ["memory_unavailable", null];
}

/** What `uri` names: { ok, uri, app, kind, id, locator, title, app_name, known, reason } (see the Python twin). */
export async function describe(uri, { timeoutS = DESCRIBE_TIMEOUT_S } = {}) {
  try {
    const parsed = parse(uri);
    if (!parsed) return { ok: false, reason: "bad_uri" };
    const started = performance.now();
    const { hub, app } = client();
    const key = `${hub} ${app} ${parsed.uri}`;
    const saved = describeCache.get(key);
    if (saved && saved.until > performance.now()) return { ...saved.value, locator: parsed.locator, cached: true };
    const [reason, title] = await askMemory(parsed.uri, Math.max(0.05, timeoutS));
    const remaining = timeoutS - (performance.now() - started) / 1000;
    const listing = await apps(remaining > 0.2 ? remaining : 0);
    const out = { ok: true, ...parsed, title, app_name: (listing[parsed.app] || {}).name ?? null, known: reason === "ok",
      reason: reason === "ok" ? null : reason };
    if (reason !== "busy") {
      if (describeCache.size >= CACHE_SIZE) describeCache.delete(describeCache.keys().next().value);
      const { locator: _drop, ...kept } = out;
      describeCache.set(key, { until: performance.now() + (reason === "ok" ? DESCRIBE_CACHE_S : DESCRIBE_FAIL_CACHE_S) * 1000, value: kept });
    }
    return out;
  } catch (e) {
    return { ok: false, reason: "error", error: String(e && e.message || e).slice(0, 300) };
  }
}

/** The browser script (the file next to this module). */
export const uriLinksScript = () => fs.readFileSync(new URL("./uri-links.js", import.meta.url), "utf8");

async function jsonBody(req) {
  if (req.body && typeof req.body === "object" && !Buffer.isBuffer(req.body)) return req.body;
  if (req.readableEnded || req.complete) return null;
  return new Promise((resolve) => {
    let size = 0; const chunks = [];
    req.on("data", (c) => { size += c.length; if (size <= 16384) chunks.push(c); });
    req.on("end", () => { if (size > 16384) return resolve(null); try { resolve(JSON.parse(Buffer.concat(chunks).toString("utf8"))); } catch { resolve(null); } });
    req.on("error", () => resolve(null));
  });
}

/** Add the four routes to an Express app; call it before installSpa so the catch-all does not shadow them. */
export function installOpen(app, { path = OPEN_PATH, script = true, timeoutS = DEFAULT_TIMEOUT_S, describeTimeoutS = DESCRIBE_TIMEOUT_S } = {}) {
  const one = (v) => (Array.isArray(v) ? v[0] : v);
  const send = (res, status, body) => res.set("Cache-Control", "no-store").status(status).json(body);
  app.get(path, async (req, res) => {
    const q = req.query || {};
    const uri = String(one(q.uri) || "");
    if (!parse(uri)) return send(res, 400, { ok: false, reason: "bad_uri" });
    const body = await openTarget(uri, one(q.locator) || null, { timeoutS, full: true });
    send(res, body.reason === "bad_uri" ? 400 : 200, body);
  });
  app.post(path, async (req, res) => {
    const payload = await jsonBody(req);
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) return send(res, 400, { ok: false, reason: "bad_request" });
    const start = payload.start === true;
    const body = await openInApp(payload.uri, payload.locator ?? null, { start, mode: ["browser", "page"].includes(payload.mode) ? payload.mode : "window",
      timeoutS: start ? START_TIMEOUT_S : Math.max(timeoutS, 3), title: payload.title, origin: pageOrigin(payload.origin, req.headers?.referer) });
    send(res, Number(body.status) || 200, body);
  });
  app.get(path + DESCRIBE_SUFFIX, async (req, res) => {
    const uri = String(one((req.query || {}).uri) || "");
    if (!parse(uri)) return send(res, 400, { ok: false, reason: "bad_uri" });
    send(res, 200, await describe(uri, { timeoutS: describeTimeoutS }));
  });
  if (script) {
    // The assistant's launcher only asks for the script when /api/copilot/info names it (copilot.js reads this mark).
    globalThis[LINKS_MARK] = path === OPEN_PATH ? SCRIPT_PATH : null;
    app.get(SCRIPT_PATH, (req, res) => {
      res.set("Cache-Control", "no-cache").type("application/javascript").send(uriLinksScript());
    });
  }
  return { installed: true, path, script: script ? SCRIPT_PATH : null };
}
