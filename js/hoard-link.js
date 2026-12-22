// hoard-link.js — the family client for Node apps (ESM, no dependencies).
//
// The Node counterpart of `hoard_link.family` (Python): emit events to the
// hub's bus, call other apps' tools through the hub with this app's own
// token, and report the family block in /api/health. Copy this file into
// the app (server/hoard-link.js) — it is vendored like the Python package,
// and `scripts/sync_vendored.py` in the HoardLink repository refreshes
// every copy.
//
//   import * as family from "./hoard-link.js";
//   family.configure({ app: "links", dataDir: DATA_DIR });
//   family.emit("links.watch.new", { id, title, url });          // fire and forget
//   const r = await family.call("hypatia", "cards_suggest", { text });
//   const a = await family.chat({ messages: [{ role: "user", content: "..." }], json: true });  // the local model, via the hub
//   res.json({ service: "links-hoard", hoard_link: family.healthBlock() });
//
// Where the hub is: HOARD_HUB_URL, else the `url` file the hub writes in
// HOARD_HUB_DATA_DIR or in a sibling `HoardLink/data/`, else :8810.
// Events are hints: when the hub is down they are dropped and counted,
// never thrown. HOARD_EVENTS=0 turns emission off.
//
// Models: chat() and linkStatus() use the hub's own Hoard Link (0.6) over
// HTTP, so a Node app gets the same model resolution, GPU lease and
// reasoning effort as the Python apps. They never throw: "no model",
// "timed out" and "hub down" come back as { ok: false, error }.

import { randomBytes } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";
import { AsyncLocalStorage } from "node:async_hooks";
import { randomUUID } from "node:crypto";
import { fileURLToPath } from "node:url";

export const FAMILY_VERSION = "0.8.2";
const DEFAULT_URL = "http://127.0.0.1:8810";
/** The folder this file is installed in, `<app>/server`; the Hub's app host says it when it lends its own copy (host_worker.mjs). */
const INSTALL_DIR = globalThis[Symbol.for("hoard.installed")] || path.dirname(fileURLToPath(import.meta.url));
export const TRACE_HEADER = "X-Hoard-Trace";
const ROOT_PARENT = "0".repeat(32);
const traceContext = new AsyncLocalStorage();

/** Who waits for each call to the model (hoard-commons/fam-modelq.js, docs/commons/model-queue.md). One for the whole process. */
export const modelQueue = (globalThis[Symbol.for("hoard.modelq")] ||= {
  NEEDS: ["person", "sight", "due", "back", "night"], TURN: /^[a-z0-9-]{1,20}\.[a-z0-9._-]{1,60}\.\d{9,11}\.[A-Za-z0-9]{6,40}$/, store: new AsyncLocalStorage(), calls: new Map(),
  newTurn(how = "page", app = "") { return `${String(how).toLowerCase().replace(/[^a-z0-9-]+/g, "-").slice(0, 20) || "page"}.${String(app || "app").toLowerCase().replace(/[^a-z0-9_-]+/g, "-")}.${Math.floor(Date.now() / 1000)}.${randomBytes(4).toString("hex")}`; },
  said(more = {}) { const { where, auto, ...c } = { ...this.store.getStore(), ...Object.fromEntries(Object.entries(more).filter(([, v]) => v !== undefined && v !== null && v !== "")) }; if (where && !c.task) c.task = where; if (auto && !c.work) c.work = auto; return c; },
  need(c = this.said()) {
    if (c.turn && (!c.need || c.need === "person")) return Date.now() / 1000 - Number(c.turn.split(".")[2]) <= 900 ? "person" : "sight";
    return c.need === "person" ? "sight" : c.need || (c.due ? "due" : "back");
  },
  headers(more, app) {
    const c = this.said(more); const plain = (v) => String(v).replace(/[^\x20-\x7e]/g, "").slice(0, 200);
    return Object.fromEntries(Object.entries({ "X-Hoard-App": app, "X-Hoard-For": c.task, "X-Hoard-Class": c.need, "X-Hoard-Turn": c.turn, "X-Hoard-Due": c.due, "X-Hoard-Work": c.work, "X-Hoard-Fresh": c.fresh ? "1" : "", "X-Hoard-Ticket": c.ticket }).filter(([, v]) => v).map(([k, v]) => [k, plain(v)]));
  },
  passing() { const c = this.said(); const need = c.need || c.turn ? this.need(c) : ""; return { ...(c.turn && ["person", "sight"].includes(need) ? { "X-Hoard-Turn": c.turn } : {}), ...(need ? { "X-Hoard-Class": need } : {}), ...(c.work ? { "X-Hoard-Work": String(c.work).slice(0, 200) } : {}) }; },
  at: 0, base: "",
  /** The address of the queue, or "": whoever went through it on this machine left it written. */
  known() {
    if (Date.now() - this.at > 2000) { this.at = Date.now(); try { this.base = String(JSON.parse(fs.readFileSync(path.join(process.env.HOARD_HOME || path.join(os.homedir(), ".hoard"), "model-queue.json"), "utf8")).base || ""); } catch { this.base = ""; } }
    return this.base;
  },
  waits() { return [...this.calls.values()].filter((r) => r.told).map(({ stop, told, ...r }) => r); },
  cancel(ticket) { const row = this.calls.get(ticket); if (!row) return false; row.stop(); this.calls.delete(ticket); return true; },
});
const IN_LINE = new Set(["waiting", "paused", "away"]);

const state = { app: "", tokenFile: "", hub: null, enabled: true, sent: 0, dropped: 0, lastError: "" };
let configuredDataDir = "";

function readText(p) {
  try { return fs.readFileSync(p, "utf8").replace(/^﻿/, "").trim(); } catch { return ""; }
}

function findHubUrl() {
  if (state.hub) return state.hub.replace(/\/+$/, "");
  const env = (process.env.HOARD_HUB_URL || "").trim();
  if (env) return env.replace(/\/+$/, "");
  const candidates = [];
  if (process.env.HOARD_HUB_DATA_DIR) candidates.push(path.join(process.env.HOARD_HUB_DATA_DIR, "url"));
  if (process.env.HOARD_LINK_DIR) candidates.push(path.join(process.env.HOARD_LINK_DIR, "data", "url"));
  // this file lives in <app>/server/ (vendored) or <HoardLink>/js/ (the source)
  const here = INSTALL_DIR;
  for (const up of [path.resolve(here, "..", ".."), path.resolve(here, "..")]) {
    for (const name of ["HoardLink", "Hoard Link", "hoard-link"]) candidates.push(path.join(up, name, "data", "url"));
  }
  for (const c of candidates) {
    const text = readText(c);
    if (text.startsWith("http")) return text.replace(/\/+$/, "");
  }
  return DEFAULT_URL;
}

export function configure({ app, dataDir, tokenFile, hub, enabled } = {}) {
  state.app = String(app || process.env.HOARD_APP_ID || "").trim();
  configuredDataDir = dataDir ? path.resolve(dataDir) : "";
  state.tokenFile = String(tokenFile || process.env.HOARD_TOKEN_FILE || (dataDir ? path.join(dataDir, "mcp-token") : ""));
  state.hub = hub || null;
  const envOff = ["0", "false", "no", "off"].includes(String(process.env.HOARD_EVENTS ?? "1").trim().toLowerCase());
  state.enabled = enabled === undefined ? !envOff : Boolean(enabled);
  return status();
}

export function status() { return { ...state, hub: findHubUrl(), dataDir: configuredDataDir }; }

/** This app's family token; created the first time it is needed when the app never had one (the Python twin does the same). */
function ownToken() {
  const file = state.tokenFile;
  if (!file) return "";
  const tok = readText(file);
  if (tok || fs.existsSync(file)) return tok;
  try {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, randomBytes(24).toString("hex"), { flag: "wx", mode: 0o600 });
  } catch { /* another process wrote it first, or the folder is read-only */ }
  return readText(file);
}

function headers() {
  const tok = ownToken();
  // a module that shares its host's token says which of them is calling
  return { "Content-Type": "application/json", Accept: "application/json",
    ...(tok ? { Authorization: `Bearer ${tok}`, ...(state.app ? { "X-Hoard-App": state.app } : {}) } : {}) };
}

/** Bind an incoming trace header to this operation and its asynchronous calls. */
export function withTrace(header, work) {
  const valid = typeof header === "string" && header.length === 65 &&
    /^[0-9a-f]{32}\/[0-9a-f]{32}$/.test(header) && !header.startsWith(ROOT_PARENT);
  return traceContext.run(valid ? header : undefined, work);
}

function traceHeader(base) {
  if (["0", "false", "no", "off"].includes((process.env.HOARD_TRACE ?? "1").trim().toLowerCase())) return;
  let url;
  try { url = new URL(base); } catch { return; }
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) return;
  if (url.hostname !== "localhost" && url.hostname !== "[::1]" && !/^127(?:\.\d{1,3}){3}$/.test(url.hostname)) return;
  return traceContext.getStore() ?? `${randomUUID().replaceAll("-", "")}/${ROOT_PARENT}`;
}

async function post(p, body, timeoutMs, traceCall = false) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const base = findHubUrl();
    const url = base + p;
    const trace = traceCall && traceHeader(base);
    const request = { method: "POST", headers: headers(), body: JSON.stringify(body), signal: ctl.signal };
    if (trace) {
      request.headers[TRACE_HEADER] = trace;
      request.redirect = "manual";
    }
    if (traceCall) Object.assign(request.headers, modelQueue.passing());      // what it asks the model there is waited for by whoever waits here
    let res = await fetch(url, request);
    if (trace && [301, 302, 303, 307, 308].includes(res.status) && res.headers.has("Location")) {
      // Keep the original fetch redirect behavior without forwarding the trace to a redirected host.
      const target = new URL(res.headers.get("Location"), url);
      if (target.protocol !== "http:" && target.protocol !== "https:") throw new TypeError("Unsupported redirect protocol");
      const follow = { ...request, headers: { ...request.headers }, redirect: "follow" };
      delete follow.headers[TRACE_HEADER];
      if (target.origin !== new URL(url).origin) delete follow.headers.Authorization;
      if ([301, 302, 303].includes(res.status)) {
        follow.method = "GET";
        delete follow.headers["Content-Type"];
        delete follow.body;
      }
      await res.body?.cancel();
      res = await fetch(target, follow);
    }
    let data = null;
    try { data = await res.json(); } catch { data = null; }
    return { status: res.status, data };
  } catch (e) {
    return { status: null, data: { error: String(e && e.message || e) }, aborted: ctl.signal.aborted };
  } finally {
    clearTimeout(timer);
  }
}

/** Post an event. Never throws; returns a promise you may ignore. */
/** What `muted` throws when the function tried to reach the hub, another app or the model. */
export class Muted extends Error {
  constructor(what) { super(`reached ${what}`); this.name = "Muted"; this.what = what; }
}

let mute = null;
const reach = (what) => { if (mute) mute.what ||= what; return !!mute; };

/** Run a synchronous function that will be rolled back (a rehearsal): no event is sent, and if it asks the hub, another app or
 * the model nothing is asked and `Muted` is thrown at the end, since neither could be taken back. */
export function muted(fn) {
  const outer = mute;
  const own = { what: "" };
  mute = own;
  let out; let failure = null;
  try { out = fn(); } catch (error) { failure = { error }; }
  mute = outer;
  if (own.what) throw new Muted(own.what);
  if (failure) throw failure.error;
  return out;
}

