// fam-services.js — the Node twin of hoard_link/{fam_media,fam_docs,fam_embed,fam_know}.py: media, document, embedding and knowledge
// services, called through the hub (`call` of ../hoard-link.js). ESM, no npm dependencies, Node 18+.
//
//   import { mediaDownload, transcribe, docsExtract, embedTexts } from "./hoard-commons/fam-services.js";
//
//   const got = await mediaDownload("https://youtu.be/xyz", { format: "audio", sections: [[30, 75]] });
//   if (got.ok) { const t = await transcribe(got.path, { language: "auto", progress: (f) => log(f) }); ... }
//
// The contract (owners, tool names, arguments, result shapes, errors, polling) is docs/commons/services.md. The names are the Python
// ones in camelCase; options are one trailing camelCase object (`timeoutS`, not `timeoutMs`: seconds, like the Python keyword). Nothing
// throws: a failure is { ok: false, error, via, kind } with `via` = the owner app and `kind` = hub_down | app_down | app_missing |
// tool_missing | timeout | auth | tool_error | client_error (a hub that does not answer says "hub unreachable"). There are no local
// fallbacks here (the Python clients have them for speech to text, text to speech, extraction and embeddings).
//
// Long work follows the waiting rule (hoard-commons/server.js MAX_WAIT_S): the first call waits at most 150 s, then the status tool is
// polled with the same cap until `timeoutS`; past it the answer has kind "timeout" and the id, and the work goes on.

import fs from "node:fs";
import { randomUUID } from "node:crypto";
import path from "node:path";
import { call, status as familyStatus, mailCompose, mailSendStatus, readKnowOutbox } from "../hoard-link.js";
import { writeTextAtomic } from "./server.js";

const serviceContract = JSON.parse(fs.readFileSync(new URL("./family-services.json", import.meta.url), "utf8"));
export const OWNERS = Object.freeze(Object.fromEntries(Object.entries(serviceContract.services).map(([name, spec]) => [name, spec.owner])));

export const mailStatus = ({ timeoutS = 10 } = {}) => mailSendStatus({ timeoutMs: timeoutS * 1000 });
/** Draft by default; only explicit mode=send sends. Absolute attachment paths live on the gateway machine. */
export const mailSend = async (to, subject, body, { mode = "draft", cc = [], bcc = [], attachments = [], html = "", account = "", fromName = "", timeoutS = 70 } = {}) =>
  mailCompose({ to, subject, body, mode, cc, bcc, attachments, html, account, from_name: fromName }, { timeoutMs: timeoutS * 1000 });
export const HUB_MAX_S = 900;
export const HUB_MARGIN_S = 20;
export const MAX_WAIT_S = 150;
export const MAX_TTS_CHARS = 20000;
const CACHE_MS = 30000;
const UNAVAILABLE = new Set(["hub_down", "app_down", "app_missing", "tool_missing"]);
const DONE_STATES = ["done", "error", "cancelled", "interrupted", "failed"];
const ACTIVE_DOWNLOAD = ["queued", "downloading", "processing"];
const { media: LINKS, docs: KAFKA, embed: EMBED_OWNER, know: MOPPLE } = OWNERS;
const previousOwners = serviceContract.previous_owners || {};
const { stt: FUNES = OWNERS.stt, tts: PROSPERO = OWNERS.tts } = previousOwners;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);

export function clampWait(waitS) {
  const v = Number(waitS);
  if (!Number.isFinite(v) || v < 0) return 0;
  return Math.min(v, MAX_WAIT_S);
}

function hubTimeout(seconds) {
  let v = Number(seconds);
  if (!Number.isFinite(v)) v = 120;
  return Math.max(1, Math.min(v, HUB_MAX_S));
}

function fail(kind, error, extra = {}) {
  return { ok: false, kind, error, data: null, status: null, ...extra };
}

export const isUnavailable = (res) => !res.ok && UNAVAILABLE.has(res.kind);

function errText(v) {
  if (typeof v === "string") return v;
  if (isObj(v)) for (const k of ["error", "message", "detail"]) if (v[k]) return errText(v[k]);
  return "";
}

function unknownTool(low) {
  return (low.includes("tool") && ["unknown", "not found", "no existe", "desconoc", "no such"].some((w) => low.includes(w))) || ["not found", "http 404", ""].includes(low.replace(/^[ .]+|[ .]+$/g, ""));
}

/** One tool of `owner` through the hub, classified: { ok, data, error, kind, status, ms }. */
export async function callTool(owner, tool, args = {}, { timeoutS = 120 } = {}) {
  const timeout = hubTimeout(timeoutS);
  const t0 = Date.now();
  let raw;
  try {
    raw = await call(owner, tool, args || {}, { timeoutMs: timeout * 1000 });
  } catch (e) {
    return fail("hub_down", "hub unreachable", { detail: String(e && e.message || e) });
  }
  const elapsed = (Date.now() - t0) / 1000;
  if (!isObj(raw)) return fail("tool_error", "unexpected answer from the hub");
  const st = raw.status === undefined ? null : raw.status;
  const ms = raw.ms;
  const error = errText(raw.error);
  const routing = raw.service_owner ? { serviceOwner: raw.service_owner } : {};
  if (st === null && !raw.ok) {
    if (elapsed >= timeout * 0.95) return fail("timeout", `timeout after ${Math.round(timeout)}s`, { ms, ...routing });
    if (error.includes("hub not reachable") || !("contract" in raw)) return fail("hub_down", "hub unreachable", { detail: error, ...routing });
    return fail("app_down", `${routing.serviceOwner || owner} unreachable`, { detail: error, ms, ...routing });
  }
  if (!raw.ok) {
    const low = error.toLowerCase();
    if (st === 401) return fail("auth", error || "the hub refused this app's token", { status: 401, ms, ...routing });
    if (st === 404 && low.includes("unknown app")) return fail("app_missing", `${routing.serviceOwner || owner} is not registered in the hub`, { status: 404, ms, ...routing });
    if (st === 404 && unknownTool(low)) return fail("tool_missing", `${routing.serviceOwner || owner} has no tool ${tool} (update the app)`, { status: 404, detail: error, ms, ...routing });
    return fail("tool_error", error || `HTTP ${st}`, { status: st, ms, ...routing });
  }
  const data = raw.result;
  if (isObj(data) && data.ok === false && !("status" in data)) return fail("tool_error", errText(data) || "the tool failed", { status: st, data, ms, ...routing });
  return { ok: true, kind: "", error: "", data, status: st, ms, ...routing };
}

function publicError(res, via) {
  const out = { ok: false, error: String(res.error || "failed"), via, kind: String(res.kind || "tool_error") };
  if (res.detail && res.kind !== "hub_down" && res.kind !== "app_down") out.detail = res.detail;
  if (isObj(res.data)) out.result = res.data;
  return out;
}

const safe = (via, fn) => async (...a) => {
  try { return await fn(...a); } catch (e) { return { ok: false, error: `${e && e.name || "Error"}: ${e && e.message || e}`.slice(0, 300), via, kind: "client_error" }; }
};

const asPath = (p) => (p ? path.resolve(String(p)) : "");
const asRef = (p) => { const s = String(p ?? "").trim(); return /^d_[^\\/]*$/.test(s) ? s : asPath(s); };
const asRefs = (v) => (v === undefined || v === null ? [] : (Array.isArray(v) ? v : [v])).map(asRef);

function cleanArgs(o) {
  const out = {};
  for (const [k, v] of Object.entries(o)) {
    if (v === undefined || v === null || v === "" || (Array.isArray(v) && !v.length)) continue;
    out[k] = v;
  }
  return out;
}

const defaultDone = (d) => { const s = isObj(d) ? d.status : undefined; return s === undefined || s === null || DONE_STATES.includes(String(s).toLowerCase()); };

function fraction(v) {
  if (typeof v !== "number" || !Number.isFinite(v)) return null;
  return Math.max(0, Math.min(1, v > 1 ? v / 100 : v));
}

