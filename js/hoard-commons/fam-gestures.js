// fam-gestures.js — the Node twin of hoard_link/fam_gestures.py: the look and the three gestures of the family in every
// page an Express Hoard serves (docs/commons/gestures.md). installSpa calls installGestures on its own; an app that
// serves its pages without it calls installGestures(app, { root }) and passes its HTML through injectGestures.
// ESM, Node 18+, no npm dependencies.

import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { Readable } from "node:stream";
import { fileURLToPath } from "node:url";
import { modelQueue, status as familyStatus } from "../hoard-link.js";
import { FAULTS_PUBLIC_PATHS, injectWatch, installFaults } from "./fam-faults.js";
import { installModelq } from "./fam-modelq.js";

export const SCRIPT_PATH = "/api/family/gestures.js";
export const WORLD_PATH = "/api/family/world.js";
export const FAST_PATH = "/api/family/fast.js";
export const MOTION_PATH = "/api/family/motion.js";
export const PLAYER_PATH = "/api/family/player.js";
export const THEME_PATH = "/api/family/theme.css";
export const PLACE_PATH = "/api/family/place.js";
export const MODELQ_PATH = "/api/family/modelq.js";
export const INFO_PATH = "/api/family/gestures/info";
/** Two versions of a thing, one against the other: what changed and <hoard-compare> (docs/commons/compare.md). */
export const COMPARE_PATHS = Object.freeze(Object.fromEntries(["compare.js", "compare-view.js", "compare-mesh.js", "compare-solid.js", "compare-slides.js", "compare-sound.js", "compare-wave.js", "compare-pages.js", "compare-film.js", "embed.js"].map((name) => ["/api/family/" + name, name])));
/** Hold and talk (docs/commons/talk.md): the window and the part that runs in the audio thread. */
export const VOICE_PATHS = Object.freeze({ "/api/family/voice.js": "voice.js", "/api/family/voice-mic.js": "voice-mic.js", "/api/family/offline.js": "offline.js" });
export const FONTS_PATH = "/api/family/fonts/";
export const HUB_PATH = "/api/family/hub";
export const FONTS = Object.freeze(["radio-canada.woff2", "literata.woff2", "literata-italic.woff2"]);
/** What a session guard may let through before the page has its cookie: files that say nothing about the person. */
export const GESTURES_PUBLIC_PATHS = Object.freeze([SCRIPT_PATH, MOTION_PATH, FAST_PATH, PLAYER_PATH, WORLD_PATH, PLACE_PATH, ...Object.keys(COMPARE_PATHS), ...Object.keys(VOICE_PATHS), THEME_PATH, INFO_PATH, MODELQ_PATH, ...FONTS.map((name) => FONTS_PATH + name), ...FAULTS_PUBLIC_PATHS]);
/** The Hub's routes the page may reach through the app (the same ones as the Python twin). */
export const GET_ALLOWED = /^\/api\/(apps|open|arrival|find|(can|compare|things|materials|embeds|tray|night|proposals|world|places|matters|capture|listen|shortcuts|talk|prose)(\/.*)?)$/;
export const POST_ALLOWED = /^\/api\/(can|can\/.*|search|find|find\/(picked|which)|open|arrival\/back|compare|apps\/[^/]+\/open|things\/refresh|materials\/(convert|convert\/resume|redo)|shortcuts\/(run|decide|write)|tray\/.*|night\/.*|proposals\/.*|capture\/.*|prose\/.*|world\/.*|listen(\/.*)?|talk\/.*|places(\/open)?)$/;
const HERE = path.dirname(fileURLToPath(import.meta.url));
const TAG = `<script type="module" src="${SCRIPT_PATH}"></script>`;
/** Routes that answer bytes (an image, a sound), where only the status can say that there are none. */
export const FILES = /\/(asset|thumb|material|file|preview\.png|later)(\/|$)/;
const MAX_BODY = 90 * 1024 * 1024;
const PASS = ["content-type", "content-length", "content-range", "accept-ranges", "content-disposition", "cache-control", "etag", "last-modified"];