export function emit(type, data = {}, { block = false, timeoutMs = 3000 } = {}) {
  if (mute || !state.enabled || !state.app) return Promise.resolve(false);
  const p = post("/api/events", { type: String(type), source: state.app, data: data || {} }, timeoutMs).then(({ status: st, data: d }) => {
    if (st === 200) { state.sent += 1; return true; }
    state.dropped += 1;
    state.lastError = (d && d.error) || `HTTP ${st}`;
    return false;
  });
  if (!block) p.catch(() => {});
  return p;
}

/** A plain question to the hub (`/api/…`): `{ status, body }`, status 0 when it does not answer. */
export async function askHub(route, body = {}, { timeoutMs = 5000 } = {}) {
  if (!state.app || state.enabled === false) return { status: 0, body: null };
  const { status, data } = await post(route, body, timeoutMs);
  return { status: Number(status) || 0, body: data };
}

/** Call a tool of another app through the hub. Same shape as the hub's proxy. */
export async function call(app, tool, args = {}, { timeoutMs = 120000 } = {}) {
  if (reach(`${app}.${tool}`)) return { ok: false, app, tool, status: null, error: "rehearsal" };
  const { status: st, data } = await post(`/api/apps/${encodeURIComponent(app)}/call`, { tool, arguments: args || {}, timeout_s: timeoutMs / 1000 }, timeoutMs + 5000, true);
  if (st === null) return { ok: false, app, tool, status: null, error: `hub not reachable at ${findHubUrl()}` };
  if (data && typeof data === "object") {
    if (data.status === undefined) data.status = st;
    if (st === 401) data.error = `the hub refused this app's token (${state.tokenFile || "no token file"})`;
    return data;
  }
  return { ok: st >= 200 && st < 300, app, tool, status: st, result: data };
}

function toBase64(img) {
  if (typeof img === "string") return img;
  return Buffer.from(img).toString("base64");   // Buffer / Uint8Array / ArrayBuffer
}

/**
 * Ask the local model through the hub (POST /api/link/chat).
 * `messages`: [{role: "system"|"user"|"assistant", content}]. `capability`: "llm" or "vision"
 * (vision needs `images`: base64 strings, Buffers or Uint8Arrays, attached to the last user message).
 * `json`: true, or a JSON Schema object, to also get the parsed answer in `result.json`.
 * `effort`: "off"|"low"|"medium"|"high"|"max". Never throws. Returns
 * `{ ok, text, json, model, provider, ms, error, detail }`; on failure `ok` is false and `error` is
 * `no_model` (nothing can serve it), `timeout`, `hub_down` or `http_<code>` (`code` has the hub's own word,
 * e.g. gpu_busy, bad_request, backend_error). `timeoutMs` is how long the hub may take (queue and model);
 * `graceMs` is the extra time before this client gives up on a hub that stopped answering. The evidence for any answer is the text you sent: keep it.
 * `task`, `need`, `due`, `work` and `fresh` say what it is for in the model's queue (hoard-commons/fam-modelq.js); `onWait(place)` is
 * called while it waits there. With the model unloaded `code` is `model_away` and `detail` says when it is back.
 */
export async function chat({ messages, capability = "llm", images, json, effort, maxTokens, temperature, timeoutMs = 300000, graceMs = 15000, chatTemplateKwargs, task, need, due, work, fresh, onWait } = {}) {
  if (reach("the model")) return { ok: false, error: "rehearsal", text: "", json: null, model: null, provider: null };
  const body = { capability, messages: messages || [] };
  if (images && images.length) body.images = images.map(toBase64);
  if (json !== undefined && json !== null && json !== false) body.json = json;
  if (effort) body.effort = effort;
  if (chatTemplateKwargs !== undefined) body.chat_template_kwargs = chatTemplateKwargs;
  if (maxTokens) body.max_tokens = maxTokens;
  if (temperature !== undefined && temperature !== null) body.temperature = temperature;
  body.timeout_s = timeoutMs / 1000;
  const said = modelQueue.said({ task, need, due, work, fresh }); for (const k of ["task", "need", "turn", "due", "work", "fresh", "title"]) if (said[k]) body[k] = said[k];
  if (capability === "llm" && (onWait || ["due", "back", "night"].includes(modelQueue.need(said))) && modelQueue.known()) {
    // It may wait for as long as people are asking, so it is asked for in pieces: what it waits is not time of the call.
    let last = {}; for await (last of events(body, { timeoutMs, graceMs })) if (last.type === "status" && last.es) onWait?.(last);
    return answerOf(last.type === "finish" && last.ok ? 200 : last.status || 500, last);
  }
  // The hub answers 504 at timeout_s; the abort is only the net for a hub that stopped answering at all.
  const { status: st, data, aborted } = await post("/api/link/chat", body, timeoutMs + graceMs);
  if (st === null) {
    return aborted ? { ok: false, error: "timeout", detail: `no answer from the hub within ${Math.round(timeoutMs / 1000)}s`, text: "", json: null, model: null, provider: null }
                   : { ok: false, error: "hub_down", detail: `hub not reachable at ${findHubUrl()}`, text: "", json: null, model: null, provider: null };
  }
  return answerOf(st, data && typeof data === "object" ? data : {});
}

function answerOf(st, d) {
  if (st === 200 && d.ok) {
    return { ok: true, text: d.text ?? "", json: d.json ?? null, model: d.model ?? null, provider: d.provider ?? null,
             ms: d.ms ?? null, usage: d.usage ?? null,
             ...(d.finish_reason != null ? { finish_reason: d.finish_reason, completed: d.completed ?? null } : {}),
             ...(d.reasoning_controls != null ? { reasoning_controls: d.reasoning_controls } : {}),
             ...(d.json_error ? { json_error: d.json_error } : {}), error: null, detail: null };
  }
  const code = d.error || "";
  if (code === "model_away") return { ok: false, error: "no_model", code, detail: d.detail || d.es || code, es: d.es, en: d.en, back_at: d.back_at ?? null, retry_after: d.retry_after ?? null, text: "", json: null, model: null, provider: null };
  const error = ["no_model", "timeout", "hub_down"].includes(code) ? code : `http_${st}`;
  const detail = st === 401 ? `the hub refused this app's token (${state.tokenFile || "no token file"})` : (d.detail || code || "");
  return { ok: false, error, code, detail, text: "", json: null, model: null, provider: null };
}

/** Yield native Hub SSE events. Abort with signal, or break/return the iterator.
 * timeoutMs covers queue+generation; idleTimeoutMs bounds upstream inactivity.
 * Heartbeats are waiting events. A length finish has completed:false. Never retries.
 */
export async function* streamChat({ messages, capability = "llm", images, json, effort, maxTokens, temperature,
    tools, toolChoice, timeoutMs = 300000, idleTimeoutMs = 120000, signal, graceMs = 15000, chatTemplateKwargs, task, need, due, work, fresh } = {}) {
  const body = { messages: messages || [], capability, stream: true, timeout_s: timeoutMs / 1000,
                 idle_timeout_s: idleTimeoutMs / 1000 };
  if (images?.length) body.images = images.map(toBase64);
  if (json !== undefined) body.json = json;
  if (effort) body.effort = effort;
  if (maxTokens !== undefined) body.max_tokens = maxTokens;
  if (temperature !== undefined) body.temperature = temperature;
  if (tools !== undefined) body.tools = tools;
  if (toolChoice !== undefined) body.tool_choice = toolChoice;
  if (chatTemplateKwargs !== undefined) body.chat_template_kwargs = chatTemplateKwargs;
  const said = modelQueue.said({ task, need, due, work, fresh }); for (const k of ["task", "need", "turn", "due", "work", "fresh", "title"]) if (said[k]) body[k] = said[k];
  yield* events(body, { timeoutMs, graceMs, signal });
}

async function* events(body, { timeoutMs, graceMs, signal }) {
  body.stream = true;
  const ctl = new AbortController();
  let why = null, reader;
  const abort = () => { why = "cancelled"; ctl.abort(); };
  signal?.addEventListener("abort", abort, { once: true });
  if (signal?.aborted) abort();
  // The time in the model's queue is not counted.
  let left = timeoutMs + graceMs, since = Date.now(), timer = null, row = null;
  const count = (on) => { if (on === (timer !== null)) return; if (on) { since = Date.now(); timer = setTimeout(() => { why = "timeout"; ctl.abort(); }, left); } else { clearTimeout(timer); timer = null; left -= Date.now() - since; } };
  count(true);
  let text = "", reasoning = "";
  const toolCallDeltas = [];
  try {
    const res = await fetch(findHubUrl() + "/api/link/chat", { method: "POST",
      headers: { ...headers(), Accept: "text/event-stream" }, body: JSON.stringify(body), signal: ctl.signal });
    if (!res.ok) {
      let data = {}; try { data = await res.json(); } catch { /* use HTTP status */ }
      yield { ...data, type: "error", ok: false, error: data.error || `http_${res.status}`, status: res.status };
      return;
    }
    if (!res.headers.get("content-type")?.includes("text/event-stream")) {
      yield { type: "error", ok: false, error: "protocol_error", detail: "Hub did not return SSE" };
      return;
    }
    reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "", data = [];
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      let nl;
      while ((nl = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, nl).replace(/\r$/, ""); buffer = buffer.slice(nl + 1);
        if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
        else if (!line && data.length) {
          const item = JSON.parse(data.join("\n")); data = [];
          if (item.type === "text") text += item.delta || "";
          if (item.type === "reasoning") reasoning += item.delta || "";
          if (item.type === "tool_call") toolCallDeltas.push(item.delta);
          if (item.type !== "heartbeat") count(!IN_LINE.has(item.state));
          if (item.type === "status" && item.ticket) {
            row ||= { ticket: item.ticket, task: body.task || "", title: body.title || "", class: modelQueue.need(body), turn: body.turn || "", since: Date.now() / 1000, told: true, stop: abort }; modelQueue.calls.set(row.ticket, row);
            for (const k of ["state", "place", "eta_s", "es", "en"]) row[k] = item[k];
          }
          yield item;
          if (item.type === "finish" || item.type === "error") return;
        }
      }
      if (done) break;
    }
    yield { type: "error", ok: false, error: why || "stream_interrupted", text, reasoning,
            tool_call_deltas: toolCallDeltas, partial: Boolean(text || reasoning || toolCallDeltas.length) };
  } catch (e) {
    yield { type: "error", ok: false, error: why || "hub_down", detail: String(e?.message || e),
            text, reasoning, tool_call_deltas: toolCallDeltas, partial: Boolean(text || reasoning || toolCallDeltas.length) };
  } finally {
    clearTimeout(timer); if (row) modelQueue.calls.delete(row.ticket);
    signal?.removeEventListener("abort", abort);
    ctl.abort();
    if (reader) { try { await reader.cancel(); } catch { /* disconnected */ } reader.releaseLock(); }
  }
}

/** Which model serves llm / vision / embed / tts now: `{ ok, llm: {available, model, provider, reason}, ... }`, or `{ ok: false, error: "hub_down" }`. */
export async function linkStatus({ force = false, timeoutMs = 30000 } = {}) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const res = await fetch(findHubUrl() + "/api/link/status" + (force ? "?force=1" : ""), { headers: headers(), signal: ctl.signal });
    let data = null;
    try { data = await res.json(); } catch { data = null; }
    if (res.ok && data && typeof data === "object") return data;
    return { ok: false, error: `http_${res.status}`, detail: (data && (data.detail || data.error)) || "" };
  } catch (e) {
    return { ok: false, error: ctl.signal.aborted ? "timeout" : "hub_down", detail: String(e && e.message || e) };
  } finally {
    clearTimeout(timer);
  }
}

