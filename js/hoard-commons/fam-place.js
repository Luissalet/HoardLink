// fam-place.js — where the person left a thing, said from an app's own server code: the Node twin of
// hoard_link/fam_place.py (docs/commons/coming-back.md). A page of the family says it by itself (place.js).
//
//   import { placeLeft, placeWhere } from "./hoard-commons/fam-place.js";
//   placeLeft({ uri: "hoard://links/link/12", title: "Faros", did: { es: "La subrayaste", en: "You marked it" }, left: ["Leer el final"] });
//
// placeLeft answers at once and never throws; without a Hub nothing is kept. ESM, Node 18+, no npm dependencies.

import fs from "node:fs";
import { status as familyStatus } from "../hoard-link.js";

export const PLACES = "/api/places";

function headers() {
  const { tokenFile, app } = familyStatus();
  let value = "";
  try { value = tokenFile ? fs.readFileSync(tokenFile, "utf8").replace(/^\uFEFF/, "").trim() : ""; } catch { value = ""; }
  return { "Content-Type": "application/json", "User-Agent": "hoard-link", ...(value ? { Authorization: `Bearer ${value}`, ...(app ? { "X-Hoard-App": app } : {}) } : {}) };
}

/** The person left `uri`. `did`: a sentence (text or {es, en}) or {words, quote, where}. Times are epoch seconds. */
export async function placeLeft({ uri, title = "", did = null, left = [], view, line = "", start, end, spent_s = 0 } = {}, { fetch: transport = globalThis.fetch } = {}) {
  try {
    const now = Date.now() / 1000;
    const said = did && typeof did === "object" && !("es" in did) && !("en" in did) ? did : did ? { text: did } : undefined;
    const body = { uri: String(uri), title: String(title).slice(0, 200), end: end || now, start: start || end || now, spent_s, left: [...left].slice(0, 8).map((x) => String(x).slice(0, 160)), line: String(line).slice(0, 120), did: said, view };
    const answer = await transport(familyStatus().hub + PLACES, { method: "POST", headers: headers(), body: JSON.stringify(body), signal: AbortSignal.timeout(4000) });
    return answer.ok && (await answer.json())?.ok === true;
  } catch { return false; }
}

/** Where `uri` was left, or {ok: false, reason}. */
export async function placeWhere(uri, { fetch: transport = globalThis.fetch } = {}) {
  try {
    const answer = await transport(`${familyStatus().hub}${PLACES}?uri=${encodeURIComponent(uri)}`, { headers: headers(), signal: AbortSignal.timeout(2000) });
    return answer.ok ? await answer.json() : { ok: false, reason: "refused" };
  } catch { return { ok: false, reason: "hub_unavailable" }; }
}