/** Start a long job and follow it (see the file header). Returns the final callTool answer, or kind "timeout" with { data, jobId }. */
export async function runJob(owner, startTool, startArgs, statusTool, { timeoutS, idField = "job_id", idArg = "job_id", waitArg = "wait_s", statusWaitArg = "", minWait = 0,
  isDone = defaultDone, onData = null } = {}) {
  const deadline = Date.now() + Math.max(1, Number(timeoutS)) * 1000;
  let chunk = Math.max(clampWait(Math.min(MAX_WAIT_S, timeoutS)), minWait);
  let res = await callTool(owner, startTool, { ...startArgs, [waitArg]: chunk }, { timeoutS: chunk + HUB_MARGIN_S });
  for (;;) {
    if (!res.ok) return res;
    const data = res.data;
    if (isObj(data) && onData) { try { onData(data); } catch { /* a progress callback must not break the job */ } }
    if (isDone(data)) return res;
    const jobId = isObj(data) ? data[idField] : null;
    const remaining = (deadline - Date.now()) / 1000;
    if (!jobId || remaining <= 0.5) return { ...fail("timeout", `still running after ${Math.round(timeoutS)}s`, { status: res.status }),
      data: isObj(data) ? data : null, jobId, serviceOwner: res.serviceOwner };
    chunk = Math.max(clampWait(Math.min(MAX_WAIT_S, remaining)), minWait);
    const polled = Date.now();
    const previous = res;
    res = await callTool(owner, statusTool, { [idArg]: jobId, [statusWaitArg || waitArg]: chunk }, { timeoutS: chunk + HUB_MARGIN_S });
    if (!res.ok && previous.serviceOwner) return { ...res, serviceOwner: previous.serviceOwner, jobId, data };
    if (res.ok && !isDone(res.data) && Date.now() - polled < 200) await sleep(Math.min(250, Math.max(0, deadline - Date.now())));
  }
}

// ---- availability --------------------------------------------------------------------------------------------------------------

const availCache = new Map();