/** One agent.call event per /api/agent/call — the audit trail. */
export function recordCall(tool, ok, ms, { caller = "", error = "" } = {}) {
  const data = { tool: String(tool), ok: Boolean(ok) };
  if (ms !== undefined && ms !== null) data.ms = Math.round(ms);
  if (caller) data.caller = String(caller).slice(0, 80);
  if (error) data.error = String(error).slice(0, 200);
  return emit("agent.call", data);
}

const knowWriteOps = new Set(["remember", "fact", "relate", "ingest", "silence", "restore", "declare"]);

/** Read the shared knowledge outbox for health and for the family service client. */
export function readKnowOutbox(file) {
  if (!file) return [];
  let text;
  try { text = fs.readFileSync(file, "utf8"); }
  catch (error) {
    if (error.code === "ENOENT") return [];
    throw error;
  }
  return text.split("\n").filter((line) => line.trim()).map((line) => {
    const row = JSON.parse(line);
    if (!row || typeof row.app !== "string" || typeof row.hub !== "string" || !knowWriteOps.has(row.operation) ||
        !row.arguments || typeof row.arguments !== "object" || Array.isArray(row.arguments) ||
        typeof row.idempotency_key !== "string") {
      throw new Error("invalid record in mopple-outbox.jsonl");
    }
    return row;
  });
}

/** Add as `hoard_link: family.healthBlock()` in /api/health. */
export function healthBlock() {
  const hub = findHubUrl();
  let know = { pending: 0 };
  try {
    const file = configuredDataDir && path.join(configuredDataDir, "mopple-outbox.jsonl");
    know.pending = readKnowOutbox(file).filter((row) => row.app === state.app && row.hub === hub).length;
  } catch (error) {
    know = { pending: null, kind: "client_error", error: error.message.slice(0, 300) };
  }
  return { version: FAMILY_VERSION, family: FAMILY_VERSION, events: Boolean(state.enabled && state.app), app: state.app || null, hub, know };
}

/** Express helper: wraps the app's /api/agent/call handler so every call is recorded. */
export function recordAgentRoute(handler) {
  return async (req, res, next) => {
    const t0 = Date.now();
    const name = req.body && typeof req.body.name === "string" ? req.body.name : (req.body && req.body.tool) || "?";
    const caller = (req.body && req.body.caller) || "";
    const end = res.end;
    res.end = function patchedEnd(...a) {
      res.end = end;
      const ok = res.statusCode >= 200 && res.statusCode < 300;
      if (name !== "?" || !ok) recordCall(name, ok, Date.now() - t0, { caller, error: ok ? "" : `HTTP ${res.statusCode}` });
      return end.apply(this, a);
    };
    try { return await handler(req, res, next); } catch (e) { return next ? next(e) : undefined; }
  };
}

// ---------------------------------------------------------------- since
// Time windows as people and assistants say them, the same words as
// hoard_link/since.py: an ISO date, an age ("2h", "7d", "hace 3 días",
// "2 weeks ago"), a word ("hoy", "ayer", "esta mañana", "esta semana",
// "la semana pasada", "este mes", "última hora" and their English forms)
// or epoch seconds. Returns an ISO timestamp (a bare YYYY-MM-DD stays as
// written: it compares correctly with full timestamps), null for an empty
// value; anything else throws an Error with status 400 naming the forms.

const SINCE_UNIT_MS = {
  s: 1_000, sec: 1_000, secs: 1_000, second: 1_000, seconds: 1_000, seg: 1_000, segundo: 1_000, segundos: 1_000,
  m: 60_000, min: 60_000, mins: 60_000, minute: 60_000, minutes: 60_000, minuto: 60_000, minutos: 60_000,
  h: 3_600_000, hr: 3_600_000, hrs: 3_600_000, hour: 3_600_000, hours: 3_600_000, hora: 3_600_000, horas: 3_600_000,
  d: 86_400_000, day: 86_400_000, days: 86_400_000, dia: 86_400_000, dias: 86_400_000,
  w: 604_800_000, week: 604_800_000, weeks: 604_800_000, semana: 604_800_000, semanas: 604_800_000,
  mo: 2_592_000_000, month: 2_592_000_000, months: 2_592_000_000, mes: 2_592_000_000, meses: 2_592_000_000,
  y: 31_536_000_000, year: 31_536_000_000, years: 31_536_000_000, ano: 31_536_000_000, anos: 31_536_000_000,
};

export const SINCE_HELP =
  'since accepts epoch seconds, an ISO date or time ("2026-09-25", "2026-09-25T10:30"), an age ("30m", "2h", "3d", "2w", "1mo", "hace 2 horas", "2 hours ago"), or a word: hoy/today, ayer/yesterday, esta mañana/this morning, esta semana/this week, la semana pasada/last week, este mes/this month, el mes pasado/last month, última hora/last hour.';

function sinceFold(text) {
  return String(text).trim().toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/\s+/g, " ");
}

function sinceMidnight(ms) {
  const d = new Date(ms);
  d.setHours(0, 0, 0, 0);
  return d;
}

export function resolveSince(input, nowMs = Date.now()) {
  if (input === undefined || input === null || String(input).trim() === "") return null;
  if (typeof input === "number" && Number.isFinite(input)) return new Date(input * 1000).toISOString();
  const raw = String(input).trim();
  if (/^\d{9,}(\.\d+)?$/.test(raw)) return new Date(Number(raw) * 1000).toISOString();
  if (/^\d{4}-\d{2}-\d{2}([T ][\d:.]+(Z|[+-]\d{2}:?\d{2})?)?$/i.test(raw)) {
    if (raw.length === 10) return raw;
    const t = Date.parse(raw.replace(" ", "T"));
    if (!Number.isNaN(t)) return new Date(t).toISOString();
  }
  const s = sinceFold(raw);
  const day = sinceMidnight(nowMs);
  const shift = (ms) => new Date(day.getTime() + ms);
  const monday = () => { const d = new Date(day); d.setDate(d.getDate() - ((d.getDay() + 6) % 7)); return d; };
  const first = () => { const d = new Date(day); d.setDate(1); return d; };
  const words = {
    hoy: () => day, today: () => day,
    ayer: () => shift(-86_400_000), yesterday: () => shift(-86_400_000),
    "esta manana": () => shift(6 * 3_600_000), "this morning": () => shift(6 * 3_600_000),
    "esta semana": monday, "this week": monday,
    "este mes": first, "this month": first,
    "la semana pasada": () => new Date(nowMs - 604_800_000), "last week": () => new Date(nowMs - 604_800_000),
    "el mes pasado": () => new Date(nowMs - 2_592_000_000), "last month": () => new Date(nowMs - 2_592_000_000),
  };
  if (words[s]) return words[s]().toISOString();
  const one = s.match(/^(?:la\s+|el\s+|the\s+)?(?:ultima|ultimo|last|past)\s+([a-z]+)$/);
  if (one && SINCE_UNIT_MS[one[1]]) return new Date(nowMs - SINCE_UNIT_MS[one[1]]).toISOString();
  const m = s.match(/^(?:hace\s+|last\s+)?(\d+(?:[.,]\d+)?)\s*([a-z]+)(?:\s+ago)?$/);
  if (m && SINCE_UNIT_MS[m[2]]) return new Date(nowMs - Number(m[1].replace(",", ".")) * SINCE_UNIT_MS[m[2]]).toISOString();
  throw Object.assign(new Error(SINCE_HELP), { status: 400 });
}

// ---------------------------------------------------------------- notify
// Tell the person through the hub (facet "notify"): Windows toast, ntfy, Telegram or mail, chosen by
// priority and sphere, with quiet hours, duplicate and rate limits. Keep your own channel code only as
// the fallback for when the hub is unreachable (notify() then resolves {ok: false, error: "hub unreachable"}).
//
//   const res = await family.notify("Payment failed", "Netflix 12.99 EUR", { priority: "high", url, group: "payment", dedupeKey: `pay:${id}` });
//   if (!res.ok && res.error === "hub unreachable") ownToast(...);
//
// Part of hoard-link.js: relies on post(), headers() and findHubUrl() above; never throws.

const NOTIFY_CACHE_MS = 30_000;
const notifyAvail = new Map();   // hub url -> { at, ok }

/** Ask the hub to notify the person. Resolves to the hub's answer {ok, id, held, channels, delivered…}. */
export async function notify(title, body = "", { priority = "normal", url = "", group = "", dedupeKey = "", sphere = null, expires = null, action = "", thing = "", topic = "", timeoutMs = 5000 } = {}) {
  const payload = { title: String(title ?? ""), body: String(body ?? ""), priority: String(priority || "normal") };
  if (url) payload.url = String(url);
  if (group) payload.group = String(group);
  if (dedupeKey) payload.dedupe_key = String(dedupeKey);
  if (sphere) payload.sphere = String(sphere);
  // What expires interrupts; the rest waits for the summary (docs/commons/modes-and-summaries.md).
  for (const [key, value] of Object.entries({ expires: expires instanceof Date ? expires.toISOString() : expires, action, thing, topic })) if (value) payload[key] = String(value);
  const { status: st, data } = await post("/api/notify", payload, timeoutMs);
  if (st === null) { notifyAvail.delete(findHubUrl()); return { ok: false, error: "hub unreachable" }; }
  if (data && typeof data === "object") {
    if (data.ok === undefined) data.ok = st >= 200 && st < 300;
    if (data.status === undefined) data.status = st;
    if (st === 401) data.error = `the hub refused this app's token (${state.tokenFile || "no token file"})`;
    return data;
  }
  return st >= 200 && st < 300 ? { ok: true, status: st } : { ok: false, status: st, error: `HTTP ${st}` };
}

/** True when a hub with the notification facet answers. Cached for 30 seconds. */
export async function hubAvailable(timeoutMs = 1000) {
  const base = findHubUrl();
  const hit = notifyAvail.get(base);
  if (hit && Date.now() - hit.at < NOTIFY_CACHE_MS) return hit.ok;
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  let ok = false;
  try {
    const res = await fetch(base + "/api/notify?limit=1", { headers: headers(), signal: ctl.signal });
    let data = null;
    try { data = await res.json(); } catch { data = null; }
    ok = res.status === 200 && Boolean(data && data.ok === true);
  } catch { ok = false; } finally { clearTimeout(timer); }
  notifyAvail.set(base, { at: Date.now(), ok });
  return ok;
}

// ---- channels and the router: the Node twins of hoard_link/notify_channels.py (toast) and fam_notify.Router ----------------------------
// A Node app that wants the Windows toast as its own fallback uses buildToastPs1/showToast; ledger-style "via" switching is notifyRouter.
//
//   const router = family.notifyRouter({ via: () => getSetting("notify.via", "auto"), ownSend: (title, body, o) => family.showToast(title, body, o.url), app: "ledger" });
//   const res = await router.send("Payment failed", "Netflix 12.99 EUR", { priority: "high", url, group: "payment", dedupeKey: `pay:${id}` });
//   // { via: "hub" | "own", ok, why, held?, id?, hub?, own? }

export const POWERSHELL_APP_ID = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe";
const TOAST_TIMEOUT_MS = 20_000;
const cutChars = (v, n) => Array.from(String(v ?? "")).slice(0, n).join("");

