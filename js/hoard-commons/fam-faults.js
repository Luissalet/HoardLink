// fam-faults.js — the Node twin of hoard_link/fam_faults.py: «this is wrong», and what fails without anybody saying it
// (docs/commons/faults.md). installGestures (and so installSpa) calls installFaults on its own; express.js hands it the
// errors it answers. It serves faults-watch.js and faults.js, passes /api/family/faults/… on to the Hub with the app's own
// token, and tells the Hub about the errors of this server with the request that was being answered. While the Hub is off
// they wait in <data>/faults-outbox.jsonl. HOARD_FAULTS=0 leaves it out. ESM, Node 18+, no npm dependencies.

import { AsyncLocalStorage } from "node:async_hooks";
import { randomUUID } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { status as familyStatus } from "../hoard-link.js";

export const ROUTE = "/api/family/faults";
export const WATCH_PATH = "/api/family/faults-watch.js";
export const FAULTS_SCRIPT_PATH = "/api/family/faults.js";
export const FAULTS_PUBLIC_PATHS = Object.freeze([WATCH_PATH, FAULTS_SCRIPT_PATH]);
const TAG = `<script src="${WATCH_PATH}"></script>`;
const HERE = path.dirname(fileURLToPath(import.meta.url));
const MAX_REPORT = 24 * 1024 * 1024;
const MAX_OUTBOX = 24 * 1024 * 1024;
/** An answer that says that something is switched off is an answer, not a fault of the app. */
const AWAY = /unavailable|not_running|not_built|app_away|offline|no_model|not_configured|hub_|faustus_/i;
const SKIP = /(^|\/)(node_modules|hoard-commons)\/|(^|\/)hoard-link\.js$/;
const QUIET = new Set(["AbortError", "ECONNRESET", "EPIPE", "ERR_STREAM_PREMATURE_CLOSE", "ERR_HTTP_HEADERS_SENT"]);
const asking = new AsyncLocalStorage();
const sites = new Set();
const cut = (value, limit) => { const s = String(value ?? ""); return s.length > limit ? s.slice(0, limit) + "…" : s; };
const hide = (text) => text.replace(/("[^"]*(?:token|secret|password|api_?key)[^"]*"\s*:\s*)"[^"]*"/gi, '$1"…"');

/** The frames of a stack that are in `folder`, the deepest last (as the Python twin gives them). */
export function framesOf(stack, folder) {
  const out = [];
  for (const line of String(stack || "").split("\n")) {
    const m = /^\s*at (?:(.*?) \()?(?:file:\/\/)?(.+?):(\d+):\d+\)?$/.exec(line);
    if (!m) continue;
    let file = m[2]; try { file = m[2].includes("%") ? decodeURIComponent(m[2]) : m[2]; } catch { /* as it came */ }
    if (process.platform === "win32") file = file.replace(/^\/(?=[A-Za-z]:)/, "");
    const name = path.relative(folder, file).split(path.sep).join("/");
    if (name.startsWith("..") || path.isAbsolute(name) || SKIP.test(name) || file.startsWith("node:")) continue;
    out.unshift({ file: name, line: Number(m[3]), func: (m[1] || "").replace(/^async /, "").replace(/^Object\./, "") });
  }
  return out.slice(-12);
}

/** The commit a checkout is on, without running git. */
export function commitOf(folder) {
  try {
    let git = path.join(folder, ".git");
    if (fs.statSync(git).isFile()) git = path.resolve(folder, fs.readFileSync(git, "utf8").split(":").slice(1).join(":").trim());
    const head = fs.readFileSync(path.join(git, "HEAD"), "utf8").trim();
    if (!head.startsWith("ref:")) return head;
    const name = head.slice(4).trim(); const shared = path.join(git, "commondir");
    const common = fs.existsSync(shared) ? path.resolve(git, fs.readFileSync(shared, "utf8").trim()) : git;
    for (const place of [git, common]) if (fs.existsSync(path.join(place, name))) return fs.readFileSync(path.join(place, name), "utf8").trim();
    return fs.readFileSync(path.join(common, "packed-refs"), "utf8").split("\n").find((row) => row.endsWith(` ${name}`))?.split(" ")[0] || "";
  } catch { return ""; }
}