/** Voice checks cache confirmed states for 30 s and retry indeterminate results. */
export async function serviceAvailable(service, timeoutMs) {
  const name = String(service || "").toLowerCase();
  if (name === "mail") return Boolean((await mailStatus({ timeoutS: (timeoutMs ?? 1000) / 1000 })).available);
  const owner = OWNERS[name] || String(service || "");
  const voice = ["stt", "tts", "dictation"].includes(name);
  const st = familyStatus();
  const key = `${st.hub}|${voice ? name : owner}`;
  const hit = availCache.get(key);
  if (hit && Date.now() - hit.at < CACHE_MS) return hit.ok;
  const aliases = serviceContract.voice_aliases || {};
  const addresses = [...new Set([owner, ...Object.keys(aliases).filter(alias => aliases[alias] === owner), previousOwners[name]].filter(Boolean))];
  // The Hub tries each voice catalogue for up to two seconds.
  const budget = timeoutMs ?? (voice ? 1000 + 2000 * addresses.length : 1000);
  let ok = null;
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), budget);
  try {
    let token = "";
    try { token = fs.readFileSync(st.tokenFile, "utf8").replace(/^﻿/, "").trim(); } catch { token = ""; }
    const options = { headers: { Accept: "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) }, signal: ctl.signal };
    async function get(route) {
      const res = await fetch(st.hub + route, options);
      return { status: res.status, body: res.status === 200 ? await res.json().catch(() => null) : null };
    }
    if (voice) {
      const { status, body } = await get("/api/services/status");
      const rows = Array.isArray(body?.services) ? body.services : null;
      const row = rows?.find(value => value?.service === name);
      if (row) {
        if (row.state !== "timed_out" && typeof row.available === "boolean") ok = row.available;
      } else if (rows || status === 404 || status === 405) {
        for (const app of addresses) {
          const route = "/api/apps/" + encodeURIComponent(app);
          const { body: current } = await get(route);
          if (current?.state === "running") { ok = true; break; }
          if (current?.state === "foreign") {
            const { body: catalogue } = await get(route + "/tools");
            const names = new Set(Array.isArray(catalogue?.tools) ? catalogue.tools.map(tool => tool?.name) : []);
            if (serviceContract.services[name].tools.every(tool => names.has(tool))) { ok = true; break; }
          }
        }
      }
    } else {
      const { body } = await get("/api/apps/" + encodeURIComponent(owner));
      ok = body?.state === "running" || body?.state === "foreign";
      if (body?.status_stale || body?.state === "unknown") return ok;
    }
  } catch { if (!voice) ok = false; } finally { clearTimeout(timer); }
  if (ok !== null) availCache.set(key, { at: Date.now(), ok });
  return ok === true;
}

export function forgetAvailability() { availCache.clear(); }

// ---- media: download from a link (Links) ----------------------------------------------------------------------------------------

const FORMATS = { auto: "auto", video: "video", audio: "audio", image: "image", mp3: "audio", mp4: "video", photo: "image", photos: "image", images: "image" };

function sectionsOf(value) {
  if (value === undefined || value === null || (Array.isArray(value) && !value.length)) return [null, ""];
  let pairs = value;
  if (!Array.isArray(pairs)) return [null, "sections must be a list of [start_s, end_s] pairs"];
  if (pairs.length === 2 && pairs.every((x) => typeof x === "number")) pairs = [pairs];
  const out = [];
  for (const pair of pairs) {
    if (!Array.isArray(pair) || pair.length < 2) return [null, "sections must be a list of [start_s, end_s] pairs"];
    const start = Number(pair[0]), end = Number(pair[1]);
    if (!(Number.isFinite(start) && Number.isFinite(end) && start >= 0 && start < end)) return [null, `bad section ${JSON.stringify(pair)}: need 0 <= start < end (seconds)`];
    out.push([start, end]);
  }
  return [out, ""];
}

function downloadView(data, error = "") {
  const view = isObj(data) ? { ...data } : {};
  if ("kind" in view) { view.media_kind = view.kind; delete view.kind; }
  let files = (Array.isArray(view.files) ? view.files : []).filter((f) => isObj(f) && f.path).map((f) => ({ ...f }));
  if (!files.length && view.path) { files = [{ path: view.path }]; if (view.status === undefined) view.status = "done"; }   // an owner that answers just { path }
  view.files = files;
  view.path = files.length ? files[0].path : null;
  const st = String(view.status || "");
  view.ok = Boolean(view.ok === undefined ? st === "done" : view.ok) && files.length > 0;
  view.via = LINKS;
  if (ACTIVE_DOWNLOAD.includes(st)) {
    Object.assign(view, { ok: false, still_running: true, kind: "timeout" });
    view.error = String(view.error || error || `still running (${st}); follow it with mediaStatus(id)`);
  } else if (!view.ok) {
    view.kind = "tool_error";
    view.error = String(view.error || error || (st === "done" ? "finished without files" : `download ${st || "failed"}`));
  }
  return view;
}

/** Download the media behind `url` with Links. Options: format (auto|video|audio|image), quality ("best" or a height), destDir, sections
 *  ([[start_s, end_s]]), maxDurationS, maxHeight, saveLink, playlist, maxItems, cookies ("auto" or a browser), wait (default true), timeoutS (150).
 *  Returns Links' view { ok, id, status, path, files: [{path, name, size, kind}], dir, title, ..., via: "links" }. */
export const mediaDownload = safe(LINKS, async (url, { format = "auto", quality = "best", destDir = null, sections = null, maxDurationS = null, maxHeight = null,
  saveLink = false, playlist = false, maxItems = 50, cookies = "auto", wait = true, timeoutS = 150 } = {}) => {
  const u = String(url ?? "").trim();
  if (!u) return { ok: false, error: "url is required", via: LINKS, kind: "client_error" };
  const [secs, bad] = sectionsOf(sections);
  if (bad) return { ok: false, error: bad, via: LINKS, kind: "client_error" };
  const dir = destDir ? asPath(destDir) : null;
  const args = cleanArgs({ url: u, format: FORMATS[String(format || "auto").trim().toLowerCase()] || String(format), quality: String(quality ?? "") || "best", dir, dest_dir: dir,
    sections: secs, max_duration_s: maxDurationS, max_height: maxHeight, save_link: Boolean(saveLink), playlist: Boolean(playlist), max_items: Math.trunc(maxItems), cookies_browser: cookies });
  return runDownload("media_download", args, wait, timeoutS);
});

/** media_download / media_audio_for_asr (same arguments and answer): start, then follow with media_status. */
async function runDownload(tool, args, wait, timeoutS) {
  if (!wait) {
    const r = await callTool(LINKS, tool, { ...args, wait: false }, { timeoutS: 30 });
    return r.ok ? downloadView(r.data) : publicError(r, LINKS);
  }
  const res = await runJob(LINKS, tool, { ...args, wait: true }, "media_status", { timeoutS: Number(timeoutS), idField: "id", idArg: "id", waitArg: "timeout_s",
    statusWaitArg: "wait_s", minWait: 5, isDone: (d) => !(isObj(d) && ACTIVE_DOWNLOAD.includes(String(d.status || ""))) });
  if (res.ok) return downloadView(res.data);
  const out = publicError(res, LINKS);
  if (res.kind === "timeout" && isObj(res.data)) {
    const v = downloadView(res.data, res.error);
    for (const [k, val] of Object.entries(v)) if (!["ok", "error", "via", "kind"].includes(k)) out[k] = val;
    out.still_running = true;
  }
  return out;
}

export const mediaStatus = safe(LINKS, async (id, { waitS = 0 } = {}) => {
  const w = clampWait(waitS);
  const r = await callTool(LINKS, "media_status", { id: String(id), wait_s: Math.trunc(w) }, { timeoutS: w + HUB_MARGIN_S });
  return r.ok ? downloadView(r.data) : publicError(r, LINKS);
});

export const mediaCancel = safe(LINKS, async (id) => {
  const r = await callTool(LINKS, "media_cancel", { id: String(id) }, { timeoutS: 30 });
  return r.ok ? downloadView(r.data) : publicError(r, LINKS);
});

export const mediaInfo = safe(LINKS, async (url) => {
  const args = { url: String(url ?? "").trim() };
  if (!args.url) return { ok: false, error: "url is required", via: LINKS, kind: "client_error" };
  let r = await callTool(LINKS, "media_info", args, { timeoutS: 120 });
  if (!r.ok && r.kind === "tool_missing") {
    r = await callTool(LINKS, "media_probe", args, { timeoutS: 120 });
    if (r.ok && isObj(r.data)) return { ok: true, thumbnail: "", subtitle_langs: [], ...r.data, partial: true, via: LINKS };
  }
  return r.ok ? { ok: true, ...(isObj(r.data) ? r.data : {}), via: LINKS } : publicError(r, LINKS);
});

export const mediaSubtitles = safe(LINKS, async (url, { langs = ["es", "en"] } = {}) => {
  const wanted = (Array.isArray(langs) ? langs : [langs]).map(String);
  const r = await callTool(LINKS, "media_subtitles", { url: String(url ?? "").trim(), langs: wanted }, { timeoutS: 120 });
  if (!r.ok) return publicError(r, LINKS);
  return { ok: true, text: "", cues: [], ...(isObj(r.data) ? r.data : {}), via: LINKS };
});

export const mediaAudioForAsr = safe(LINKS, async (url, { sections = null, timeoutS = 150 } = {}) => {
  const u = String(url ?? "").trim();
  if (!u) return { ok: false, error: "url is required", via: LINKS, kind: "client_error" };
  const [secs, bad] = sectionsOf(sections);
  if (bad) return { ok: false, error: bad, via: LINKS, kind: "client_error" };
  const got = await runDownload("media_audio_for_asr", cleanArgs({ url: u, sections: secs }), true, timeoutS);
  if (got.ok) return got;
  if (got.kind === "tool_missing") return { ...(await mediaDownload(u, { format: "audio", sections: secs, timeoutS })), converted: false };
  return got;
});

export const mediaTools = safe(LINKS, async ({ update = false } = {}) => {
  const r = await callTool(LINKS, "media_tools", { update: Boolean(update) }, { timeoutS: update ? 180 : 30 });
  return r.ok ? { ok: true, ...(isObj(r.data) ? r.data : {}), via: LINKS } : publicError(r, LINKS);
});

// ---- speech to text (Funes) ------------------------------------------------------------------------------------------------------

function normSegment(seg) {
  const s = isObj(seg) ? { ...seg } : { text: String(seg) };
  const start = s.start, end = s.end;
  delete s.start; delete s.end;
  s.start_s = Number(s.start_s ?? start) || 0;
  s.end_s = Number(s.end_s ?? end) || 0;
  s.text = String(s.text ?? "").trim();
  s.words = (Array.isArray(s.words) ? s.words : []).map((w) => {
    const x = isObj(w) ? { ...w } : { word: String(w) };
    const ws = x.start, we = x.end; delete x.start; delete x.end;
    x.start_s = Number(x.start_s ?? ws) || 0;
    x.end_s = Number(x.end_s ?? we) || 0;
    if (x.p === undefined && x.probability !== undefined) { x.p = x.probability; delete x.probability; }
    x.word = String(x.word ?? x.text ?? "");
    return x;
  });
  return s;
}

function transcriptOf(data, via) {
  const segments = (Array.isArray(data.segments) ? data.segments : []).map(normSegment);
  const text = String(data.text || "").trim() || segments.map((s) => s.text).filter(Boolean).join(" ").trim();
  const duration = Number(data.duration_s ?? data.duration) || (segments.length ? segments[segments.length - 1].end_s : 0);
  const out = { ok: true, language: String(data.language || ""), language_probability: Number(data.language_probability) || 0, duration_s: Math.round(duration * 1000) / 1000, text, segments,
    model: String(data.model || ""), device: String(data.device || ""), note: String(data.note || ""), stats: isObj(data.stats) ? data.stats : {}, via };
  if (data.job_id) out.job_id = data.job_id;
  return out;
}

const isDoneOk = (s) => ["done", "completed", "ok"].includes(String(s ?? "done").toLowerCase());

/** Speech to text through the Hub. Options: language ("auto"), model, wordTimestamps, initialPrompt, vad, timeoutS (600), progress(fraction).
 *  Returns the transcript with its provider in via. Keep job_id for status or cancellation. */
export const transcribe = safe(FUNES, async (file, { language = "auto", model = null, wordTimestamps = true, initialPrompt = "", vad = true, timeoutS = 600, progress = null } = {}) => {
  const src = asPath(file);
  if (!src) return { ok: false, error: "path is required", via: FUNES, kind: "client_error" };
  const args = cleanArgs({ path: src, language: String(language || "auto"), model, word_timestamps: Boolean(wordTimestamps), initial_prompt: String(initialPrompt || ""), vad: Boolean(vad) });
  const onData = progress ? (d) => { const f = fraction(d.progress); if (f !== null) progress(f); } : null;
  const res = await runJob(FUNES, "transcribe_file", args, "transcribe_status", { timeoutS: Number(timeoutS), onData });
  const via = res.serviceOwner || FUNES;
  if (res.ok) {
    const data = isObj(res.data) ? res.data : {};
    if (isDoneOk(data.status)) { if (progress) { try { progress(1); } catch { /* ignore */ } } return transcriptOf(data, via); }
    return { ...publicError(fail("tool_error", String(data.error || `transcription ${data.status}`), { data }), via), status: data.status, job_id: data.job_id };
  }
  const out = publicError(res, via);
  if (res.kind === "timeout" || res.jobId) {
    const job = isObj(res.data) ? res.data : {};
    Object.assign(out, { job_id: res.jobId || job.job_id, status: job.status || "running", still_running: true });
  }
  return out;
});

export const transcribeStatus = safe(FUNES, async (jobId, { waitS = 0 } = {}) => {
  const w = clampWait(waitS);
  const r = await callTool(FUNES, "transcribe_status", { job_id: String(jobId), wait_s: w }, { timeoutS: w + HUB_MARGIN_S });
  const via = r.serviceOwner || FUNES;
  if (!r.ok) return publicError(r, via);
  const data = isObj(r.data) ? r.data : {};
  const st = String(data.status ?? "done").toLowerCase();
  if (isDoneOk(st)) return transcriptOf(data, via);
  if (DONE_STATES.includes(st)) return { ok: false, error: String(data.error || `transcription ${st}`), via, kind: "tool_error", status: st, job_id: jobId };
  return { ok: false, error: `still running (${st})`, via, kind: "timeout", still_running: true, status: st, job_id: jobId, progress: data.progress };
});

export const transcribeCancel = safe(FUNES, async (jobId) => {
  const r = await callTool(FUNES, "transcribe_cancel", { job_id: String(jobId) }, { timeoutS: 30 });
  if (!r.ok) return publicError(r, r.serviceOwner || FUNES);
  return { ok: true, job_id: jobId, status: (isObj(r.data) && r.data.status) || "cancelled", via: r.serviceOwner || FUNES };
});

// ---- text to speech (Prospero) ---------------------------------------------------------------------------------------------------

/** Read `text` aloud through the Hub. Options: voice, engine, lang, speed, timeoutS (300). Returns { ok, path, bytes, engine_id, via }. */
export const speak = safe(PROSPERO, async (text, { voice = null, engine = null, lang = null, speed = null, timeoutS = 300 } = {}) => {
  const body = String(text ?? "").trim();
  if (!body) return { ok: false, error: "empty text", via: PROSPERO, kind: "client_error" };
  if (body.length > MAX_TTS_CHARS) return { ok: false, error: `text too long (${body.length} characters; at most ${MAX_TTS_CHARS} per call: split it)`, via: PROSPERO, kind: "client_error" };
  const r = await callTool(PROSPERO, "voice_tts", cleanArgs({ text: body, voice, engine, lang, speed }), { timeoutS: Number(timeoutS) });
  const via = r.serviceOwner || PROSPERO;
  if (!r.ok) return publicError(r, via);
  const d = isObj(r.data) ? r.data : {};
  const p = String(d.path || "");
  if (!p) return { ok: false, error: `${via === PROSPERO ? "Prospero" : via} returned no audio path`, via, kind: "tool_error" };
  let size = Number.isInteger(d.bytes) ? d.bytes : 0;
  if (!size) { try { size = fs.statSync(p).size; } catch { size = 0; } }
  return { ok: true, path: p, bytes: size, engine_id: String(d.engine_id || ""), via };
});

// ---- documents: PDF operations, extraction, OCR (Kafka) ---------------------------------------------------------------------------

function kafkaOk(data) {
  const out = isObj(data) ? { ...data } : { result: data };
  out.ok = true;
  out.via = KAFKA;
  if (Array.isArray(out.outputs) && !("paths" in out)) out.paths = out.outputs.filter((o) => isObj(o) && o.path).map((o) => String(o.path));
  return out;
}

async function kafka(tool, args, timeoutS) {
  const r = await callTool(KAFKA, tool, args, { timeoutS });
  return r.ok ? kafkaOk(r.data) : publicError(r, KAFKA);
}

const dirOf = (v) => (v ? asPath(v) : null);

export const pdfInfo = safe(KAFKA, (file, { password = "", timeoutS = 60 } = {}) => kafka("pdf_info", cleanArgs({ file: asRef(file), password }), timeoutS));

export const pdfMerge = safe(KAFKA, (files, { ranges = null, password = "", output = "", outDir = "", fileResult = false, timeoutS = 300 } = {}) =>
  kafka("pdf_merge", cleanArgs({ files: asRefs(files), ranges: ranges && ranges.length ? ranges : null, password, output: dirOf(output), out_dir: dirOf(outDir), file_result: fileResult || null }), timeoutS));

export const pdfSplit = safe(KAFKA, (file, { mode = "ranges", ranges = "", every = 1, password = "", outDir = "", fileResult = false, timeoutS = 300 } = {}) =>
  kafka("pdf_split", cleanArgs({ file: asRef(file), mode, ranges, every: mode === "every" ? Math.trunc(every) : null, password, out_dir: dirOf(outDir), file_result: fileResult || null }), timeoutS));

export const pdfPages = safe(KAFKA, (file, action, { pages = "", degrees = 90, order = "", password = "", output = "", outDir = "", timeoutS = 300 } = {}) =>
  kafka("pdf_pages", cleanArgs({ action, file: asRef(file), pages, degrees: action === "rotate" ? Math.trunc(degrees) : null, order, password, output: dirOf(output), out_dir: dirOf(outDir) }), timeoutS));

export const pdfCompress = safe(KAFKA, (file, { preset = "ebook", targetMb = null, engine = "auto", password = "", output = "", outDir = "", timeoutS = 600 } = {}) =>
  kafka("pdf_compress", cleanArgs({ file: asRef(file), preset, target_mb: targetMb, engine, password, output: dirOf(output), out_dir: dirOf(outDir) }), timeoutS));

export const pdfWatermark = safe(KAFKA, (file, text, { opacity = 0.3, angle = 45, fontSize = 60, color = "gris", pages = "", password = "", output = "", outDir = "", timeoutS = 300 } = {}) =>
  kafka("pdf_watermark", cleanArgs({ file: asRef(file), text, opacity, angle, font_size: fontSize, color, pages, password, output: dirOf(output), out_dir: dirOf(outDir) }), timeoutS));

export const pdfProtect = safe(KAFKA, (file, action, password, { ownerPassword = "", currentPassword = "", allowPrint = true, allowCopy = true, allowModify = true, output = "", outDir = "", timeoutS = 300 } = {}) =>
  kafka("pdf_protect", cleanArgs({ action, file: asRef(file), password, owner_password: ownerPassword, current_password: currentPassword, allow_print: Boolean(allowPrint), allow_copy: Boolean(allowCopy),
    allow_modify: Boolean(allowModify), output: dirOf(output), out_dir: dirOf(outDir) }), timeoutS));

export const pdfMetadataSet = safe(KAFKA, (file, { title, author, subject, keywords, password = "", output = "", outDir = "", timeoutS = 120 } = {}) => {
  const args = { file: asRef(file) };
  for (const [k, v] of [["title", title], ["author", author], ["subject", subject], ["keywords", keywords]]) if (v !== undefined && v !== null) args[k] = v;
  return kafka("pdf_metadata_set", { ...args, ...cleanArgs({ password, output: dirOf(output), out_dir: dirOf(outDir) }) }, timeoutS);
});

export const pdfToImages = safe(KAFKA, (file, { pages = "", format = "png", dpi = 150, quality = 90, password = "", outDir = "", timeoutS = 600 } = {}) =>
  kafka("pdf_to_images", cleanArgs({ file: asRef(file), pages, format, dpi: Math.trunc(dpi), quality: Math.trunc(quality), password, out_dir: dirOf(outDir) }), timeoutS));

export const imagesToPdf = safe(KAFKA, (images, { pageSize = "A4", marginMm = 10, orientation = "auto", output = "", outDir = "", fileResult = false, timeoutS = 300 } = {}) =>
  kafka("pdf_from_images", cleanArgs({ images: asRefs(images), page_size: pageSize, margin_mm: marginMm, orientation, output: dirOf(output), out_dir: dirOf(outDir), file_result: fileResult || null }), timeoutS));

export const pdfFromOffice = safe(KAFKA, (file, { engine = "auto", output = "", outDir = "", timeoutS = 300 } = {}) =>
  kafka("pdf_from_office", cleanArgs({ file: asRef(file), engine, output: dirOf(output), out_dir: dirOf(outDir) }), timeoutS));

export const imagesCompress = safe(KAFKA, (sources, { limitMb = null, limitKb = null, recursive = true, losslessOnly = false, skipSmall = false, outDir = "", timeLimitS = 70, timeoutS = 300 } = {}) =>
  kafka("images_compress", cleanArgs({ sources: asRefs(sources), limit_mb: limitMb, limit_kb: limitKb, recursive: Boolean(recursive), lossless_only: Boolean(losslessOnly), skip_small: Boolean(skipSmall),
    out_dir: dirOf(outDir), time_limit_s: Number(timeLimitS) }), Math.max(Number(timeoutS), Number(timeLimitS) + 30)));

function extractResult(data, via) {
  const out = isObj(data) ? { ...data } : {};
  const units = (Array.isArray(out.units) ? out.units : []).filter(isObj).map((u) => ({ ...u }));
  const text = typeof out.text === "string" ? out.text : units.map((u) => String(u.text || "")).filter(Boolean).join("\n\n");
  const result = { ...out, kind: String(out.kind || ""), title: String(out.title || ""), text, units, needs_ocr: Boolean(out.needs_ocr), notes: (Array.isArray(out.notes) ? out.notes : []).map(String),
    pages_ocr: Math.trunc(Number(out.pages_ocr) || 0), via, ok: true };
  if (out.error) return { ok: false, error: String(out.error), via, kind: "tool_error", result: { ...result, ok: false } };
  return result;
}

/** The text of any document, scans included (Kafka's doc_extract). Options: ocr (auto|off|force), maxPages (400), lang ("es"), timeoutS (900).
 *  Returns { ok, kind, title, text, units: [{kind, number, title, text}], needs_ocr, notes, pages_ocr, via: "kafka" }. */
export const docsExtract = safe(KAFKA, async (file, { ocr = "auto", maxPages = 400, lang = "es", timeoutS = 900 } = {}) => {
  const src = asPath(file);
  if (!src) return { ok: false, error: "path is required", via: KAFKA, kind: "client_error" };
  const mode = String(ocr || "auto").trim().toLowerCase();
  if (!["auto", "off", "force"].includes(mode)) return { ok: false, error: `ocr must be auto, off or force, not ${JSON.stringify(ocr)}`, via: KAFKA, kind: "client_error" };
  const res = await runJob(KAFKA, "doc_extract", { path: src, ocr: mode, max_pages: Math.trunc(maxPages), lang: String(lang || "es") }, "ocr_status", { timeoutS: Number(timeoutS) });
  if (res.ok) return extractResult(res.data, KAFKA);
  const out = publicError(res, KAFKA);
  if (res.kind === "timeout") Object.assign(out, { job_id: res.jobId, still_running: true });
  return out;
});

export const docsOcrImage = safe(KAFKA, (file, { lang = "es", blocks = false, timeoutS = 120 } = {}) =>
  kafka("ocr_image", cleanArgs({ path: asPath(file), lang, blocks: blocks || null }), timeoutS));

export const docsOcrPdf = safe(KAFKA, async (file, { pages = null, dpi = 200, lang = "es", maxPages = 40, timeoutS = 900 } = {}) => {
  const res = await runJob(KAFKA, "ocr_pdf", cleanArgs({ path: asPath(file), pages, dpi: Math.trunc(dpi), lang, max_pages: Math.trunc(maxPages) }), "ocr_status", { timeoutS: Number(timeoutS) });
  if (res.ok) return kafkaOk(res.data);
  const out = publicError(res, KAFKA);
  if (res.kind === "timeout") Object.assign(out, { job_id: res.jobId, still_running: true });
  return out;
});

export const docsOcrStatus = safe(KAFKA, (jobId = "", { waitS = 0, timeoutS = 30 } = {}) => {
  const w = clampWait(waitS);
  return kafka("ocr_status", cleanArgs({ job_id: jobId, wait_s: jobId ? w : null }), Math.max(Number(timeoutS), w + HUB_MARGIN_S));
});

// ---- embeddings (Mopple) -----------------------------------------------------------------------------------------------------------

export const embedStatus = safe(EMBED_OWNER, async ({ timeoutS = 30 } = {}) => {
  const r = await callTool(EMBED_OWNER, "embed_status", {}, { timeoutS });
  if (!r.ok) return publicError(r, EMBED_OWNER);
  const data = isObj(r.data) ? { ...r.data } : {};
  if (data.ready === undefined) data.ready = String(data.state || "") === "ready";
  return { ok: true, ...data, via: EMBED_OWNER };
});

function validVectors(vectors, count) {
  if (!Array.isArray(vectors) || vectors.length !== count) return null;
  let dim = null;
  const out = [];
  for (const v of vectors) {
    if (!Array.isArray(v) || !v.length) return null;
    if (dim === null) dim = v.length;
    if (v.length !== dim) return null;
    const nums = v.map(Number);
    if (nums.some((x) => !Number.isFinite(x))) return null;
    out.push(nums);
  }
  return out;
}

function unit(v) {
  const n = Math.sqrt(v.reduce((a, x) => a + x * x, 0));
  return n ? v.map((x) => x / n) : v;
}

/** Vectors for `texts` from Mopple's embedder, in batches. Options: kind ("document"|"query"), normalize (true), batch (64), timeoutS (120 per batch).
 *  Returns { ok, model, dim, vectors, via: "mopple" }; `model` and `dim` identify the vector space (store them with the vectors). */
export const embedTexts = safe(EMBED_OWNER, async (texts, { kind = "document", normalize = true, batch = 64, timeoutS = 120 } = {}) => {
  if (!Array.isArray(texts)) return { ok: false, error: "texts must be a list of strings", via: EMBED_OWNER, kind: "client_error" };
  const items = texts.map(String);
  const mode = String(kind || "document").trim().toLowerCase();
  if (!["document", "query"].includes(mode)) return { ok: false, error: `kind must be document or query, not ${JSON.stringify(kind)}`, via: EMBED_OWNER, kind: "client_error" };
  if (!items.length) return { ok: true, model: "", dim: 0, vectors: [], via: EMBED_OWNER };
  const size = Math.max(1, Math.min(Math.trunc(batch) || 64, 512));
  const vectors = [];
  let model = "", dim = 0;
  for (let i = 0; i < items.length; i += size) {
    const part = items.slice(i, i + size);
    const r = await callTool(EMBED_OWNER, "embed_texts", { texts: part, kind: mode, normalize: Boolean(normalize) }, { timeoutS: Number(timeoutS) });
    if (!r.ok) {
      const out = publicError(r, EMBED_OWNER);
      if (i) out.error = `${out.error} (after ${i} of ${items.length} texts)`;
      return out;
    }
    const data = isObj(r.data) ? r.data : {};
    let got = validVectors(data.vectors, part.length);
    if (!got) return { ok: false, error: "Mopple returned a wrong number or shape of vectors", via: EMBED_OWNER, kind: "tool_error" };
    const thisModel = String(data.model || "");
    if (i && (thisModel !== model || got[0].length !== dim)) return { ok: false, error: `the embedding model changed during the call (${JSON.stringify(model)} -> ${JSON.stringify(thisModel)}); try again`, via: EMBED_OWNER, kind: "tool_error" };
    model = thisModel; dim = got[0].length;
    if (normalize && data.normalized === false) got = got.map(unit);
    vectors.push(...got);
  }
  return { ok: true, model, dim, vectors, via: EMBED_OWNER };
});

export const embedQuery = safe(EMBED_OWNER, async (text, { normalize = true, timeoutS = 60 } = {}) => {
  const res = await embedTexts([String(text ?? "")], { kind: "query", normalize, timeoutS });
  return res.ok ? { ok: true, model: res.model, dim: res.dim, vector: res.vectors[0], via: res.via } : res;
});

// ---- knowledge (Mopple) -----------------------------------------------------------------------------------------------------------

const OUTBOX_NAME = "mopple-outbox.jsonl";
const knowCache = new Map();
let knowGeneration = 0;
let knowWriteTail = Promise.resolve();

function serializeKnowWrite(fn) {
  const result = knowWriteTail.then(fn);
  knowWriteTail = result.catch(() => {});
  return result;
}

function knowClient() {
  const { app, hub, dataDir, tokenFile } = familyStatus();
  return { app, hub, tokenFile, file: dataDir && path.join(dataDir, OUTBOX_NAME) };
}

const knowPending = ({ app, hub, file }) => readKnowOutbox(file).filter((row) => row.app === app && row.hub === hub);
const knowRetryable = (response) => isUnavailable(response) || response.kind === "timeout";
const knowOk = (response) => ({ ok: true, via: MOPPLE, result: response.data ?? null });

async function editKnowOutbox(file, edit) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const lock = file + ".lock";
  const deadline = performance.now() + 2000;
  for (;;) {
    try { fs.mkdirSync(lock); break; }
    catch (error) {
      if (error.code !== "EEXIST") throw error;
      if (performance.now() >= deadline) throw new Error(`${OUTBOX_NAME} is locked`);
      await sleep(20);
    }
  }
  try {
    const rows = readKnowOutbox(file);
    const updated = edit(rows);
    if (updated !== rows) writeTextAtomic(file, updated.map((row) => JSON.stringify(row) + "\n").join(""), { mode: 0o600 });
  } finally { fs.rmdirSync(lock); }
}