/** Escape for XML text and attribute values; also drops the control characters XML 1.0 forbids. */
export function xmlEscape(text) {
  return String(text ?? "").replace(/[\x00-\x08\x0b\x0c\x0e-\x1f]/g, "")
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#x27;");
}

function urlScheme(u) {
  const m = /^([A-Za-z][A-Za-z0-9+.\-]*):/.exec(String(u ?? "").trim());
  return m ? m[1].toLowerCase() : "";
}

/** The URL when it is http(s), else "". */
export function httpUrl(url) {
  const u = String(url ?? "").trim();
  return ["http", "https"].includes(urlScheme(u)) ? u : "";
}

/** The AppUserModelId a Hoard app's toasts use: "Hoard.<app id>" (twin of notify_channels.toast_app_id). */
export function toastAppId(app) {
  const slug = Array.from(String(app ?? "").trim().replace(/[^A-Za-z0-9.-]+/g, "")).slice(0, 60).join("");
  return slug ? `Hoard.${slug}` : POWERSHELL_APP_ID;
}

/** file:///C:/a%20b/c.png for an absolute path (twin of notify_channels.file_uri). */
export function fileUri(p) {
  const s = String(p).replace(/\\/g, "/").replace(/^\/+/, "");
  let out = "";
  for (const byte of Buffer.from(s, "utf8")) {
    const ch = String.fromCharCode(byte);
    out += /[A-Za-z0-9_.~\-\/:]/.test(ch) && byte < 128 ? ch : `%${byte.toString(16).toUpperCase().padStart(2, "0")}`;
  }
  return `file:///${out}`;
}

/** A PowerShell single-quoted literal (twin of notify_channels.ps_quote). */
export function psQuote(text) {
  return `'${String(text ?? "").replace(/[\x00-\x1f]/g, "").replace(/'/g, "''")}'`;
}

/** PowerShell that shows one toast through Windows.UI.Notifications. Byte-for-byte the output of notify_channels.build_toast_ps1.
 *  With displayName (and a custom appId) it first registers the application id for the current user, so the toast shows the
 *  app's name and icon instead of PowerShell's. */
export function buildToastPs1(title, body = "", url = null, { appName = null, appId = POWERSHELL_APP_ID, displayName = null, icon = null } = {}) {
  const launch = httpUrl(url);
  const attrs = launch ? ` activationType="protocol" launch="${xmlEscape(launch)}"` : "";
  const attribution = appName ? `<text placement="attribution">${xmlEscape(cutChars(appName, 60))}</text>` : "";
  const iconPath = String(icon ?? "").trim();
  const logo = iconPath ? `<image placement="appLogoOverride" src="${xmlEscape(fileUri(iconPath))}"/>` : "";
  const xml = `<toast${attrs}><visual><binding template="ToastGeneric"><text>${xmlEscape(cutChars(title, 120))}</text>`
    + `<text>${xmlEscape(cutChars(body, 300))}</text>${attribution}${logo}</binding></visual></toast>`;
  let register = "";
  if (displayName && appId !== POWERSHELL_APP_ID) {
    register = `$k = ${psQuote(`HKCU:\\Software\\Classes\\AppUserModelId\\${appId}`)}\n`
      + "if (-not (Test-Path -LiteralPath $k)) { New-Item -Path $k -Force | Out-Null }\n"
      + `Set-ItemProperty -LiteralPath $k -Name DisplayName -Value ${psQuote(cutChars(displayName, 60))}\n`
      + (iconPath ? `Set-ItemProperty -LiteralPath $k -Name IconUri -Value ${psQuote(iconPath)}\n` : "");
  }
  return register
    + "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null\n"
    + "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null\n"
    + `$xml = @'\n${xml}\n'@\n`
    + "$doc = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
    + "$doc.LoadXml($xml)\n"
    + "$toast = [Windows.UI.Notifications.ToastNotification]::new($doc)\n"
    + `[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('${appId}').Show($toast)\n`;
}

function spawnRun({ command, args, timeoutMs }) {
  return new Promise((resolve) => {
    let child;
    try { child = spawn(command, args, { windowsHide: true, stdio: "ignore" }); } catch (e) { resolve({ code: null, error: (e && e.code) || "spawn" }); return; }
    let settled = false;
    const finish = (r) => { if (settled) return; settled = true; clearTimeout(timer); resolve(r); };
    const timer = setTimeout(() => { try { child.kill(); } catch { /* gone */ } finish({ code: null, error: "timeout" }); }, timeoutMs);
    child.on("error", (e) => finish({ code: null, error: (e && e.code) || "spawn" }));
    child.on("close", (code) => finish({ code }));
  });
}

/** Run a PowerShell script from a temporary .ps1 (UTF-8 with BOM) without a console window. Resolves { ok } or { ok: false, error }. */
/** HOARD_NOTIFY_DRY_RUN=1 (test suites, QA copies): toasts are built but never shown (same switch as the Python twin). */
export function notifyDryRun() {
  return ["1", "true", "yes", "on"].includes(String(process.env.HOARD_NOTIFY_DRY_RUN || "").trim().toLowerCase());
}

export async function runPs1(script, { runner = null, timeoutMs = TOAST_TIMEOUT_MS } = {}) {
  if (!runner && notifyDryRun()) return { ok: true, dry_run: true };
  const file = path.join(os.tmpdir(), `hoard-toast-${process.pid}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}.ps1`);
  try {
    fs.writeFileSync(file, "﻿" + script, "utf8");
    const done = await (runner || spawnRun)({ command: "powershell", args: ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", file], timeoutMs });
    if (done && done.code === 0) return { ok: true };
    return { ok: false, error: done && done.error ? String(done.error) : `powershell exit ${done ? done.code : "?"}` };
  } catch (e) {
    return { ok: false, error: String((e && e.code) || (e && e.name) || "error") };
  } finally {
    try { fs.rmSync(file, { force: true }); } catch { /* ignore */ }
  }
}

/** Show one Windows toast and wait for PowerShell. Off Windows: { ok: false, unsupported: true, error: "unsupported" }. Never rejects. */
export async function showToast(title, body = "", url = null, { appName = null, runner = null, platform = process.platform, timeoutMs = TOAST_TIMEOUT_MS, app = null, icon = null } = {}) {
  if (!String(platform).startsWith("win")) return { ok: false, unsupported: true, error: "unsupported" };
  const script = app && appName
    ? buildToastPs1(title, body, url, { appId: toastAppId(app), displayName: appName, icon })
    : buildToastPs1(title, body, url, { appName });
  return runPs1(script, { runner, timeoutMs });
}

/** The auto | hub | own switch in front of the hub's notification facet (twin of fam_notify.Router).
 *  via: "auto" | "hub" | "own", or a (maybe async) function returning one; ownSend(title, body, { priority, url, group, dedupeKey, sphere })
 *  is the app's own delivery (resolves an object with ok/error, a boolean, an error string, or nothing); hub: { notify, hubAvailable }
 *  (default: this module). A message the hub HELD (quiet hours, duplicate, digest, rate, disabled) counts as delivered and is not repeated
 *  through ownSend. */
export function notifyRouter({ via = "auto", ownSend = null, app = "", hub = null } = {}) {
  const api = () => hub || { notify, hubAvailable };
  const setting = async () => {
    try {
      const v = String(typeof via === "function" ? await via() : via ?? "auto").trim().toLowerCase();
      return ["auto", "hub", "own"].includes(v) ? v : "auto";
    } catch { return "auto"; }
  };
  const hubUp = async () => { try { return Boolean(await api().hubAvailable()); } catch { return false; } };
  const viaHub = async (title, body, o) => {
    let answer;
    try {
      answer = await api().notify(title, body, { priority: o.priority || "normal", url: o.url || "", group: o.group || "", dedupeKey: o.dedupeKey || "", sphere: o.sphere || null,
        ...Object.fromEntries(["expires", "action", "thing", "topic"].filter((k) => o[k]).map((k) => [k, o[k]])) });
    } catch (e) { return { via: "hub", ok: false, why: `hub notify: ${(e && e.name) || "error"}` }; }
    if (!answer || typeof answer !== "object") return { via: "hub", ok: false, why: "hub notify: unexpected answer" };
    if (answer.ok) {
      const held = String(answer.held || "");
      return { via: "hub", ok: true, why: held ? `held: ${held}` : "", held, id: answer.id, hub: answer };
    }
    return { via: "hub", ok: false, held: "", hub: answer, why: String(answer.error || `hub notify failed (${answer.status})`).slice(0, 200) };
  };
  const viaOwn = async (title, body, o) => {
    if (typeof ownSend !== "function") return { via: "own", ok: false, why: "no own channel configured" };
    let raw;
    try { raw = await ownSend(title, body, { priority: o.priority || "normal", url: o.url, group: o.group, dedupeKey: o.dedupeKey, sphere: o.sphere }); }
    catch (e) { return { via: "own", ok: false, why: String((e && e.name) || "error") }; }
    if (raw && typeof raw === "object") {
      const ok = "ok" in raw ? Boolean(raw.ok) : !raw.error;
      return { via: "own", ok, why: ok ? "" : String(raw.error || "failed").slice(0, 200), own: raw };
    }
    if (typeof raw === "string") return { via: "own", ok: !raw, why: raw.slice(0, 200) };
    if (raw === false) return { via: "own", ok: false, why: "failed" };
    return { via: "own", ok: true, why: "" };
  };
  return {
    app,
    via: setting,
    async viaStatus() {
      const s = await setting();
      const up = s !== "own" ? await hubUp() : false;
      return { setting: s, effective: s === "hub" || (s === "auto" && up) ? "hub" : "own", hub_available: up };
    },
    /** { via, ok, why, held?, id?, hub?, own? }. Never rejects. */
    async send(title, body = "", o = {}) {
      const s = await setting();
      if (s !== "own" && (s === "hub" || (await hubUp()))) {
        const res = await viaHub(title, body, o);
        if (res.ok || s === "hub") return res;
      }
      return viaOwn(title, body, o);
    },
  };
}

// mail.js — the app side of the hub's mail gateway, from a Node app (part of hoard-link.js; the coordinator merges
// js/parts/*.js into it, so `state`, `post`, `headers`, `findHubUrl`, `fs` and `path` below are the ones defined at the top of
// that file). The twin of hoard_link/fam_mail.py.
//
// The hub reads the inbox once for the whole family (facet "mailgate"). An app registers what it is interested in, asks for the
// messages that match and says which ones it took, so they stop showing up in the person's "sin dueño" tray. Keep the app's own
// mail helper as the fallback for when the hub, or its gateway, is not there.
//
//   family.configure({ app: "ledger", dataDir: DATA_DIR });
//   if (await family.mailAvailable()) {
//     await family.mailRegisterInterest({ subject_terms: ["factura", "recibo"], from_domains: ["amazon.es"], has_attachment: true });
//     const page = await family.mailMessages({ sinceId: lastSeen });          // { ok, messages, last_id }; resume from last_id
//     for (const m of page.messages) {
//       // m.subject, m.text, m.attachments[i].path …
//       await family.mailClaim([m.id], "payment", "hoard://ledger/tx/12");
//     }
//     lastSeen = page.last_id;
//   } else { /* the app's own helper */ }
//
// Nothing here rejects: when the hub cannot be reached the answer is { ok: false, error: "hub unreachable" }. The hub only returns
// mail of the spheres the app is allowed in.

const MAIL_CACHE_MS = 30_000;
const mailAvail = new Map();   // hub url + token -> { at, ok }

async function mailGet(p, timeoutMs) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const res = await fetch(findHubUrl() + p, { headers: headers(), signal: ctl.signal });
    let data = null;
    try { data = await res.json(); } catch { data = null; }
    return { status: res.status, data };
  } catch (e) {
    return { status: null, data: { error: String((e && e.message) || e) } };
  } finally {
    clearTimeout(timer);
  }
}