const read = (name, encoding = "utf8") => { try { return fs.readFileSync(path.join(HERE, name), encoding); } catch { return null; } };

/** The folder of `findManifest`; `start` itself without one. */
export function manifestFolder(start) {
  let dir = path.resolve(start || ".");
  for (let i = 0; i < 6; i += 1) { if (fs.existsSync(path.join(dir, "faustus-plugin.json"))) return dir; if (path.dirname(dir) === dir) break; dir = path.dirname(dir); }
  return path.resolve(start || ".");
}

export function findManifest(start) {
  let dir = path.resolve(start || ".");
  for (let i = 0; i < 6; i += 1) {
    const file = path.join(dir, "faustus-plugin.json");
    if (fs.existsSync(file)) { try { return JSON.parse(fs.readFileSync(file, "utf8").replace(/^\uFEFF/, "")); } catch { return {}; } }
    const parent = path.dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  return {};
}

export function describe(manifest = {}, { app = "", name = "", things = false, hub = HUB_PATH } = {}) {
  const open = (manifest["x-family"]?.open || []).filter((r) => r && r.uri && r.path && !r.locator).map((r) => ({ uri: String(r.uri), path: String(r.path) }));
  return { ok: true, app: app || String(manifest.id || ""), name: String(manifest.name || name || app), hub, things, open };
}

/** `html` (string or Buffer) with the watcher of faults first in its head and the module before `</body>` (or at the end);
 * a page that already loads one of them keeps it where it is. */
export function injectGestures(html) {
  const text = injectWatch(html);
  if (text.includes(SCRIPT_PATH)) return text;
  const at = text.toLowerCase().lastIndexOf("</body>");
  return at < 0 ? text + TAG : text.slice(0, at) + TAG + text.slice(at);
}

function hasRoute(app, wanted) {
  let stack = app?._router?.stack;
  if (!stack) { try { stack = app?.router?.stack; } catch { stack = null; } }
  return (stack || []).some((layer) => layer?.route?.path === wanted);
}

function token() {
  const { tokenFile, app } = familyStatus();
  let value = "";
  try { value = tokenFile ? fs.readFileSync(tokenFile, "utf8").replace(/^\uFEFF/, "").trim() : ""; } catch { value = ""; }
  return value ? { Authorization: `Bearer ${value}`, ...(app ? { "X-Hoard-App": app } : {}) } : {};
}

function bodyOf(req) {
  if (Buffer.isBuffer(req.body)) return Promise.resolve(req.body);
  if (req.body && typeof req.body === "object" && (Object.keys(req.body).length || req.readableEnded)) return Promise.resolve(Buffer.from(JSON.stringify(req.body)));
  if (typeof req.body === "string") return Promise.resolve(Buffer.from(req.body));
  return new Promise((resolve, reject) => {
    const chunks = []; let size = 0;
    req.on("data", (c) => { size += c.length; if (size > MAX_BODY) { reject(Object.assign(new Error("too large"), { status: 413 })); req.destroy(); } else chunks.push(c); });
    req.on("end", () => resolve(Buffer.concat(chunks))); req.on("error", reject);
  });
}

/** Serve the module, the theme, its fonts and the way to the Hub. `root` is a folder at or below the manifest. */
export function installGestures(app, { root = process.cwd(), app: appId = "", name = "", fetch: transport = globalThis.fetch } = {}) {
  app.locals ||= {};
  if (app.locals.hoardGestures) return app.locals.hoardGestures;
  if (read("gestures.js") === null) return { installed: false, reason: "gestures.js is not in this copy of hoard-commons" };
  const manifest = findManifest(root);
  const send = (res, body, type, cache = "no-cache") => { res.setHeader("Cache-Control", cache); res.setHeader("Content-Type", type); res.end(body); };
  const marked = (req, res, body, type) => {
    const mark = `"${createHash("sha1").update(body).digest("hex").slice(0, 20)}"`; res.setHeader("ETag", mark);
    if (req.headers["if-none-match"] === mark) { res.setHeader("Cache-Control", "no-cache"); res.statusCode = 304; return res.end(); }
    return send(res, body, type);
  };
  app.get(SCRIPT_PATH, (req, res) => marked(req, res, read("gestures.js"), "application/javascript; charset=utf-8"));
  app.get(WORLD_PATH, (req, res) => marked(req, res, read("world.js") || "", "application/javascript; charset=utf-8"));
  app.get(PLAYER_PATH, (req, res) => marked(req, res, read("player.js") || "", "application/javascript; charset=utf-8"));
  app.get(FAST_PATH, (req, res) => marked(req, res, read("fast.js") || "", "application/javascript; charset=utf-8"));
  app.get(MOTION_PATH, (req, res) => marked(req, res, read("motion.js") || "", "application/javascript; charset=utf-8"));
  app.get(PLACE_PATH, (req, res) => marked(req, res, read("place.js") || "", "application/javascript; charset=utf-8"));
  app.get(MODELQ_PATH, (req, res) => marked(req, res, read("modelq.js") || "", "application/javascript; charset=utf-8"));
  installModelq(app);
  app.get(THEME_PATH, (req, res) => marked(req, res, read("hoard-theme.css") || "", "text/css; charset=utf-8"));
  for (const [at, file] of Object.entries({ ...COMPARE_PATHS, ...VOICE_PATHS })) app.get(at, (req, res) => marked(req, res, read(file) || "", "application/javascript; charset=utf-8"));
  app.get(INFO_PATH, (req, res) => send(res, JSON.stringify(describe(manifest, { app: appId || familyStatus().app || "", name, things: hasRoute(app, "/api/family/things/preview") })), "application/json", "no-store"));
  for (const file of FONTS) {
    app.get(FONTS_PATH + file, (req, res) => {
      const body = read(path.join("fonts", file), null);
      if (body === null) return res.status(404).json({ error: "Not found.", code: "not_found" });
      return send(res, body, "font/woff2", "public, max-age=2592000");
    });
  }
  const relay = async (req, res) => {
    const url = req.originalUrl || req.url; const target = url.slice(url.indexOf(HUB_PATH) + HUB_PATH.length); const where = target.split("?")[0];
    let clean = ""; try { clean = decodeURIComponent(where); } catch { clean = ".."; }
    if (!(req.method === "POST" ? POST_ALLOWED : GET_ALLOWED).test(where) || clean.includes("..")) return res.status(404).json({ ok: false, error: "Not found.", code: "not_found" });
    const headers = { "User-Agent": "hoard-link", ...token() };
    for (const h of ["range", "if-none-match", "accept-language"]) if (req.headers[h]) headers[h] = req.headers[h];
    Object.assign(headers, modelQueue.passing());
    try {
      const init = { method: req.method, headers, redirect: "manual", signal: AbortSignal.timeout(where.endsWith("/open") || where === "/api/search" || where.startsWith("/api/talk/") ? 90000 : 30000) };
      if (req.method === "POST") { init.body = await bodyOf(req); headers["Content-Type"] = req.headers["content-type"] || "application/json"; }
      const answer = await transport(familyStatus().hub + target, init);
      res.status(answer.status);
      for (const h of PASS) if (answer.headers.get(h) && !(h === "content-length" && answer.headers.get("content-encoding"))) res.setHeader(h, answer.headers.get(h));
      if (!answer.body) return res.end();
      const stream = Readable.fromWeb(answer.body);
      stream.on("error", () => res.destroy()); res.on("close", () => stream.destroy());
      return stream.pipe(res);
    } catch (error) {
      if (res.headersSent) return res.destroy();
      // an answer the page reads, not a failure: a Hub that is off must not fill the console of every app
      return res.status(error?.status || (FILES.test(where) ? 503 : 200)).json({ ok: false, reason: error?.status === 413 ? "too_large" : "hub_unavailable" });
    }
  };
  installFaults(app, { app: appId, folder: manifestFolder(root), manifest, fetch: transport });
  const under = new RegExp(`^${HUB_PATH}/`);
  app.get(under, relay); app.post(under, relay);
  app.locals.hoardGestures = { installed: true, script: SCRIPT_PATH, inject: true };
  return app.locals.hoardGestures;
}