function stringifyKnow(value) {
  return JSON.stringify(value, (_key, item) => {
    if (typeof item === "number" && !Number.isFinite(item)) throw new TypeError("numbers must be finite");
    if (!isObj(item)) return item;
    return Object.fromEntries(Object.keys(item).sort().map((key) => [key, item[key]]));
  });
}

const sameKnowKey = (a, b) => a.app === b.app && a.hub === b.hub && a.idempotency_key === b.idempotency_key;
const sameKnowWrite = (a, b) => a.operation === b.operation && stringifyKnow(a.arguments) === stringifyKnow(b.arguments);

function checkKnowKey(rows, row) {
  const prior = rows.find((entry) => sameKnowKey(entry, row));
  if (prior && !sameKnowWrite(prior, row)) {
    throw new Error("idempotency_key is already queued with different arguments");
  }
  return prior;
}

async function sendKnow(operation, args, timeoutS) {
  const response = await callTool(MOPPLE, "mopple_" + operation, args, { timeoutS });
  if (response.ok && response.data?.ok === false) {
    return fail("tool_error", errText(response.data) || "the tool failed", { data: response.data });
  }
  return response;
}

async function sendKnowWrite(row, timeoutS) {
  const response = await sendKnow(row.operation, { ...row.arguments, idempotency_key: row.idempotency_key }, timeoutS);
  if (response.ok) {
    knowGeneration++;
    knowCache.clear();
  }
  return response;
}