function mailAnswer(st, data) {
  if (st === null) return { ok: false, error: "hub unreachable" };
  if (!data || typeof data !== "object") return { ok: false, status: st, error: `HTTP ${st}` };
  if (data.ok === undefined) data.ok = st >= 200 && st < 300;
  if (data.status === undefined) data.status = st;
  if (st === 401) data.error = `the hub refused this app's token (${state.tokenFile || "no token file"})`;
  return data;
}

/** True when the hub is up AND its mail gateway is on and has read the inbox at least once (and recently). Cached 30 s. */
export async function mailAvailable(timeoutMs = 1000) {
  const key = findHubUrl() + "|" + (headers().Authorization || "");
  const hit = mailAvail.get(key);
  if (hit && Date.now() - hit.at < MAIL_CACHE_MS) return hit.ok;
  const { status: st, data } = await mailGet("/api/mail/status", timeoutMs);
  let ok = false;
  if (st === 200 && data && data.ready) {
    const interval = Number(data.interval_min || 0);
    ok = data.fresh_s === null || data.fresh_s === undefined || interval === 0 || Number(data.fresh_s) <= interval * 180 + 900;   // a stalled hub pass is "not available"
  }
  mailAvail.set(key, { at: Date.now(), ok });
  return ok;
}

/** Drop the 30-second cache (after changing the hub, or in tests). */
export function mailForgetAvailability() { mailAvail.clear(); }

/** Tell the hub which mail this app wants: { subject_terms, from_domains, from_addresses, text_terms, regex, has_attachment }.
 *  A message matches when ANY non-empty criterion matches (case-insensitive, accents folded). Optional extras (0.8): `exclude` (a spec
 *  with the same keys: a message that matches it is dropped), `all_of` (a list of specs that must ALL match) and `category`
 *  (promo | social | security | dev | other, a string or a list). `sphere` limits it to one sphere. */
export async function mailRegisterInterest(spec, { sphere = null, timeoutMs = 10000 } = {}) {
  const body = { spec: spec || {} };
  if (sphere) body.sphere = String(sphere);
  const { status: st, data } = await post("/api/mail/interests", body, timeoutMs);
  return mailAnswer(st, data);
}

function mailKafkaShape(m) {
  const name = String(m.from_name || ""), addr = String(m.from_addr || "");
  const ts = m.date_ts || null;
  m.from = name && addr ? `${name} <${addr}>` : (addr || name);
  m.from_address = addr;
  m.ts = ts;
  m.date = ts ? new Date(ts * 1000).toUTCString() : "";
  m.account = m.source || "";
  m.from_self = Array.isArray(m.reasons) && m.reasons.includes("own mail");
  if (m.text === undefined) m.text = "";
  if (!Array.isArray(m.links)) m.links = [];
  if (!Array.isArray(m.attachments)) m.attachments = [];
  return m;
}

function mailFieldsParam(fields) {
  const items = Array.isArray(fields) ? fields : String(fields || "").split(/[,\s]+/);
  const names = [...new Set(items.map((f) => String(f).trim().toLowerCase()).filter((f) => ["html", "images", "headers", "all"].includes(f)))];
  return names.includes("all") ? "html,images,headers" : names.join(",");
}

/** The messages the hub stored with id > sinceId (oldest first) for this app's spheres; with interest: true only those that
 *  match the interest it registered. { ok, messages, last_id }: pass last_id as the next sinceId. Each message carries the
 *  gateway's keys (id, source, sphere, from_addr, from_name, to, subject, snippet, priority, text, links,
 *  attachments[{name, mime, size, sha, path, url}]) AND the Kafka helper's (message_id, subject, from, from_address, date, ts,
 *  text, links, attachments with the local path). `fields` (array or comma string: html, images, headers, all) asks for what the default
 *  answer leaves out: the raw HTML part (only for mail with structured markup), images [{alt, src}] and headers {list_unsubscribe,
 *  one_click, gmail_category, message_id}. */
export async function mailMessages({ sinceId = 0, limit = 100, full = true, interest = true, timeoutMs = 20000, fields = null } = {}) {
  const wanted = mailFieldsParam(fields);
  const q = `since_id=${Math.trunc(sinceId)}&limit=${Math.trunc(limit)}&kind=mail&interest=${interest ? 1 : 0}${full ? "&full=1" : ""}${wanted ? `&fields=${wanted}` : ""}`;
  const { status: st, data } = await mailGet(`/api/mail/messages?${q}`, timeoutMs);
  const res = mailAnswer(st, data);
  if (res.ok) {
    res.messages = (res.messages || []).filter((m) => m && typeof m === "object").map(mailKafkaShape);
    if (wanted) {
      for (const m of res.messages) {
        if (wanted.includes("html") && m.html === undefined) m.html = "";
        if (wanted.includes("images") && m.images === undefined) m.images = [];
        if (wanted.includes("headers") && m.headers === undefined) m.headers = {};
      }
    }
    if (res.last_id === undefined) res.last_id = sinceId;
  } else {
    if (!res.messages) res.messages = [];
    if (res.last_id === undefined) res.last_id = sinceId;
  }
  return res;
}

/** Record "this mail is mine" (kind e.g. payment / document / shipment; ref the hoard:// uri of what the app made from it).
 *  A claimed message leaves the "needs you" and "sin dueño" lists. */
export async function mailClaim(ids, kind, ref, { timeoutMs = 10000 } = {}) {
  const { status: st, data } = await post("/api/mail/claim", { ids: (ids || []).map(Number), kind: String(kind || ""), ref: String(ref || "") }, timeoutMs);
  return mailAnswer(st, data);
}

/** Outbound mail uses the gateway even when inbox polling is disabled. No retries. */
export async function mailSendStatus({ timeoutMs = 10000 } = {}) {
  const { status: st, data } = await mailGet("/api/mail/accounts", timeoutMs);
  return { ...mailAnswer(st, data), via: "hub" };
}

export async function mailCompose(body, { timeoutMs = 70000 } = {}) {
  const { status: st, data } = await post("/api/mail/compose", body, timeoutMs);
  const answer = { ...mailAnswer(st, data), via: "hub" };
  if (st === null) Object.assign(answer, { kind: "hub_down", state: "unknown", sent: false });
  else if (st === 404) answer.kind = "tool_missing";
  else if (st === 401) answer.kind = "auth";
  else if (!answer.ok) answer.kind ||= "tool_error";
  return answer;
}

/** Copy one attachment (an element of a message's attachments) into destDir; resolves to the new path, or "" when it cannot be had.
 *  Uses the local file when the hub's path is readable from here, else downloads it through the hub. */
export async function mailCopyAttachment(att, destDir, { timeoutMs = 30000 } = {}) {
  try { fs.mkdirSync(destDir, { recursive: true }); } catch { return ""; }
  const src = String((att && att.path) || "");
  const stem = String((att && att.sha) || "") || path.parse(src).name || "attachment";
  const ext = (path.extname(src) || path.extname(String((att && att.name) || "")) || ".bin").toLowerCase();
  const dest = path.join(destDir, stem + ext);
  if (fs.existsSync(dest)) return dest;
  try {
    if (src && fs.existsSync(src)) { fs.copyFileSync(src, dest); return dest; }
    const url = String((att && att.url) || "");
    if (!url) return "";
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), timeoutMs);
    try {
      const res = await fetch(url.startsWith("/") ? findHubUrl() + url : url, { headers: headers(), signal: ctl.signal });
      if (!res.ok) return "";
      fs.writeFileSync(dest + ".part", Buffer.from(await res.arrayBuffer()));
      fs.renameSync(dest + ".part", dest);
      return dest;
    } finally { clearTimeout(timer); }
  } catch {
    try { fs.rmSync(dest + ".part", { force: true }); } catch { /* ignore */ }
    return "";
  }
}

// ---- Faustus discovery, the helper runner and the router: Node twins of fam_mail.faustus_dir / FaustusHelper / MailRouter ------------------
// The Python mail helper (hoard_link/mail_helper.py) runs with Faustus's own Python. A Node app that vendors that file gives
// spawnHelperRunner its path; one that keeps its own spawn passes any `runHelper(action, payload, timeoutMs) -> answer`.
//
//   const router = family.famMailRouter({
//     runHelper: family.spawnHelperRunner({ helperPath: HELPER, setting: () => getSetting("mail.faustus_dir") }),
//     sourceGetter: () => getSetting("mail.source", "auto"), interest: { subject_terms: TERMS }, claimKind: "payment",
//     watermarkGet: () => Number(getSetting("mail.hub_since_id", 0)), watermarkSet: (v) => setSetting("mail.hub_since_id", v),
//   });
//   const rows = await router.scan({ since_days: 30, limit: 60, skip: knownIds, subject_terms: TERMS });
//   ...file them...; router.commit(); await router.claim(rows, "hoard://ledger/tx/12");

const FAUSTUS_ENV = ["FAUSTUS_DIR", "HOARD_FAUSTUS_DIR", "HOARD_HUB_FAUSTUS_DIR"];
const FAUSTUS_PYTHON_ENV = ["FAUSTUS_PYTHON", "HOARD_FAUSTUS_PYTHON", "HOARD_HUB_FAUSTUS_PYTHON"];
export const PYTHON_CANDIDATES = ["venv/Scripts/python.exe", ".venv/Scripts/python.exe", "venv/bin/python", ".venv/bin/python"];
const COMMON_FAUSTUS_PATHS = ["E:\\Development\\IA\\Faustus", "C:\\LocalAI\\faustus", "~/LocalAI/faustus", "~/faustus"];

const isFile = (p) => { try { return fs.statSync(p).isFile(); } catch { return false; } };
const nonEmpty = (v) => v !== undefined && v !== null && String(v).trim() !== "";
const expandHome = (p) => (String(p).startsWith("~") ? path.join(os.homedir(), String(p).slice(1)) : String(p));
const callValue = (v) => { try { return typeof v === "function" ? v() : v; } catch { return null; } };

const MAIL_ISOLATION_ERRORS = {
  hub: "sin pasarela en un Hub de pruebas: correo desactivado / no mail gateway in a test hub: mail is off",
  data: "sin pasarela con datos de pruebas: correo desactivado / no mail gateway with test data: mail is off",
};
const INSTALL_DATA = path.join(INSTALL_DIR, "..", "data");

function mailHubOrigin(value) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) && url.port !== "0" ? url : null;
  } catch { return null; }
}

function realFolder(folder) {
  try { return fs.realpathSync.native(folder); } catch { return null; }
}

function isWithin(folder, root) {
  const relative = path.relative(root, folder);
  return relative !== ".." && !relative.startsWith(".." + path.sep) && !path.isAbsolute(relative);
}

