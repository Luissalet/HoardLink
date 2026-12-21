// fam-taste.js — the Node twin of hoard_link/fam_taste.py: what the person keeps and discards, for whoever is about to propose
// changes. ESM, no npm dependencies. fam-proposals.js uses it; an app does not call it by hand.
//
//   await brief("hoard://people/person/7", { proposal })             // { text, preferences } or null
//   await look("hoard://people/person/7", changes, { proposal })     // [{ changes: [2, 5], text }]
//   await tell("people", "review-7", cases)                          // decisions taken outside fam-proposals
//
// Never throws and never waits long: without a Hub there is simply nothing to say.

import * as link from "../hoard-link.js";

export const ROUTE = "/api/taste";
const QUIET_MS = 60000;               // after a Hub that does not answer, nobody asks again for a while
const FIELDS = ["n", "uri", "op", "path", "before", "after", "anchor", "tool"];
let quietUntil = 0;

async function ask(what, body, timeoutMs) {
  if (!link.askHub || !link.status().app || Date.now() < quietUntil) return null;
  const { status, body: answer } = await link.askHub(`${ROUTE}/${what}`, body, { timeoutMs });
  if (status === 200 && answer?.ok) return answer;
  if ([0, 401, 404, 502, 503].includes(status)) quietUntil = Date.now() + QUIET_MS;
  return null;
}

/** The lines an agent should read before it changes `uri`; null when there is nothing to say. */
export async function brief(uri, { proposal = "", lang = "es", timeoutMs = 1500 } = {}) {
  const found = await ask("brief", { uri, proposal, lang }, timeoutMs);
  return found?.text ? { text: found.text, preferences: found.preferences ?? [] } : null;
}

/** Which of these changes go against what the person keeps, by number and with the reason. */
export async function look(uri, changes, { proposal = "", lang = "es", timeoutMs = 2000 } = {}) {
  const sent = changes.map((c) => Object.fromEntries(FIELDS.filter((k) => c[k] !== undefined && c[k] !== null).map((k) => [k, c[k]])));
  return sent.length ? (await ask("look", { uri, proposal, lang, changes: sent }, timeoutMs))?.notes ?? [] : [];
}

/** Decisions taken outside the proposals (`verdict`: kept, discarded, undone, corrected). Sending the same group again
 * replaces it; with no cases it is forgotten. */
export async function tell(app, group, cases, { title = "", agent = "", timeoutMs = 5000 } = {}) {
  return (await ask("cases", { app, proposal: group, title, agent, cases }, timeoutMs)) !== null;
}