async function drainKnow(client, deadline, through = null) {
  let sent = 0;
  for (const row of knowPending(client)) {
    const mine = row.idempotency_key === through;
    if (through !== null && !mine && row.refused) continue; // the owner said no: it waits for knowReplay() and holds nobody
    const remaining = (deadline - performance.now()) / 1000;
    if (remaining <= 0) return { outcome: fail("timeout", "replay timed out"), sent };
    const response = await sendKnowWrite(row, remaining);
    if (!response.ok) {
      if (through === null || mine || knowRetryable(response)) return { outcome: response, sent };
      const reason = String(response.error || response.kind).slice(0, 200);
      await editKnowOutbox(client.file, (rows) => rows.map((entry) =>
        sameKnowKey(entry, row) && sameKnowWrite(entry, row) ? { ...entry, refused: reason } : entry));
      continue;
    }
    await editKnowOutbox(client.file, (rows) => rows.filter((entry) => !(sameKnowKey(entry, row) && sameKnowWrite(entry, row))));
    sent++;
    if (row.idempotency_key === through) return { outcome: response, sent };
  }
  return { outcome: null, sent };
}

export const knowReplay = safe(MOPPLE, ({ timeoutS = 30 } = {}) => serializeKnowWrite(async () => {
  const client = knowClient();
  const { outcome, sent } = await drainKnow(client, performance.now() + hubTimeout(timeoutS) * 1000);
  const result = outcome ? publicError(outcome, MOPPLE) : { ok: true, via: MOPPLE };
  return { ...result, sent, pending: knowPending(client).length };
}));