/** Why the local mail helper is disabled, or null when the Hub and app data belong to the installation. */
export function mailIsolation() {
  const fail = (isolated) => ({ ok: false, isolated, error: MAIL_ISOLATION_ERRORS[isolated] });
  const hub = mailHubOrigin(findHubUrl());
  if (!hub) return fail("hub");
  if (!(hub.port === "8810" && ["127.0.0.1", "localhost", "[::1]"].includes(hub.hostname))) {
    const origins = (process.env.HOARD_MAIL_REAL_HUB_URLS || "").split(",").map(mailHubOrigin);
    if (!origins.some((origin) => origin?.origin === hub.origin)) return fail("hub");
  }
  if (!state.tokenFile) return fail("data");
  const installData = realFolder(INSTALL_DATA);
  const roots = (process.env.HOARD_MAIL_REAL_DATA_DIRS || "").split(path.delimiter)
    .filter(path.isAbsolute).map(realFolder).filter(Boolean);
  const folders = [path.dirname(state.tokenFile), configuredDataDir].filter(Boolean).map(realFolder);
  if (!folders.every((folder) => folder && (folder === installData || roots.some((root) => isWithin(folder, root))))) {
    return fail("data");
  }
  return null;
}

/** The Faustus folder (the one with mcp_servers/email_server.py) or null. First hit wins: `setting` (a path or a function), the
 *  environment (FAUSTUS_DIR, HOARD_FAUSTUS_DIR, HOARD_HUB_FAUSTUS_DIR), a `faustus` folder next to this file, the app that vendors it or any
 *  folder above (five levels), the usual places (E:\Development\IA\Faustus, ~/faustus ...), then `extra`. Sync; the hub's own hint is faustusHubHint(). */
export function faustusDir(setting = null, { env = process.env, extra = [], searchParents = true, commonPaths = COMMON_FAUSTUS_PATHS } = {}) {
  const candidates = [callValue(setting), ...FAUSTUS_ENV.map((k) => env[k])].filter(nonEmpty).map(expandHome);
  let dir = INSTALL_DIR;
  for (let i = 0; searchParents && i < 5; i += 1) {
    dir = path.dirname(dir);
    candidates.push(path.join(dir, "faustus"), path.join(dir, "Faustus"));
  }
  candidates.push(...commonPaths.map(expandHome), ...extra.filter(nonEmpty).map(expandHome));
  for (const c of candidates) if (isFile(path.join(c, "mcp_servers", "email_server.py"))) return path.resolve(c);
  return null;
}

/** What the hub's mail gateway says is Faustus's folder (GET /api/mail/status), or "" . */
export async function faustusHubHint(timeoutMs = 1000) {
  const { status: st, data } = await mailGet("/api/mail/status", timeoutMs);
  return st === 200 && data && data.faustus_dir ? String(data.faustus_dir) : "";
}

/** Faustus's own interpreter: its venv / .venv (Windows or POSIX layout), else `setting`, else FAUSTUS_PYTHON ... when that file exists. */
export function faustusPython(root, setting = null, { env = process.env } = {}) {
  if (root) for (const rel of PYTHON_CANDIDATES) { const full = path.join(String(root), rel); if (isFile(full)) return full; }
  for (const c of [callValue(setting), ...FAUSTUS_PYTHON_ENV.map((k) => env[k])]) if (nonEmpty(c) && isFile(String(c))) return String(c);
  return null;
}

/** A runHelper(action, payload, timeoutMs) that runs the Python mail helper with Faustus's Python (no console window). Never rejects:
 *  { ok: false, error } when Faustus or its Python is missing, the helper times out or answers nothing. Options: helperPath (the vendored
 *  mail_helper.py), setting (Faustus's folder), owner, python, env, envDropPrefixes (the app's own secrets), spawnFn (tests). */
export function spawnHelperRunner({ helperPath, setting = null, owner = null, python = null, env = process.env, envDropPrefixes = [], discovery = {}, spawnFn = spawn } = {}) {
  return async function runHelper(action, payload = {}, timeoutMs = 180_000) {
    const isolated = mailIsolation();
    if (isolated) return isolated;
    const root = faustusDir(setting, { ...discovery, env });
    if (!root) return { ok: false, error: "Faustus folder not found (set it in the app's mail settings, or FAUSTUS_DIR)" };
    const py = faustusPython(root, python, { env });
    if (!py) return { ok: false, error: "Faustus has no venv with Python" };
    const caller = { app: state.app, token: readText(state.tokenFile) };
    const request = { ...payload, action: String(action), caller };
    const who = String(callValue(owner) || "").trim();
    if (who && !request.owner) request.owner = who;
    const childEnv = Object.fromEntries(Object.entries(env).filter(([k]) => !envDropPrefixes.some((p) => k.startsWith(p))));
    childEnv.PYTHONIOENCODING = "utf-8";
    return new Promise((resolve) => {
      let child;
      try { child = spawnFn(py, [helperPath, root], { cwd: root, env: childEnv, windowsHide: true, stdio: ["pipe", "pipe", "pipe"] }); }
      catch (e) { resolve({ ok: false, error: `mail helper: ${(e && e.code) || "spawn"}` }); return; }
      let out = "";
      let settled = false;
      const finish = (r) => { if (settled) return; settled = true; clearTimeout(timer); resolve(r); };
      const timer = setTimeout(() => { try { child.kill(); } catch { /* gone */ } finish({ ok: false, error: "the mail read took too long" }); }, timeoutMs);
      child.stdout.on("data", (c) => { out += c.toString("utf8"); });
      child.on("error", (e) => finish({ ok: false, error: `mail helper: ${(e && e.code) || "spawn"}` }));
      child.on("close", (code) => {
        const lines = out.split(/\r?\n/).filter((l) => l.trim().startsWith("{"));
        let answer = null;
        try { answer = lines.length ? JSON.parse(lines[lines.length - 1]) : null; } catch { answer = null; }
        finish(answer && typeof answer === "object" && "ok" in answer ? answer : { ok: false, error: `mail helper exit ${code}` });
      });
      child.stdin.on("error", () => {});
      child.stdin.end(JSON.stringify(request));
    });
  };
}

const MAIL_SOURCES = ["auto", "hub", "faustus"];
const ROUTER_KEYS = new Set(["limit", "max", "deep", "fields", "order", "sinceDays", "senderDomains", "skipOwn"]);
const snakeKey = (k) => String(k).replace(/[A-Z]/g, (c) => `_${c.toLowerCase()}`);
const mailDomain = (a) => { const s = String(a ?? "").trim().toLowerCase(); return s.includes("@") ? s.slice(s.lastIndexOf("@") + 1).replace(/[ >]+$/g, "") : ""; };

/** The mail source of a Node app: the hub's gateway when it is ready, the Faustus helper otherwise (twin of fam_mail.MailRouter; same
 *  paging, claim and watermark semantics). Options: runHelper(action, payload, timeoutMs), helperAvailable() (default: runHelper given),
 *  sourceGetter() (auto | hub | faustus), interest (a spec or a function of the criteria), watermarkGet / watermarkSet, claimKind, page (100),
 *  maxPages (6), registerEveryS (21600), sphere, hub ({ mailAvailable, mailRegisterInterest, mailMessages, mailClaim }; default: this module),
 *  clock() in seconds, deepUsesHelper, autoClaim. Criteria for scan: since_days (30), limit (100), skip, query, deep, fields, sender_domains,
 *  skip_own, order; the rest goes to the helper as it is (camelCase keys become snake_case). Nothing here rejects. */