class Site {
  constructor({ app, folder, manifest, transport }) {
    Object.assign(this, { app, folder, manifest, transport, commit: commitOf(folder), started: Date.now() / 1000, pending: new Map(), timer: null, busy: false });
  }

  who() { return this.app || familyStatus().app || String(this.manifest.id || ""); }

  version() { return { version: String(this.manifest.version || ""), commit: this.commit, started: this.started }; }

  outbox() { const { tokenFile } = familyStatus(); return path.join(tokenFile ? path.dirname(tokenFile) : path.join(os.homedir(), ".hoard-link", this.who() || "app"), "faults-outbox.jsonl"); }

  async ask(method, where, body, timeout = 12000) {
    const { tokenFile, app, hub } = familyStatus(); let token = "";
    try { token = tokenFile ? fs.readFileSync(tokenFile, "utf8").replace(/^\uFEFF/, "").trim() : ""; } catch { token = ""; }
    try {
      const answer = await this.transport(`${hub}/api/faults${where}`, { method, redirect: "manual", signal: AbortSignal.timeout(timeout), ...(body === undefined ? {} : { body: JSON.stringify(body) }),
        headers: { "User-Agent": "hoard-link", "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}`, ...(app ? { "X-Hoard-App": app } : {}) } : {}) } });
      return [answer.status, await answer.json().catch(() => null)];
    } catch { return [0, null]; }
  }

  /** Give it to the Hub, or leave it in the outbox: null says that it waits there. */
  async deliver(where, body, timeout) {
    const whole = { ...body, app: this.who(), app_name: String(this.manifest.name || ""), version: this.version() };
    const [status, answer] = await this.ask("POST", where, whole, timeout);
    if (status && status < 500 && answer) { await this.flushOutbox(); return answer; }
    try {
      const box = this.outbox(); const line = JSON.stringify({ path: where, body: whole }) + "\n"; fs.mkdirSync(path.dirname(box), { recursive: true });
      if ((fs.existsSync(box) ? fs.statSync(box).size : 0) + line.length < MAX_OUTBOX) fs.appendFileSync(box, line);
    } catch { /* nowhere to keep it */ }
    return null;
  }

  async flushOutbox() {
    const box = this.outbox(); if (this.busy || !fs.existsSync(box)) return; this.busy = true;
    try {
      const rows = fs.readFileSync(box, "utf8").split("\n").filter(Boolean); fs.unlinkSync(box); let left = [];
      for (let i = 0; i < rows.length; i += 1) {
        let row; try { row = JSON.parse(rows[i]); } catch { continue; }
        const [status] = await this.ask("POST", row.path, row.body); if (!status || status >= 500) { left = rows.slice(i); break; }
      }
      if (left.length) fs.appendFileSync(box, left.join("\n") + "\n");
    } catch { /* the next one tries again */ } finally { this.busy = false; }
  }

  /** An error of the server; the same one is told once, with how many times. */
  saw(error, asked = asking.getStore() || null, message = "") {
    if (error) {
      if (error.__hoardFault || QUIET.has(error.name) || QUIET.has(error.code)) return;
      try { Object.defineProperty(error, "__hoardFault", { value: true }); } catch { /* frozen */ }
    }
    const found = error ? framesOf(error.stack, this.folder) : []; if (error && !found.length && !asked) return;
    const name = error ? error.name || "Error" : `HTTP ${asked?.status || 500}`;
    const event = { kind: "server", name, message: cut(error ? error.message ?? error : message, 600), frames: found, at: Date.now() / 1000, times: 1, ...(error ? { trace: cut(error.stack, 6000) } : {}) };
    if (asked) {
      asked.told = true; const { req } = asked; const route = req.route?.path && typeof req.route.path === "string" ? (req.baseUrl || "") + req.route.path : ""; const sent = req.body && typeof req.body === "object" && !Buffer.isBuffer(req.body) && Object.keys(req.body).length ? hide(cut(JSON.stringify(req.body), 16000)) : "";
      const url = String(req.originalUrl || req.url || ""); event.request = { method: req.method, path: url.split("?")[0], ...(url.includes("?") ? { query: cut(url.split("?").slice(1).join("?"), 600) } : {}), ...(route ? { route } : {}), ...(sent ? { body: sent } : {}), ...(asked.status ? { status: asked.status } : {}) };
    }
    const key = `${name}|${event.message.slice(0, 200)}|${found.at(-1)?.func}|${event.request?.route || event.request?.path}`; const same = this.pending.get(key);
    if (same) same.times += 1; else if (this.pending.size < 40) this.pending.set(key, event);
    if (!this.timer) { this.timer = setTimeout(() => { this.timer = null; const events = [...this.pending.values()]; this.pending.clear(); if (events.length) this.deliver("/seen", { events }).catch(() => {}); }, 800); this.timer.unref?.(); }
  }
}

/** An error a request ended in, from whoever answers it (installErrorHandlers does). */
export function sawError(error, req = null) {
  const asked = asking.getStore() || (req ? { req } : null); for (const site of sites) if (!asked?.site || asked.site === site) { try { site.saw(error, asked); } catch { /* never an error about an error */ } }
}

export function injectWatch(html) {
  const text = Buffer.isBuffer(html) ? html.toString("utf8") : String(html); if (text.includes(WATCH_PATH) || !enabled()) return text;
  const found = /<head(\s[^>]*)?>/i.exec(text); return found ? text.slice(0, found.index + found[0].length) + TAG + text.slice(found.index + found[0].length) : text;
}
export const enabled = () => !["0", "false", "no", "off"].includes(String(process.env.HOARD_FAULTS ?? "1").trim().toLowerCase());

const said = (text) => { try { const d = JSON.parse(text); const v = d?.error || d?.detail || d?.message || text; return cut(typeof v === "object" ? v.message || JSON.stringify(v) : v, 300); } catch { return cut(text, 300); } };
function readBody(req) {
  if (req.body && typeof req.body === "object" && !Buffer.isBuffer(req.body) && (Object.keys(req.body).length || req.readableEnded)) return Promise.resolve(req.body);
  if (Buffer.isBuffer(req.body) || typeof req.body === "string") return Promise.resolve(JSON.parse(String(req.body)));
  return new Promise((resolve, reject) => {
    const chunks = []; let size = 0;
    req.on("data", (c) => { size += c.length; if (size > MAX_REPORT) { reject(Object.assign(new Error("The report is too large."), { status: 413 })); req.destroy(); } else chunks.push(c); });
    req.on("end", () => { try { resolve(JSON.parse(Buffer.concat(chunks).toString("utf8"))); } catch { reject(Object.assign(new Error("Invalid JSON."), { status: 400 })); } }); req.on("error", reject);
  });
}
/** Our middleware goes in front of what the app already had: a body parser with a small limit would refuse a report. */
function toFront(app, count) {
  let stack = app?._router?.stack; if (!stack) { try { stack = app?.router?.stack; } catch { stack = null; } }
  if (!Array.isArray(stack) || stack.length <= count) return; const at = stack.findIndex((layer) => !["query", "expressInit"].includes(layer.name)); if (at >= 0 && at < stack.length - count) stack.splice(at, 0, ...stack.splice(stack.length - count));
}

export function installFaults(app, { app: appId = "", folder = process.cwd(), manifest = {}, fetch: transport = globalThis.fetch } = {}) {
  app.locals ||= {}; if (app.locals.hoardFaults || !enabled() || typeof app.use !== "function") return app.locals.hoardFaults || null;
  const site = app.locals.hoardFaults = new Site({ app: appId, folder: path.resolve(folder), manifest, transport }); sites.add(site);
  const file = (name) => (req, res) => { let text = ""; try { text = fs.readFileSync(path.join(HERE, name), "utf8"); } catch { return res.status(404).end(); } res.setHeader("Cache-Control", "no-cache"); res.setHeader("Content-Type", "application/javascript; charset=utf-8"); return res.end(text); };
  const answer = (res, status, body) => { res.statusCode = status; res.setHeader("Cache-Control", "no-store"); res.setHeader("Content-Type", "application/json; charset=utf-8"); res.end(JSON.stringify(body)); };
  app.use(function hoardFaults(req, res, next) {
    const url = String(req.originalUrl || req.url || ""); const where = url.split("?")[0];
    if (!where.startsWith(`${ROUTE}/`)) {
      const family = where.startsWith("/api/family/");               // shared code or the app's own: only when it breaks
      if ((family && /\.(js|css|woff2)$/.test(where)) || typeof res.once !== "function") return next();
      const asked = { site, req, status: 0 }; const chunks = []; const { write, end } = res; const keep = (c) => { if (res.statusCode >= 500 && c && typeof c !== "function" && chunks.length < 3) chunks.push(Buffer.isBuffer(c) ? c.subarray(0, 600).toString("utf8") : String(c).slice(0, 600)); };
      res.write = function (chunk, ...rest) { keep(chunk); return write.call(this, chunk, ...rest); }; res.end = function (chunk, ...rest) { keep(chunk); return end.call(this, chunk, ...rest); };
      res.once("finish", () => { asked.status = res.statusCode; const text = chunks.join(""); if (asked.status >= 500 && !asked.told && (asked.status === 500 || (!family && !AWAY.test(text)))) { try { site.saw(null, asked, said(text)); } catch { /* same */ } } });
      return asking.run(asked, next);
    }
    const what = where.slice(ROUTE.length + 1);
    if (req.method === "GET" && what === "version") return answer(res, 200, site.version());
    if (req.method === "GET" && what === "here") {
      const query = new URLSearchParams({ app: site.who(), commit: site.commit, screen: String(new URL(url, "http://x").searchParams.get("screen") || "").slice(0, 300) });
      return void site.ask("GET", `/here?${query}`, undefined, 5000).then(([status, body]) => { if (status === 200 && body) site.flushOutbox(); answer(res, 200, status === 200 && body ? body : { ok: false, fixed: [], watching: [] }); });
    }
    if (req.method !== "POST" || !["report", "seen", "told", "still", "forget"].includes(what)) return answer(res, 404, { error: "Not found.", code: "not_found" });
    return void readBody(req).then(async (body) => {
      if (!body || typeof body !== "object") return answer(res, 400, { ok: false, code: "invalid_json", error: "Invalid JSON." });
      if (what === "report") body.id ||= `f_${randomUUID().replace(/-/g, "").slice(0, 12)}`;
      const got = await site.deliver(`/${what}`, body, what === "report" ? 25000 : 8000);
      return got ? answer(res, got.ok === false ? got.status || 400 : 200, got) : answer(res, 202, { ok: true, waiting: true, id: body.id });
    }).catch((error) => answer(res, error.status || 400, { ok: false, error: error.message }));
  });
  toFront(app, 1);
  app.get(WATCH_PATH, file("faults-watch.js")); app.get(FAULTS_SCRIPT_PATH, file("faults.js"));
  if (sites.size === 1) {
    const old = console.error; console.error = function (...args) { old.apply(this, args); const error = args.find((a) => a instanceof Error); if (error) sawError(error); };
    process.on("uncaughtExceptionMonitor", (error) => { for (const s of sites) { try { const event = { kind: "server", name: error?.name || "Error", message: cut(error?.message, 600), frames: framesOf(error?.stack, s.folder), trace: cut(error?.stack, 6000), at: Date.now() / 1000, times: 1, crash: true }; if (event.frames.length) { const box = s.outbox(); fs.mkdirSync(path.dirname(box), { recursive: true }); fs.appendFileSync(box, JSON.stringify({ path: "/seen", body: { events: [event], app: s.who(), app_name: String(s.manifest.name || ""), version: s.version() } }) + "\n"); } } catch { /* it is ending anyway */ } } });
  }
  return site;
}