function writeKnow(operation, args, { idempotencyKey, timeoutS = 30 }) {
  const key = idempotencyKey == null ? randomUUID() : knowText(idempotencyKey, "idempotency_key");
  const snapshot = JSON.parse(stringifyKnow(args));
  return serializeKnowWrite(async () => {
    const client = knowClient();
    const row = { app: client.app, hub: client.hub, operation, idempotency_key: key, arguments: snapshot };
    const prior = checkKnowKey(knowPending(client), row);
    const deadline = performance.now() + hubTimeout(timeoutS) * 1000;
    const { outcome } = await drainKnow(client, deadline, key);
    const remaining = (deadline - performance.now()) / 1000;
    const response = outcome || (remaining > 0 ? await sendKnowWrite(row, remaining) : fail("timeout", "write timed out"));
    if (response.ok) return { ...knowOk(response), idempotency_key: key };
    let queued = Boolean(prior);
    if (knowRetryable(response) && client.app && client.file) {
      try {
        await editKnowOutbox(client.file, (rows) => checkKnowKey(rows, row) ? rows : [...rows, row]);
      } catch (error) {
        return { ...publicError(fail("client_error", error.message), MOPPLE), queued, idempotency_key: key, hub_error: response.error };
      }
      queued = true;
    }
    return { ...publicError(response, MOPPLE), queued, idempotency_key: key };
  });
}

async function readKnow(operation, args, timeoutS = 30) {
  const client = knowClient();
  let token = "";
  try { token = fs.readFileSync(client.tokenFile, "utf8").trim(); } catch { /* caller has no readable token */ }
  const encoded = stringifyKnow(args);
  const key = JSON.stringify([client.app, client.hub, client.file, token, operation, encoded]);
  const generation = knowGeneration;
  const response = await sendKnow(operation, JSON.parse(encoded), timeoutS);
  if (response.ok) {
    if (generation === knowGeneration) {
      knowCache.delete(key);
      if (knowCache.size >= 128) knowCache.delete(knowCache.keys().next().value);
      knowCache.set(key, { until: performance.now() + CACHE_MS, value: JSON.stringify(response.data ?? null) });
    }
    return knowOk(response);
  }
  const cached = knowCache.get(key);
  if (cached && knowRetryable(response)) {
    if (cached.until > performance.now()) {
      return { ok: true, via: MOPPLE, result: JSON.parse(cached.value), cached: true, offline_kind: response.kind };
    }
    knowCache.delete(key);
  }
  return publicError(response, MOPPLE);
}

function knowText(value, name) {
  if (typeof value !== "string" || !value.trim()) throw new TypeError(`${name} must be a non-empty string`);
  return value;
}

function knowObject(value, name) {
  if (!isObj(value)) throw new TypeError(`${name} must be an object`);
  return value;
}

export const knowRemember = safe(MOPPLE, (item, options = {}) =>
  writeKnow("remember", { item: knowObject(item, "item") }, options));
export const knowFact = safe(MOPPLE, (entity, attribute, value, { validFrom, evidence, ...options } = {}) => {
  if (value === undefined) throw new TypeError("value is required");
  return writeKnow("fact", {
    entity: knowText(entity, "entity"), attribute: knowText(attribute, "attribute"), value,
    valid_from: validFrom ?? undefined, evidence: evidence ?? undefined,
  }, options);
});
export const knowRelate = safe(MOPPLE, (a, b, rel, { label, ...options } = {}) =>
  writeKnow("relate", { a: knowText(a, "a"), b: knowText(b, "b"), rel: knowText(rel, "rel"), label: label ?? undefined }, options));
const KNOW_GRANULARITIES = Object.freeze(["document", "passage"]);
const KNOW_PER_DOCUMENT_MAX = 20;

function knowGranularity(value) {
  if (value == null) return undefined;
  if (!KNOW_GRANULARITIES.includes(value)) throw new TypeError("granularity must be 'document' or 'passage'");
  return value;
}

function knowPerDocument(value) {
  if (value == null) return undefined;
  if (!Number.isInteger(value) || value < 1 || value > KNOW_PER_DOCUMENT_MAX) {
    throw new TypeError(`perDocument must be an integer from 1 to ${KNOW_PER_DOCUMENT_MAX}`);
  }
  return value;
}

const KNOW_MATCHES = Object.freeze(["any", "all", "text", "phrase", "substring"]);
const KNOW_ORDERS = Object.freeze(["relevance", "recent"]);
const KNOW_ORDER_BY = Object.freeze(["valid_from", "recorded_from"]);
const KNOW_PREFIX_MATCHES = Object.freeze(["all", "text", "phrase"]);
const KNOW_TITLE_MATCHES = Object.freeze(["all", "phrase", "substring"]);
export const KNOW_CLASSIC_LIMIT = 100;
export const KNOW_PAGED_LIMIT = 500;
const KNOW_MAX_META_KEYS = 16;
const KNOW_MAX_VALUES = 50;
// What a recall answers while the substring index is still being built (kind, reason, seconds to wait).
export const KNOW_NOT_READY_KIND = "not_available";
export const KNOW_SUBSTRING_NOT_READY = "substring_index_building";
export const KNOW_SUBSTRING_RETRY_S = 5;
const KNOW_META_KEY = /^[\p{L}\p{N}_.:\- ]{1,64}$/u;
const KNOW_RECALL_BASE = Object.freeze(["query", "scope", "kinds", "as_of", "limit"]);
const KNOW_RECALL_OPTIONS = Object.freeze(["source_app", "granularity", "per_document", "match", "order", "offset"]);
// Owner options with a named option that `options` may still carry (as before they were named).
const KNOW_RECALL_FILTERS = Object.freeze(["prefix", "with_title", "meta", "locator_prefix", "locator_prefix_not", "order_by",
  "freshness", "dates", "facets", "matched_terms"]);
// Naming any of these asks for the paged answer (freshness, dates and matched_terms do not).
const KNOW_PAGED = Object.freeze(["match", "order", "offset", "prefix", "with_title", "meta", "locator_prefix",
  "locator_prefix_not", "order_by", "facets"]);
// camelCase spellings of the named options, refused in `options` like their wire names.
const KNOW_RECALL_ALIASES = Object.freeze(["asOf", "sourceApp", "perDocument", "timeoutS", "withTitle", "locatorPrefix",
  "locatorPrefixNot", "orderBy", "matchedTerms"]);