export function famMailRouter({ runHelper = null, helperAvailable = null, sourceGetter = null, interest = null, watermarkGet = null, watermarkSet = null,
  claimKind = "", page = 100, maxPages = 6, registerEveryS = 21600, sphere = null, hub = null, clock = () => Date.now() / 1000,
  deepUsesHelper = false, autoClaim = false } = {}) {
  const api = () => hub || { mailAvailable, mailRegisterInterest, mailMessages, mailClaim };
  const pageSize = Math.max(1, Math.trunc(page));
  const pages = Math.max(1, Math.trunc(maxPages));
  let wmMem = 0;
  let registeredAt = 0;
  let registeredSig = "";
  let pending = null;
  const router = { lastSource: "", lastError: "", lastMeta: {} };

  const mode = async () => {
    let v;
    try { v = String((await callValue(sourceGetter)) ?? "auto").trim().toLowerCase(); } catch { return "auto"; }
    if (v === "own" || v === "helper") v = "faustus";
    return MAIL_SOURCES.includes(v) ? v : "auto";
  };
  const hubUp = async () => { try { return Boolean(await api().mailAvailable()); } catch { return false; } };
  const helperUp = async () => {
    if (mailIsolation()) return false;
    try { return typeof helperAvailable === "function" ? Boolean(await helperAvailable()) : typeof runHelper === "function"; } catch { return false; }
  };
  const sourceNow = async ({ deep = false } = {}) => {
    const m = await mode();
    if (m === "faustus") return "faustus";
    if (m === "hub") return "hub";
    if (deep && deepUsesHelper && (await helperUp())) return "faustus";
    return (await hubUp()) ? "hub" : "faustus";
  };
  const watermark = async () => { try { return Math.trunc(Number(await (watermarkGet ? watermarkGet() : wmMem)) || 0); } catch { return 0; } };

  async function ensureInterest(criteria = {}, { force = false } = {}) {
    let spec;
    try { spec = typeof interest === "function" ? await interest(criteria) : interest; } catch { spec = null; }
    if (!spec || typeof spec !== "object" || !Object.keys(spec).length) return { ok: true, skipped: "no interest" };
    const sig = JSON.stringify(spec) + "|" + String(sphere || "");
    if (!force && sig === registeredSig && clock() - registeredAt < registerEveryS) return { ok: true, cached: true };
    let answer;
    try { answer = sphere ? await api().mailRegisterInterest(spec, { sphere }) : await api().mailRegisterInterest(spec); }
    catch (e) { return { ok: false, error: `hub interest: ${(e && e.name) || "error"}` }; }
    if (answer && answer.ok) { registeredAt = clock(); registeredSig = sig; return { ok: true }; }
    return { ok: false, error: String((answer && answer.error) || "the hub refused the interest") };
  }

  const pick = (c, camel, snake, dflt) => (c[camel] !== undefined ? c[camel] : c[snake] !== undefined ? c[snake] : dflt);
  const sortRows = (rows, order) => (order === "asc" || order === "desc"
    ? rows.sort((a, b) => ((a.ts || 0) - (b.ts || 0)) * (order === "desc" ? -1 : 1)) : rows);

  async function scanHelper(c, fallbackFrom = "") {
    const isolated = typeof runHelper === "function" && mailIsolation();
    if (isolated) return { ...isolated, source: "faustus", messages: [], more: false, pending_since: null, fallback_from: fallbackFrom };
    const limit = Math.trunc(Number(pick(c, "limit", "max", 100)) || 100);
    const payload = {};
    for (const [k, v] of Object.entries(c)) if (!ROUTER_KEYS.has(k) && !ROUTER_KEYS.has(snakeKey(k)) && k !== "order") payload[snakeKey(k)] = v;
    for (const [camel, snake] of [["sinceDays", "since_days"], ["senderDomains", "sender_domains"], ["skipOwn", "skip_own"]]) {
      const v = c[camel] !== undefined ? c[camel] : c[snake];
      if (v !== undefined) payload[snake] = v;
    }
    payload.max = limit;
    if (payload.since_days === undefined) payload.since_days = 30;
    let res;
    try { res = typeof runHelper === "function" ? await runHelper("scan", payload, 180_000) : { ok: false, error: "no mail helper configured" }; }
    catch (e) { res = { ok: false, error: `mail helper: ${(e && e.name) || "error"}` }; }
    if (!res || typeof res !== "object" || !res.ok) {
      return { ok: false, source: "faustus", error: String((res && res.error) || "the mail helper failed"), messages: [], more: false, pending_since: null, fallback_from: fallbackFrom };
    }
    const rows = sortRows((res.messages || []).filter((m) => m && typeof m === "object"), c.order);
    return { ok: true, source: "faustus", error: "", messages: rows, more: false, pending_since: null, accounts: res.accounts || [], read: rows.length, fallback_from: fallbackFrom };
  }

  async function scanHub(c) {
    const fail = (error) => ({ ok: false, source: "hub", error, messages: [], more: false, pending_since: null });
    const reg = await ensureInterest(c);
    if (!reg.ok) return fail(String(reg.error || "hub interest failed").slice(0, 200));
    const limit = Math.max(1, Math.trunc(Number(pick(c, "limit", "max", 100)) || 100));
    const deep = Boolean(c.deep);
    const days = Number(pick(c, "sinceDays", "since_days", 30)) || 30;
    const known = new Set((c.skip || []).map(String));
    const words = String(c.query || "").toLowerCase().split(/\s+/).filter(Boolean);
    const domains = (pick(c, "senderDomains", "sender_domains", []) || []).map((d) => String(d).toLowerCase().replace(/^@/, "")).filter(Boolean);
    const skipOwn = Boolean(pick(c, "skipOwn", "skip_own", false));
    const wm = deep ? 0 : await watermark();
    const cutoff = deep || wm === 0 ? clock() - days * 86400 : 0;
    const out = [];
    let last = wm; let read = 0; let gotAny = false; let more = false;
    for (let i = 0; i < pages; i += 1) {
      const opts = { sinceId: last, limit: pageSize, full: true };
      if (c.fields) opts.fields = c.fields;
      const pg = await api().mailMessages(opts);
      if (!pg || !pg.ok) { if (!read) return fail(String((pg && pg.error) || "the hub did not answer")); break; }
      const rows = (pg.messages || []).filter((m) => m && typeof m === "object");
      if (!rows.length) { last = Math.max(last, Number(pg.last_id) || last); break; }
      gotAny = true; read += rows.length;
      let full = false;
      for (const m of rows) {
        last = Math.max(last, Number(m.id) || 0);
        if (known.has(String(m.message_id || ""))) continue;
        if (cutoff && m.ts && Number(m.ts) < cutoff) continue;
        if (skipOwn && m.from_self) continue;
        if (domains.length) { const dom = mailDomain(m.from_address || m.from_addr); if (!domains.some((d) => dom === d || dom.endsWith(`.${d}`))) continue; }
        if (words.length) {
          const hay = ["subject", "text", "from_address", "from_name"].map((k) => String(m[k] ?? "")).join(" ").toLowerCase();
          if (!words.every((w) => hay.includes(w))) continue;
        }
        m.hub_id = m.id;
        if (m.account === undefined || m.account === "") m.account = m.source || "hub";
        out.push(m);
        if (out.length >= limit) { full = true; break; }
      }
      if (full) { more = true; break; }
      more = rows.length >= pageSize;
      if (!more) break;
    }
    sortRows(out, c.order);
    const pend = deep ? null : (gotAny || last !== wm ? last : null);
    return { ok: true, source: "hub", error: "", messages: out, more, pending_since: pend, read, accounts: [{ account: "hub gateway", matches: out.length }] };
  }

  async function claim(messages, ref = "", kind = null) {
    const rows = (Array.isArray(messages) ? messages : [messages]).filter((m) => m && typeof m === "object");
    const groups = new Map();
    for (const m of rows) {
      if (m.hub_id === undefined || m.hub_id === null || m.hub_id === "") continue;
      const n = Number(m.hub_id);
      if (!Number.isFinite(n)) continue;
      let r;
      try { r = String(typeof ref === "function" ? ref(m) : ref || ""); } catch { continue; }
      if (!groups.has(r)) groups.set(r, []);
      groups.get(r).push(Math.trunc(n));
    }
    let claimed = 0;
    for (const [r, ids] of groups) {
      try { const res = await api().mailClaim(ids, String(kind || claimKind), r); claimed += Number(res && res.claimed) || 0; } catch { /* a hint */ }
    }
    return { ok: true, claimed, groups: groups.size };
  }

  async function scanEx(criteria = {}) {
    const c = { ...criteria };
    const use = await sourceNow({ deep: Boolean(c.deep) });
    let answer;
    if (use === "hub") {
      answer = await scanHub(c);
      if (!answer.ok && (await mode()) === "auto") answer = await scanHelper(c, answer.error || "");
    } else {
      answer = await scanHelper(c);
    }
    pending = answer.pending_since === undefined ? null : answer.pending_since;
    router.lastSource = answer.ok ? answer.source : "";
    router.lastError = answer.ok ? "" : String(answer.error || "");
    const { messages: _m, ...meta } = answer;
    router.lastMeta = meta;
    if (answer.ok && autoClaim && answer.source === "hub") await claim(answer.messages);
    return answer;
  }

  return Object.assign(router, {
    mode, hubUp, helperUp, sourceNow, watermark, ensureInterest, scanEx, claim,
    forgetInterest() { registeredAt = 0; registeredSig = ""; },
    async scan(criteria = {}) { return [...((await scanEx(criteria)).messages || [])]; },
    async commit() {
      const p = pending; pending = null;
      if (p === null || p === undefined) return;
      if (watermarkSet) await watermarkSet(p); else wmMem = Math.trunc(Number(p));
    },
    async status() {
      const m = await mode();
      const up = m !== "faustus" ? await hubUp() : false;
      const effective = await sourceNow();
      const isolated = effective === "faustus" && typeof runHelper === "function" && mailIsolation();
      return { setting: m, effective, hub_available: up, helper_available: await helperUp(), interest_registered: Boolean(registeredSig),
        hub_since_id: await watermark(), last_source: router.lastSource, last_error: isolated ? isolated.error : router.lastError,
        ...(isolated ? { isolated: isolated.isolated } : {}) };
    },
  });
}

// agenda.js — the agenda contract, from a Node (Express) app: GET /api/family/agenda (part of hoard-link.js; the
// coordinator merges js/parts/*.js into it, so `state` and `readText` below are the ones defined at the top of that
// file). The twin of hoard_link/fam_agenda.py.
//
// The hub's Today view and the family calendar (.ics) ask every running app what is coming up for the person. The app
// answers with a provider: one function returning plain objects for a date range.
//
//   family.configure({ app: "kafka", dataDir: DATA_DIR });
//   family.installAgenda(app, async (from, to, sphere) => [      // from/to: "YYYY-MM-DD" strings; sphere: "" for everything
//     { id: "kafka:deadline:41", title: "Renew the lease", start: "2026-10-05", kind: "deadline", priority: "high",
//       url: "http://127.0.0.1:5200/#/deadlines/41" },
//   ]);
//
// Call it before the app's SPA catch-all route (Express matches routes in order). The bearer token is the app's own
// (state.tokenFile, read on every request). A provider that throws gives { ok: false, error, items: [] }, never a 500.
// Item keys: id, title, start (YYYY-MM-DD or an ISO date-time), end, all_day, kind (AGENDA_KINDS), priority (low, normal,
// high, urgent), url, detail, sphere. A Date object works for start/end (it is written as a UTC date-time).
// Optional: uri, same (other addresses of the same thing), origin {uri, key, revision} (a copy of another app's date), tz /
// end_tz (the zone whose clock start / end are read on), place, person, busy, minutes (how long the work takes), can (move,
// time, resize, done, remove, rename) and fixed {es, en} (who sets a date that cannot be moved).
//
// `can` needs a function that does it:
//
//   family.installAgenda(app, provider, { change: async (c) => {     // c.action, c.ref, c.start, c.end, c.allDay, c.title…
//     const row = get(c.ref);
//     if (!row) throw family.agendaError("gone", "Ese recordatorio ya no existe", "That reminder is gone");
//     update(c.ref, { due: c.start });
//     return { undo: { action: "move", start: row.due } };          // what puts it back
//   } });

export const AGENDA_PATH = "/api/family/agenda";
export const AGENDA_KINDS = ["deadline", "delivery", "birthday", "followup", "maintenance", "release", "review", "cards", "incident", "publish", "renewal", "exam",
  "appointment", "task", "block", "trip", "travel", "stay", "play", "meal", "print", "other"];
const AGENDA_CAN = ["move", "time", "resize", "done", "remove", "rename"];
const AGENDA_ACTIONS = ["move", "done", "reopen", "remove", "rename", "add"];
const AGENDA_PRIORITIES = ["low", "normal", "high", "urgent"];
const AGENDA_MAX_ITEMS = 2000;
const AGENDA_MAX_SPAN_DAYS = 400;

const agendaPad = (n) => String(n).padStart(2, "0");
const agendaIsoDay = (d) => `${d.getUTCFullYear()}-${agendaPad(d.getUTCMonth() + 1)}-${agendaPad(d.getUTCDate())}`;
const agendaClip = (v, n) => String(v ?? "").split(/\s+/).filter(Boolean).join(" ").slice(0, n);

function agendaValidDay(text) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
  if (!m) return null;
  const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
  return agendaIsoDay(d) === text ? text : null;
}

/** A date, a Date or an ISO string → { day: "YYYY-MM-DD", time: "HH:MM:SS+02:00" | "HH:MM:SS" | null, ms } or null. */
export function agendaParseWhen(value) {
  if (value instanceof Date) {
    if (Number.isNaN(value.getTime())) return null;
    const iso = value.toISOString();
    return { day: iso.slice(0, 10), time: iso.slice(11, 19) + "+00:00", ms: value.getTime() };
  }
  if (typeof value !== "string") return null;
  const text = value.trim();
  if (!text) return null;
  const day = agendaValidDay(text);
  if (day) return { day, time: null, ms: Date.parse(day + "T00:00:00Z") };
  const m = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?\s*(Z|z|[+-]\d{2}:?\d{2})?$/.exec(text);
  if (!m || !agendaValidDay(m[1]) || +m[2] > 23 || +m[3] > 59 || +(m[4] || 0) > 59) return null;
  let zone = m[5] || "";
  if (zone === "Z" || zone === "z") zone = "+00:00";
  else if (zone && !zone.includes(":")) zone = zone.slice(0, 3) + ":" + zone.slice(3);
  const time = `${m[2]}:${m[3]}:${m[4] || "00"}${zone}`;
  return { day: m[1], time, ms: Date.parse(`${m[1]}T${time}`) };
}

/** One provider item → the contract's shape, or null when it cannot be shown (no title, no usable start). */
export function agendaNormalizeItem(raw, { app = "", defaultSphere = "" } = {}) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const title = agendaClip(raw.title, 200);
  const start = agendaParseWhen(raw.start);
  if (!title || !start) return null;
  const allDay = start.time === null ? true : (typeof raw.all_day === "boolean" ? raw.all_day : false);
  const outStart = allDay ? start.day : `${start.day}T${start.time}`;
  let outEnd = null;
  const end = agendaParseWhen(raw.end);
  if (end) {
    if (allDay) { if (end.day >= start.day) outEnd = end.day; }
    else if (end.time !== null && end.ms >= start.ms) outEnd = `${end.day}T${end.time}`;
  }
  const kind = String(raw.kind ?? "").trim().toLowerCase();
  const priority = String(raw.priority ?? "").trim().toLowerCase();
  const url = String(raw.url ?? "").trim();
  let id = agendaClip(raw.id, 160).replace(/ /g, "_");
  const outKind = AGENDA_KINDS.includes(kind) ? kind : "other";
  if (!id) {
    let h = 0;
    for (const ch of `${title}|${outStart}`) h = (Math.imul(h, 31) + ch.codePointAt(0)) >>> 0;
    id = `${app || "app"}:${outKind}:${h.toString(16).padStart(8, "0")}`;
  } else if (!id.includes(":") && app) id = `${app}:${id}`;
  const item = {
    id, title, start: outStart, all_day: allDay, kind: outKind,
    priority: AGENDA_PRIORITIES.includes(priority) ? priority : "normal",
    url: /^(https?|hoard):\/\/\S+$/i.test(url) ? url.slice(0, 500) : "",
    detail: agendaClip(raw.detail, 300),
    sphere: agendaClip(raw.sphere, 40).toLowerCase() || defaultSphere,
  };
  if (outEnd) item.end = outEnd;
  return Object.assign(item, agendaExtras(raw));
}

