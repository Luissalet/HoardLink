// fam-offline.js — the Node twin of hoard_link/fam_offline.py: working without a connection, from the app's side
// (docs/commons/offline.md). Call installOffline(app, {...}) right after creating the app, before its routes: it serves the
// browser part, the service worker and the manifest, and answers only once to a request that is sent again.
// ESM, Node 18+, no npm dependencies.

import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { status as familyStatus } from "../hoard-link.js";

export const SCRIPT_PATH = "/api/family/offline.js";
export const WORKER_PATH = "/sw.js";
export const MANIFEST_PATH = "/manifest.webmanifest";
export const SHARE_PATH = "/share-in";
/** What a session guard may let through before the page has its cookie: files that say nothing about the person. */
export const OFFLINE_PUBLIC_PATHS = Object.freeze([SCRIPT_PATH, WORKER_PATH, MANIFEST_PATH]);
const HERE = path.dirname(fileURLToPath(import.meta.url));
const KEEP_ANSWERS = 2000, KEEP_MS = 30 * 86400e3, MAX_ANSWER = 256 * 1024;
const ICONS = [
  { src: "/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
  { src: "/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any maskable" },
];

export function script() { try { return fs.readFileSync(path.join(HERE, "offline.js"), "utf8"); } catch { return ""; } }
const etag = (body) => `"${createHash("sha1").update(body).digest("hex").slice(0, 20)}"`;

/** What names the cache of a build: the hash of its index.html, or `version` without one. */
export function buildMark(staticDir, version = "0") {
  if (staticDir) { try { return createHash("sha256").update(fs.readFileSync(path.join(staticDir, "index.html"))).digest("hex").slice(0, 12); } catch { /* no build here */ } }
  return version;
}

/** The text of /sw.js. `reads` and `sends` are regular expressions of whole paths (texts or RegExp), without the query. */
export function worker({ name, prefix, mark, reads = [], sends = [], share = null, shell = ["/"] }) {
  const own = createHash("sha1").update(script()).digest("hex").slice(0, 10);
  const text = (p) => p instanceof RegExp ? p.source.replace(/^\^/, "").replace(/(^|[^\\])\$$/, "$1").replace(/\\\//g, "/") : String(p);
  const config = { mark: `${mark}-${own.slice(0, 6)}`, prefix, shell, reads: reads.map(text), sends: sends.map(text) };
  if (share) config.share = { at: share.at || SHARE_PATH, to: share.to, then: share.then || "/" };
  return `// Service worker of ${String(name).replace(/\n/g, " ")}. What it keeps and what may leave later is said by the app; how, in /api/family/offline.js.
importScripts("/api/family/offline.js?v=${own}");
hoardOffline.serve(${JSON.stringify(config, null, 1)});
`;
}

export function manifest({ name, shortName = "", theme = "#1b1c1e", background = "#1b1c1e", icons = [], startUrl = "/", lang = "es", share = null, shortcuts = [] }) {
  const out = { name, short_name: shortName || name, id: startUrl, start_url: startUrl, scope: "/", display: "standalone", background_color: background, theme_color: theme, lang,
    icons: icons.length ? icons : ICONS };
  if (share) {
    out.share_target = { action: share.at || SHARE_PATH, method: "POST", enctype: "multipart/form-data", params: { title: "title", text: "text", url: "url",
      files: [{ name: "files", accept: share.accept || ["image/*", "audio/*", "video/*", "application/pdf", "text/*", "*/*"] }] } };
  }
  if (shortcuts.length) out.shortcuts = shortcuts;
  return out;
}

/** When the person did it, for a request that may have waited hours for a connection; null when it says nothing. */
export function didAt(req) {
  const said = req.headers?.["x-hoard-did-at"], when = said ? new Date(said) : null;
  return when && !Number.isNaN(when.getTime()) ? new Date(Math.min(when.getTime(), Date.now())) : null;
}

/** The id of a request, or "": 8 to 64 letters, digits, dots or dashes. */
export function validId(value) {
  const text = String(value ?? "").trim();
  return /^[A-Za-z0-9._-]{8,64}$/.test(text) ? text : "";
}

/** The answers already given to requests with an id (see the Python twin). */
export class Once {
  constructor(file = "", { keep = KEEP_ANSWERS } = {}) { this.file = file; this.keep = keep; this.busy = new Set(); this.answers = null; this.lines = 0; }

  load() {
    if (this.answers) return this.answers;
    this.answers = new Map();
    let lines = [];
    try { lines = this.file ? fs.readFileSync(this.file, "utf8").split("\n").filter(Boolean) : []; } catch { /* nothing kept yet */ }
    for (const line of lines) {
      try { const [key, at, status, kind, body] = JSON.parse(line); this.answers.delete(key); this.answers.set(key, [at, status, kind, body]); } catch { /* cut short by a power loss */ }
    }
    this.lines = lines.length;
    this.trim();
    return this.answers;
  }

  trim() {
    const oldest = (Date.now() - KEEP_MS) / 1000;
    for (const [key, row] of this.answers) { if (this.answers.size <= this.keep && row[0] >= oldest) break; this.answers.delete(key); }
  }

  /** null (do it), "busy" (the first one is still running) or the kept {status, kind, body}. */
  begin(key) {
    const row = this.load().get(key);
    if (row) return { status: row[1], kind: row[2], body: row[3] };
    if (this.busy.has(key)) return "busy";
    this.busy.add(key);
    return null;
  }

  finish(key, status = 0, kind = "application/json", body = "") {
    this.busy.delete(key);
    if (!(status >= 200 && status < 300)) return;
    const rows = this.load();
    rows.set(key, [Date.now() / 1000, status, kind, body.length <= MAX_ANSWER ? body : '{"ok": true}']);
    this.trim();
    if (!this.file) return;
    try {
      fs.mkdirSync(path.dirname(this.file), { recursive: true });
      if (this.lines > 2 * this.keep) {
        fs.writeFileSync(this.file + ".new", [...rows].map(([k, v]) => JSON.stringify([k, ...v]) + "\n").join(""));
        fs.renameSync(this.file + ".new", this.file);
        this.lines = rows.size;
      } else { fs.appendFileSync(this.file, JSON.stringify([key, ...rows.get(key)]) + "\n"); this.lines += 1; }
    } catch { /* the answer is still known until this process ends */ }
  }

  middleware() {
    return (req, res, next) => {
      const id = ["GET", "HEAD", "OPTIONS"].includes(req.method) ? "" : validId(req.headers["x-hoard-once"]);
      if (!id) return next();
      const key = `${id} ${String(req.originalUrl || req.url).split("?")[0]}`, known = this.begin(key);
      if (known) {
        const { status, kind, body } = known === "busy" ? { status: 425, kind: "application/json", body: '{"ok": false, "error": "still working on it", "code": "busy"}' } : known;
        res.writeHead(status, { "Content-Type": kind, "Content-Length": Buffer.byteLength(body), "X-Hoard-Again": "1" });
        req.resume?.();
        return res.end(body);
      }
      const chunks = [], { write, end } = res;
      let size = 0, kept = false;
      const take = (chunk, encoding) => { if (chunk && typeof chunk !== "function") { const piece = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk, typeof encoding === "string" ? encoding : "utf8"); size += piece.length; if (size <= MAX_ANSWER) chunks.push(piece); } };
      res.write = (chunk, ...rest) => { take(chunk, rest[0]); return write.call(res, chunk, ...rest); };
      res.end = (chunk, ...rest) => {
        take(chunk, rest[0]);
        kept = true;
        this.finish(key, res.statusCode, String(res.getHeader("content-type") || "application/json"), size > MAX_ANSWER || res.getHeader("content-encoding") ? '{"ok": true}' : Buffer.concat(chunks).toString("utf8"));
        return end.call(res, chunk, ...rest);
      };
      res.once("close", () => { if (!kept) this.finish(key); });
      return next();
    };
  }
}

export function installOffline(app, { name, shortName = "", prefix = "", theme, background, icons = [], startUrl = "/", lang = "es", staticDir = "", version = "0",
  reads = [], sends = [], share = null, shell = ["/"], shortcuts = [], dataDir = "" } = {}) {
  const family = familyStatus?.() || {};
  const cache = prefix || String(family.app || "") || String(name).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "hoard";
  const shown = JSON.stringify(manifest({ name, shortName, icons, startUrl, lang, share, shortcuts, ...(theme ? { theme } : {}), ...(background ? { background } : {}) }));
  app.get(SCRIPT_PATH, (req, res) => {
    const body = script(), mark = etag(body);
    res.set({ "Cache-Control": "no-cache", ETag: mark });
    return req.headers["if-none-match"] === mark ? res.status(304).end() : res.type("application/javascript").send(body);
  });
  app.get(WORKER_PATH, (req, res) => res.set({ "Service-Worker-Allowed": "/", "Cache-Control": "no-cache" }).type("application/javascript")
    .send(worker({ name, prefix: cache, mark: buildMark(staticDir, version), reads, sends, share, shell })));
  app.get(MANIFEST_PATH, (req, res) => res.set("Cache-Control", "no-cache").type("application/manifest+json").send(shown));
  const folder = dataDir || family.dataDir || family.data_dir || "", once = new Once(folder ? path.join(folder, "sent-once.jsonl") : "");
  app.use(once.middleware());
  return once;
}