// What `facets` may count by; `sourceApp` takes one app or a list of up to KNOW_MAX_SOURCE_APPS.
export const KNOW_FACETS = Object.freeze(["origin_app", "kind"]);
export const KNOW_MAX_SOURCE_APPS = 50;
// knowRecent: how its items may be grouped and ordered, and the most it lists in one page; knowGet: the most URIs of one call.
export const KNOW_RECENT_GROUPS = Object.freeze(["app", "kind", "day", "none"]);
export const KNOW_RECENT_ORDER_BY = Object.freeze(["recorded_from", "valid_from"]);
export const KNOW_RECENT_LIMIT = 500;
export const KNOW_TZ_OFFSET_MAX = 840;
export const KNOW_GET_MAX = 100;

function knowFlag(value, name) {
  if (value == null) return undefined;
  if (typeof value !== "boolean") throw new TypeError(`${name} must be true or false`);
  return value;
}

function knowScalar(value, name) {
  if (typeof value === "boolean" || (typeof value === "string" && !value.includes("\0"))) return value;
  if (typeof value === "number" && Number.isFinite(value)) return value;
  throw new TypeError(`${name} values must be strings, numbers or booleans`);
}

function knowMeta(value) {
  if (value == null) return undefined;
  const keys = isObj(value) ? Object.keys(value) : [];
  if (!keys.length || keys.length > KNOW_MAX_META_KEYS) throw new TypeError(`meta must be an object of 1 to ${KNOW_MAX_META_KEYS} keys`);
  const out = {};
  for (const key of keys) {
    if (!KNOW_META_KEY.test(key)) throw new TypeError("meta keys must be 1 to 64 letters, digits, spaces or _ . : -");
    const wanted = value[key];
    if (Array.isArray(wanted)) {
      if (!wanted.length || wanted.length > KNOW_MAX_VALUES) throw new TypeError(`meta lists must hold 1 to ${KNOW_MAX_VALUES} values`);
      out[key] = wanted.map((item) => knowScalar(item, "meta"));
    } else {
      out[key] = knowScalar(wanted, "meta");
    }
  }
  return out;
}

function knowPrefixes(value, name) {
  if (value == null) return undefined;
  if (!Array.isArray(value) || !value.length || value.length > KNOW_MAX_VALUES
      || !value.every((item) => typeof item === "string" && item && !item.includes("\0"))) {
    throw new TypeError(`${name} must be a list of 1 to ${KNOW_MAX_VALUES} non-empty strings`);
  }
  return [...value];
}

function knowOrderBy(value) {
  if (value == null) return undefined;
  if (typeof value !== "string" || !(KNOW_ORDER_BY.includes(value) || (value.startsWith("meta.") && KNOW_META_KEY.test(value.slice(5))))) {
    throw new TypeError("orderBy must be 'valid_from', 'recorded_from' or 'meta.<key>'");
  }
  return value;
}

// Integers are checked like the knowledge service does (0 to 100, or to 500 with a paged option); any other value is sent
// as before and left to the service.
function knowLimit(value, paged) {
  if (Number.isInteger(value)) {
    if (value < 0 || value > KNOW_PAGED_LIMIT) throw new TypeError(`limit must be an integer from 0 to ${KNOW_PAGED_LIMIT}`);
    if (value > KNOW_CLASSIC_LIMIT && !paged) {
      throw new TypeError(`limit above ${KNOW_CLASSIC_LIMIT} needs a paged option (match, order or offset)`);
    }
  }
  return value;
}

const KNOW_FILTER_CHECKS = Object.freeze({
  prefix: (v) => knowFlag(v, "prefix"), with_title: (v) => knowFlag(v, "withTitle"), meta: knowMeta,
  locator_prefix: (v) => knowPrefixes(v, "locatorPrefix"), locator_prefix_not: (v) => knowPrefixes(v, "locatorPrefixNot"),
  order_by: knowOrderBy, freshness: (v) => knowFlag(v, "freshness"), dates: (v) => knowFlag(v, "dates"), facets: knowFacets,
  matched_terms: (v) => knowFlag(v, "matchedTerms"),
});

// The named filter options, checked; one given both by name and in `options` is refused. A filter only `options` carries
// (as callers did before it was named) is checked the same way and moved to the named set.
function knowFilters(named, extra) {
  const out = {};
  for (const [name, check] of Object.entries(KNOW_FILTER_CHECKS)) {
    let value = named[name];
    if (Object.hasOwn(extra, name)) {
      if (value != null) throw new TypeError(`${name} is given twice: as the named option and in options`);
      value = extra[name];
      delete extra[name];
    }
    out[name] = check(value);
  }
  return out;
}

// The combinations the knowledge service refuses.
function knowCrossCheck(args) {
  if (args.prefix && !KNOW_PREFIX_MATCHES.includes(args.match)) throw new TypeError(`prefix applies to match ${KNOW_PREFIX_MATCHES.join(", ")}`);
  if (args.with_title && !KNOW_TITLE_MATCHES.includes(args.match)) {
    throw new TypeError(`withTitle applies to match ${KNOW_TITLE_MATCHES.join(", ")}`);
  }
  if (args.order_by != null && args.order !== "recent") throw new TypeError("orderBy applies to order 'recent'");
}

// A substring search the service cannot run yet (its index is being built) gets a stable, recognisable shape.
function knowNotReady(answer, match) {
  if (answer.ok || match !== "substring") return answer;
  const result = isObj(answer.result) ? answer.result : {};
  const text = `${answer.error || ""} ${result.error || ""}`.toLowerCase();
  if (!text.includes("substring index")) return answer; // other not_available answers (no store, no model) keep their kind
  const out = { ...answer, kind: KNOW_NOT_READY_KIND, reason: KNOW_SUBSTRING_NOT_READY, retry_after_s: KNOW_SUBSTRING_RETRY_S };
  if (isObj(result.substring_index)) out.substring_index = result.substring_index;
  return out;
}

function knowChoice(value, name, allowed) {
  if (value == null) return undefined;
  if (!allowed.includes(value)) throw new TypeError(`${name} must be one of ${allowed.map((v) => `'${v}'`).join(", ")}`);
  return value;
}

// One origin app (a string, as before) or a list of 1 to KNOW_MAX_SOURCE_APPS app names.
function knowSourceApp(value) {
  if (value == null) return undefined;
  if (typeof value === "string") return value;
  if (!Array.isArray(value) || !value.length || value.length > KNOW_MAX_SOURCE_APPS
      || !value.every((item) => typeof item === "string" && item && !item.includes("\0"))) {
    throw new TypeError(`sourceApp must be a string or a list of 1 to ${KNOW_MAX_SOURCE_APPS} non-empty strings`);
  }
  return [...value];
}

function knowFacets(value) {
  if (value == null) return undefined;
  if (!Array.isArray(value) || !value.length || new Set(value).size !== value.length
      || !value.every((item) => typeof item === "string" && KNOW_FACETS.includes(item))) {
    throw new TypeError(`facets must be a list of ${KNOW_FACETS.map((v) => `'${v}'`).join(" and/or ")}`);
  }
  return [...value];
}

function knowInteger(value, name, low, high) {
  if (value == null) return undefined;
  if (!Number.isInteger(value) || value < low || (high !== undefined && value > high)) {
    throw new TypeError(high !== undefined ? `${name} must be an integer from ${low} to ${high}` : `${name} must be an integer >= ${low}`);
  }
  return value;
}

function knowMoment(value, name) {
  if (value == null) return undefined;
  if (typeof value !== "string" || !value.trim()) throw new TypeError(`${name} must be a non-empty string`);
  return value;
}

function knowNames(value, name) {
  if (value == null) return undefined;
  if (!Array.isArray(value) || !value.length || value.length > KNOW_MAX_VALUES
      || !value.every((item) => typeof item === "string" && item && !item.includes("\0"))) {
    throw new TypeError(`${name} must be a list of 1 to ${KNOW_MAX_VALUES} non-empty strings`);
  }
  return [...value];
}

function knowOffset(value) {
  if (value == null) return undefined;
  if (!Number.isInteger(value) || value < 0) throw new TypeError("offset must be an integer >= 0");
  return value;
}