const agendaWords = (value, n = 120) => {
  if (value && typeof value === "object") {
    const out = {};
    for (const lang of ["es", "en"]) if (agendaClip(value[lang], n)) out[lang] = agendaClip(value[lang], n);
    return Object.keys(out).length ? out : "";
  }
  return agendaClip(value, n);
};

/** The optional keys, only those that say something. */
function agendaExtras(raw) {
  const out = {};
  for (const [key, size] of [["dedupe_key", 200], ["place", 200], ["tz", 60], ["end_tz", 60], ["person", 120], ["due", 25]]) {
    const text = agendaClip(raw[key], size);
    if (text) out[key] = text;
  }
  const uri = agendaClip(raw.uri, 300);
  if (/^hoard:\/\//i.test(uri)) out.uri = uri;
  const same = (Array.isArray(raw.same) ? raw.same : [raw.same]).filter(Boolean).map((x) => agendaClip(x, 300)).slice(0, 8);
  if (same.length) out.same = same;
  const details = raw.details && typeof raw.details === "object" ? raw.details : {};
  const origin = raw.origin && typeof raw.origin === "object" ? raw.origin : details.original;
  if (origin && typeof origin === "object" && agendaClip(origin.uri, 300)) {
    const key = agendaClip(origin.key || details.key, 160);
    out.origin = { uri: agendaClip(origin.uri, 300), ...(key && { key }), ...(origin.revision != null && { revision: agendaClip(origin.revision, 120) }) };
  }
  const minutes = Math.trunc(Number(raw.minutes) || 0);
  if (minutes > 0 && minutes <= 60000) out.minutes = minutes;
  if (typeof raw.busy === "boolean") out.busy = raw.busy;
  const can = Array.isArray(raw.can) ? AGENDA_CAN.filter((c) => raw.can.includes(c)) : [];
  if (can.length) out.can = can;
  const fixed = agendaWords(raw.fixed);
  if (fixed) out.fixed = fixed;
  return out;
}

export function agendaNormalizeItems(result, opts = {}) {
  const list = Array.isArray(result) ? result : (result && Array.isArray(result.items) ? result.items : []);
  const out = [];
  const seen = new Set();
  for (const raw of list) {
    const item = agendaNormalizeItem(raw, opts);
    if (!item || seen.has(item.id)) continue;
    seen.add(item.id);
    out.push(item);
    if (out.length >= AGENDA_MAX_ITEMS) break;
  }
  return out;
}

/** The window an agenda request asks for (defaults today-7 … today+60; bad values fall back; swapped when inverted; capped). */
export function agendaRange(from, to, now = new Date()) {
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  const a = agendaParseWhen(from);
  const b = agendaParseWhen(to);
  let start = a ? Date.parse(a.day + "T00:00:00Z") : today - 7 * 86400000;
  let end = b ? Date.parse(b.day + "T00:00:00Z") : today + 60 * 86400000;
  if (end < start) [start, end] = [end, start];
  if ((end - start) / 86400000 > AGENDA_MAX_SPAN_DAYS) end = start + AGENDA_MAX_SPAN_DAYS * 86400000;
  return [agendaIsoDay(new Date(start)), agendaIsoDay(new Date(end))];
}

/** Run a provider for a request and return the response body. Never throws. */
export async function agendaAnswer(provider, from, to, sphere = "", now = new Date()) {
  const [f, t] = agendaRange(from, to, now);
  const sph = agendaClip(sphere, 40).toLowerCase();
  try {
    const result = await provider(f, t, sph);
    return { ok: true, items: agendaNormalizeItems(result, { app: state.app || "" }), from: f, to: t, sphere: sph };
  } catch (e) {
    return { ok: false, error: `${(e && e.name) || "Error"}: ${(e && e.message) || e}`.slice(0, 300), items: [], from: f, to: t, sphere: sph };
  }
}

function agendaTokenOk(given, tokenFile) {
  const expected = readText(tokenFile || state.tokenFile);
  if (!given || !expected || given.length !== expected.length) return false;
  let diff = 0;
  for (let i = 0; i < given.length; i++) diff |= given.charCodeAt(i) ^ expected.charCodeAt(i);
  return diff === 0;
}

/** A change that cannot be made. code: gone, fixed, conflict, invalid; the words go to the person. */
export function agendaError(code, es, en) {
  return Object.assign(new Error(en || es || code), { agenda: { code, error: { es: es || en || code, en: en || es || code } } });
}

/** The body of a change request, checked: { action, id, kind, ref, start, end, allDay, title, minutes, tz, person, place, notes, rule }. */
export function agendaParseChange(raw) {
  if (!raw || typeof raw !== "object" || !AGENDA_ACTIONS.includes(raw.action)) throw agendaError("invalid", "No entiendo ese cambio", "That change is not understood");
  const id = agendaClip(raw.id, 200);
  if (raw.action !== "add" && !id) throw agendaError("invalid", "Falta qué cambiar", "What to change is missing");
  const start = agendaParseWhen(raw.start), end = agendaParseWhen(raw.end);
  if (["move", "add"].includes(raw.action) && !start) throw agendaError("invalid", "Falta la fecha", "The date is missing");
  const allDay = !start || start.time === null || raw.all_day === true;
  const value = (when) => (!when ? null : allDay || when.time === null ? when.day : `${when.day}T${when.time}`);
  const title = agendaClip(raw.title, 200);
  if (["rename", "add"].includes(raw.action) && !title) throw agendaError("invalid", "Falta el nombre", "The name is missing");
  const parts = id.split(":");
  return { action: raw.action, id, kind: String(raw.kind || (parts.length > 2 ? parts[1] : "")), ref: parts.length > 2 ? parts.slice(2).join(":") : parts.at(-1),
    start: value(start), end: value(end), allDay, title, minutes: Math.trunc(Number(raw.minutes) || 0) || null, tz: agendaClip(raw.tz, 60),
    person: agendaClip(raw.person, 120), place: agendaClip(raw.place, 200), notes: String(raw.notes || "").slice(0, 2000), rule: agendaClip(raw.rule, 200), raw };
}

/** Run a change and return { status, body }. Never throws. */
export async function agendaAnswerChange(change, raw) {
  try {
    const asked = agendaParseChange(raw);
    const { id, undo, item, ...rest } = (await change(asked)) || {};
    return { status: 200, body: { ok: true, id: id || asked.id, action: asked.action, ...rest, ...(undo && { undo: { id: asked.id, ...undo } }),
      ...(item && { item: agendaNormalizeItem(item, { app: state.app || "" }) }) } };
  } catch (e) {
    if (e && e.agenda) return { status: { gone: 404, invalid: 400 }[e.agenda.code] || 409, body: { ok: false, ...e.agenda } };
    const text = `${(e && e.name) || "Error"}: ${(e && e.message) || e}`.slice(0, 300);
    return { status: 500, body: { ok: false, code: "error", error: { es: text, en: text } } };
  }
}

/** Express: add GET /api/family/agenda and, with `change`, POST /api/family/agenda/change. The caller must send this app's own
 *  bearer token. Returns { installed, path, change }. */
export function installAgenda(app, provider, { path = AGENDA_PATH, tokenFile = null, change = null } = {}) {
  const allowed = (req) => {
    const auth = String((req.headers && req.headers.authorization) || "");
    return agendaTokenOk(auth.toLowerCase().startsWith("bearer ") ? auth.slice(7).trim() : "", tokenFile);
  };
  if (change) app.post(`${path}/change`, async (req, res) => {
    if (!allowed(req)) return res.status(401).json({ ok: false, error: "a family bearer token is required" });
    let raw = req.body;
    if (raw === undefined) {                       // before the app's own JSON parser
      const chunks = [];
      for await (const chunk of req) chunks.push(chunk);
      try { raw = JSON.parse(Buffer.concat(chunks).toString("utf8")); } catch { raw = null; }
    }
    const { status, body } = await agendaAnswerChange(change, raw);
    return res.status(status).json(body);
  });
  app.get(path, async (req, res) => {
    if (!allowed(req)) return res.status(401).json({ ok: false, error: "a family bearer token is required", items: [] });
    const q = req.query || {};
    const one = (v) => (Array.isArray(v) ? v[0] : v);
    return res.json(await agendaAnswer(provider, one(q.from), one(q.to), one(q.sphere) || ""));
  });
  return { installed: true, path, ...(change && { change: true }) };
}

// refs.js — references between apps, from a Node app (part of hoard-link.js; the coordinator merges js/parts/*.js
// into it, so `post`, `headers` and `findHubUrl` below are the ones defined at the top of that file).
//
//   family.refsLink("hoard://ledger/tx/12", "hoard://kafka/document/7", "purchase", { fromLabel: "Amazon 23.90 EUR" });
//   const g = await family.refsAround("hoard://ledger/tx/12");     // { ok, nodes, edges }
//
// Both resolve (never reject): `{ ok: false, error: "hub unreachable" }` when the hub is down. The hub accepts a link
// only when one end is a record of the calling app (its bearer token says who it is).

async function refsGet(p, timeoutMs) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const res = await fetch(findHubUrl() + p, { headers: headers(), signal: ctl.signal });
    let data = null;
    try { data = await res.json(); } catch { data = null; }
    return { status: res.status, data };
  } catch (e) {
    return { status: null, data: { error: String((e && e.message) || e) } };
  } finally {
    clearTimeout(timer);
  }
}

function refsAnswer({ status, data }) {
  if (status === null) return { ok: false, error: "hub unreachable" };
  if (data && typeof data === "object") { if (data.ok === undefined) data.ok = status >= 200 && status < 300; return data; }
  return { ok: status >= 200 && status < 300, status };
}

/** Record `from --rel--> to` in the hub. Idempotent. */
export async function refsLink(from, to, rel = "related", { fromLabel = "", toLabel = "", note = "", timeoutMs = 5000 } = {}) {
  return refsAnswer(await post("/api/refs", { from, to, rel, from_label: fromLabel, to_label: toLabel, note }, timeoutMs));
}

/** The records linked to `uri` within `depth` hops: { ok, nodes: [{uri, app, kind, id, label, app_url}], edges }. */
export async function refsAround(uri, depth = 1, { timeoutMs = 5000 } = {}) {
  return refsAnswer(await refsGet(`/api/refs?uri=${encodeURIComponent(uri)}&depth=${Number(depth) || 1}`, timeoutMs));
}

/** Remove a link this app owns. */
export async function refsUnlink(from, to, rel = "", { timeoutMs = 5000 } = {}) {
  return refsAnswer(await post("/api/refs/remove", { from, to, ...(rel ? { rel } : {}) }, timeoutMs));
}
