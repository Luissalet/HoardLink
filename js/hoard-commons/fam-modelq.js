// fam-modelq.js — what a Node app says when it asks the language model for something, and what it is told while it waits: the
// twin of hoard_link/modelq.py (docs/commons/model-queue.md). installGestures (and so installSpa) calls installModelq on its
// own; from then on, what the page asks after a click or a key is asked for a person, and what the app does by itself waits.
//
//   import { task, modelHeaders } from "./hoard-commons/fam-modelq.js";
//   await task({ task: "beta-reader", need: "night", work: "p_1" }, () => chat({ messages }));      // whatever is called inside
//   await fetch(url, { method: "POST", headers: modelHeaders({ task: "ocr-fix" }), body });          // with a client of one's own
// ESM, Node 18+, no npm dependencies.

import { randomBytes } from "node:crypto";
import { modelQueue as Q, status as familyStatus } from "../hoard-link.js";

export const NEEDS = Q.NEEDS;
export const WAITS_PATH = "/api/family/model/waits";
export const CANCEL_PATH = "/api/family/model/cancel";
const PART = /^[a-z][a-z_-]{1,23}$/;

/** `work()` with what its calls to the model are for: `{ task, need, due, work, fresh, title, turn }`. */
export function task(said, work) {
  if (said?.need !== undefined && !NEEDS.includes(said.need)) throw new RangeError(`need is one of ${NEEDS.join(", ")}`);
  return Q.store.run({ ...Q.store.getStore(), ...Object.fromEntries(Object.entries(said || {}).filter(([, v]) => v !== undefined && v !== null && v !== "")) }, work);
}
/** Somebody has just asked for this where there is no page (a voice, a message) and waits for it. */
export const personTurn = (how, work) => task({ need: "person", turn: Q.newTurn(how, familyStatus().app) }, work);
/** What goes on after the person has been answered. */
export const nobody = (work) => { const { turn, need, ...rest } = Q.store.getStore() || {}; return Q.store.run({ ...rest, need: "back" }, work); };
/** The headers of a call to the model with a client of one's own. */
export const modelHeaders = (said = {}) => Q.headers(said, familyStatus().app);

/** `/api/chapters/3/summary` is `chapters-summary`: a name for a function that gave itself none. */
export const nameOf = (where) => String(where).toLowerCase().split("/").filter((p) => PART.test(p) && !["api", "agent", "call", "ui"].includes(p)).slice(-3).join("-").replaceAll("_", "-").slice(0, 60);

function understood(headers, where) {
  const out = { where: nameOf(where), auto: `r_${randomBytes(6).toString("hex")}` }; const need = String(headers["x-hoard-class"] || "").trim().toLowerCase();
  if (Q.TURN.test(headers["x-hoard-turn"] || "")) out.turn = headers["x-hoard-turn"];
  if (NEEDS.includes(need)) out.need = need; else if (!headers["x-hoard-turn"] && headers["sec-fetch-mode"] && ["empty", undefined, ""].includes(headers["sec-fetch-dest"])) out.need = "sight";
  if (headers["x-hoard-work"]) out.work = String(headers["x-hoard-work"]).slice(0, 200);
  return out;
}

/** What the app asks the model with `fetch` goes with who waits for it too, without a line of code: only what goes to the queue. */
export function watchFetch() {
  const plain = globalThis.fetch; if (typeof plain !== "function" || plain.hoardModelq) return;
  const marked = function (input, init) {
    try {
      const url = new URL(typeof input === "object" && input && "url" in input ? input.url : input); const base = Q.known();
      if (base && url.origin === new URL(base).origin && String(init?.method || input?.method || "GET").toUpperCase() === "POST") {
        const headers = new Headers(init?.headers || input?.headers); if (!headers.has("X-Hoard-App")) for (const [k, v] of Object.entries(modelHeaders())) headers.set(k, v);
        init = { ...init, headers };
      }
    } catch { /* it goes as it was */ }
    return plain.call(this, input, init);
  };
  marked.hoardModelq = true; globalThis.fetch = marked;
}

/** In front of the app's routes: each request is attended knowing who waits for it, and the page can see what waits and stop it. */
export function installModelq(app) {
  app.locals ||= {}; if (app.locals.hoardModelq || typeof app.use !== "function") return; app.locals.hoardModelq = true; watchFetch();
  const answer = (res, status, body) => { res.statusCode = status; res.setHeader("Cache-Control", "no-store"); res.setHeader("Content-Type", "application/json; charset=utf-8"); res.end(JSON.stringify(body)); };
  app.use(function hoardModelq(req, res, next) {
    const where = String(req.originalUrl || req.url || "").split("?")[0];
    if (where === WAITS_PATH && req.method === "GET") return answer(res, 200, { ok: true, waits: Q.waits(), now: Date.now() / 1000 });
    if (where === CANCEL_PATH && req.method === "POST") {
      const parts = []; const go = (body) => { const done = Q.cancel(String(body?.ticket || "")); answer(res, done ? 200 : 404, done ? { ok: true } : { ok: false, error: "unknown ticket" }); };
      if (req.body && typeof req.body === "object" && !Buffer.isBuffer(req.body)) return go(req.body);
      req.on("data", (c) => parts.push(c)); return void req.on("end", () => { let body = null; try { body = JSON.parse(Buffer.concat(parts).toString("utf8")); } catch { /* unknown ticket */ } go(body); });
    }
    return Q.store.run(understood(req.headers || {}, where), next);
  });
  let stack = app._router?.stack; if (!stack) { try { stack = app.router?.stack; } catch { stack = null; } }
  if (Array.isArray(stack) && stack.length > 1) { const at = stack.findIndex((layer) => !["query", "expressInit"].includes(layer.name)); if (at >= 0 && at < stack.length - 1) stack.splice(at, 0, stack.pop()); }
}