// Pass-through recall options: checked only for shape here, validated by the knowledge service itself.
function knowExtraOptions(options) {
  if (options == null) return {};
  if (!isObj(options)) throw new TypeError("options must be an object");
  const out = {};
  for (const [name, value] of Object.entries(options)) {
    if (!name) throw new TypeError("options keys must be non-empty strings");
    if (KNOW_RECALL_BASE.includes(name) || KNOW_RECALL_OPTIONS.includes(name) || KNOW_RECALL_ALIASES.includes(name)) {
      throw new TypeError(`options cannot set ${name}: pass it as the named option`);
    }
    if (value == null) continue; // like a named option left out (the Python twin drops None)
    let encoded;
    try { encoded = stringifyKnow(value); } catch (err) {
      throw new TypeError(`options.${name} is not JSON serializable: ${err.message}`);
    }
    if (encoded === undefined) throw new TypeError(`options.${name} is not JSON serializable`);
    out[name] = value;
  }
  return out;
}

const escapeRegExp = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

// Name the options an older knowledge service refused, so the caller can decide (nothing is retried without them).
function knowOlderOwner(answer, sent) {
  if (answer.ok || answer.kind !== "tool_error" || !sent.length) return answer;
  const low = String(answer.error || "").toLowerCase();
  const refused = sent.filter((name) => new RegExp(`(?<![a-z0-9_])${escapeRegExp(name.toLowerCase())}(?![a-z0-9_])`).test(low));
  if (!refused.length || !["extra", "not permitted", "unexpected", "unknown"].some((word) => low.includes(word))) return answer;
  return { ...answer, unsupported: refused,
    hint: `${MOPPLE} does not accept ${refused.join(", ")} (an older version): update it or call without them` };
}

// Every option is sent only when given (the owner's defaults apply). match (any|all|text|phrase|substring), order, offset
// and the filters prefix, withTitle, meta, locatorPrefix, locatorPrefixNot, orderBy ask for the paged answer (adds total,
// has_more, terms, freshness); freshness adds or leaves out that block. limit is 0-100, or up to 500 with a paged option.
// They are checked here as the service checks them. sourceApp is one app or a list of up to 50. dates (boolean) adds
// valid_from, valid_to and recorded_from to each hit; facets (a list of "origin_app" and/or "kind") adds the exact counts of the
// whole result list and asks for the paged answer; matchedTerms (boolean) adds matched_terms and matched_words to each hit, to
// highlight. A substring search whose index is still being built answers
// { ok: false, kind: "not_available", reason: "substring_index_building", retry_after_s: 5 }: ask again later.
// `options` holds further owner options sent as they are: only checked to be JSON serializable and not to repeat a named
// option (a filter above may still come in `options` under its wire name: it is checked like the named one).
export const knowRecall = safe(MOPPLE, async (query, { scope, kinds, asOf, limit = 10, sourceApp, granularity, perDocument,
  match, order, offset, prefix, withTitle, meta, locatorPrefix, locatorPrefixNot, orderBy, freshness, dates, facets, matchedTerms,
  options, timeoutS } = {}) => {
  const extra = knowExtraOptions(options);
  const args = { query: knowText(query, "query"), scope: scope ?? undefined, kinds: kinds ?? undefined,
    as_of: asOf ?? undefined, source_app: knowSourceApp(sourceApp),
    granularity: knowGranularity(granularity), per_document: knowPerDocument(perDocument),
    match: knowChoice(match, "match", KNOW_MATCHES), order: knowChoice(order, "order", KNOW_ORDERS), offset: knowOffset(offset),
    ...knowFilters({ prefix, with_title: withTitle, meta, locator_prefix: locatorPrefix, locator_prefix_not: locatorPrefixNot,
      order_by: orderBy, freshness, dates, facets, matched_terms: matchedTerms }, extra) };
  knowCrossCheck(args);
  args.limit = knowLimit(limit ?? undefined, KNOW_PAGED.some((name) => args[name] != null));
  Object.assign(args, extra);
  const sent = [...KNOW_RECALL_OPTIONS, ...KNOW_RECALL_FILTERS, ...Object.keys(extra)].filter((name) => args[name] != null);
  return knowNotReady(knowOlderOwner(await readKnow("recall", args, timeoutS), sent), args.match);
});
// What the central memory recorded last, newest first, without a query (mopple_recent). Every option is sent only when given.
// since: an ISO date or timestamp, or a duration back from now ("30m", "12h", "7d", "2w", "P7D"); sourceApp: one app or a list;
// groupBy (app | kind | day | none) names each item's group and adds groups; orderBy recorded_from | valid_from; limit 0-500;
// counts adds total and facets {app, kind, day}; freshness: true adds, per app, its newest item and its last import.
// result: { items: [{ uri, title, kind, app, valid_from, recorded_from, change: "new" | "changed", group? }], total, has_more, ... }.
export const knowRecent = safe(MOPPLE, ({ since, until, scope, sourceApp, kinds, includeOperational, asOf, limit, offset, groupBy,
  orderBy, freshness, tzOffsetMinutes, counts, timeoutS } = {}) => readKnow("recent", {
  since: knowMoment(since, "since"), until: knowMoment(until, "until"), scope: scope ?? undefined,
  source_app: knowSourceApp(sourceApp), kinds: knowNames(kinds, "kinds"),
  include_operational: knowFlag(includeOperational, "includeOperational"), as_of: knowMoment(asOf, "asOf"),
  limit: knowInteger(limit, "limit", 0, KNOW_RECENT_LIMIT), offset: knowInteger(offset, "offset", 0),
  group_by: knowChoice(groupBy, "groupBy", KNOW_RECENT_GROUPS), order_by: knowChoice(orderBy, "orderBy", KNOW_RECENT_ORDER_BY),
  freshness: knowFlag(freshness, "freshness"),
  tz_offset_minutes: knowInteger(tzOffsetMinutes, "tzOffsetMinutes", -KNOW_TZ_OFFSET_MAX, KNOW_TZ_OFFSET_MAX),
  counts: knowFlag(counts, "counts") }, timeoutS));
// The short card of one URI or of up to 100 in one call (mopple_get): result { items: [card], missing: [uri] }, in the order asked.
export const knowGet = safe(MOPPLE, (uris, { scope, asOf, includeSilenced, timeoutS } = {}) => {
  const list = typeof uris === "string" ? [uris] : uris;
  if (!Array.isArray(list) || !list.length || list.length > KNOW_GET_MAX
      || !list.every((uri) => typeof uri === "string" && uri.trim())) {
    throw new TypeError(`uris must be a URI or a list of 1 to ${KNOW_GET_MAX} URIs`);
  }
  return readKnow("get", { uris: [...list], scope: scope ?? undefined, as_of: knowMoment(asOf, "asOf"),
    include_silenced: knowFlag(includeSilenced, "includeSilenced") }, timeoutS);
});
export const knowAsk = safe(MOPPLE, (question, { scope, timeoutS } = {}) =>
  readKnow("ask", { question: knowText(question, "question"), scope: scope ?? undefined }, timeoutS));
export const knowAround = safe(MOPPLE, (uri, { depth = 1, timeoutS } = {}) =>
  readKnow("around", { uri: knowText(uri, "uri"), depth: depth ?? undefined }, timeoutS));
export const knowWhere = safe(MOPPLE, (thing, { timeoutS } = {}) =>
  readKnow("where", { thing: knowText(thing, "thing") }, timeoutS));
export const knowRecommend = safe(MOPPLE, (context, { timeoutS } = {}) =>
  readKnow("recommend", { context: knowObject(context, "context") }, timeoutS));
export const knowEntity = safe(MOPPLE, (nameOrUri, { asOf, timeoutS } = {}) =>
  readKnow("entity", { name_or_uri: knowText(nameOrUri, "name_or_uri"), as_of: asOf ?? undefined }, timeoutS));
export const knowIngest = safe(MOPPLE, (pathOrUrl, { scope, timeoutS = 120, ...options } = {}) => {
  const locator = knowText(pathOrUrl, "path_or_url");
  return writeKnow("ingest", { path_or_url: /^https?:\/\//i.test(locator) ? locator : asPath(locator), scope: scope ?? undefined },
    { ...options, timeoutS });
});
export const knowSilence = safe(MOPPLE, (uri, options = {}) => writeKnow("silence", { uri: knowText(uri, "uri") }, options));
export const knowRestore = safe(MOPPLE, (uri, options = {}) => writeKnow("restore", { uri: knowText(uri, "uri") }, options));
export const knowDeclare = safe(MOPPLE, (catalog, options = {}) => writeKnow("declare", { catalog: knowObject(catalog, "catalog") }, options));
