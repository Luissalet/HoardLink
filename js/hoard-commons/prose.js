// Does this text read as if a machine had written it? The twin of hoard_link/fam_prose.py: same rules (prose-data.js), same
// answers, checked against tests/vectors/prose.json. A plain module: no Node, no DOM, so a page, a worker or a server can use it.
//
//   import { check, fix, advice, polish } from "./hoard-commons/prose.js";
//   const seen = check(text, { genre: "novel" });     // { verdict, score, words, counts, findings: [...] }
//
// Places are string positions of JavaScript. See fam_prose.py for what each field means.
import DATA from "./prose-data.js";

export const GENRES = ["novel", "mail", "report", "essay", "diary", "ui", "docs", "general"];
export const GRADES = ["note", "check", "fault"];
const ALIASES = {
  novela: "novel", fiction: "novel", ficcion: "novel", "ficción": "novel", relato: "novel", cuento: "novel", story: "novel", scene: "novel", escena: "novel",
  correo: "mail", email: "mail", carta: "mail", letter: "mail", message: "mail", mensaje: "mail", informe: "report", trabajo: "report", work: "report",
  articulo: "essay", "artículo": "essay", ensayo: "essay", blog: "essay", post: "essay", article: "essay", opinion: "essay", diario: "diary", viaje: "diary", journal: "diary",
  interfaz: "ui", interface: "ui", readme: "docs", doc: "docs", documentacion: "docs", "documentación": "docs", documentation: "docs", texto: "general", text: "general",
};
const LETTER = { F: 2, C: 1, N: 0 };
const FACTOR = [0.25, 1, 2];
// What good writers do too: it lowers or raises the score, but no text is called a machine's for these alone.
/** What only an assistant or its tool leaves in a text: one is enough. */
const PROOF = new Set(["chat-answer", "chat-trace"]);
const COMMON = new Set(["triad", "triad-beat", "adverb", "adverbs", "connector", "anaphora", "even", "punchline", "dash", "wordy", "usage", "contrast-only", "contrast-tail", "announce-soft", "gerund-soft",
  "synonyms", "said", "open-mark", "calque-caps", "calque-comma", "title-colon", "dot-join", "bold", "bold-lead", "heads", "emoji", "ui-hype"]);
const WORD = /[\p{L}\p{N}]+(?:['’\-][\p{L}\p{N}]+)*/gu;
const END = /[.!?…]+["'”’»)\]]*(?=\s|$)/gu;
const SHORT = new Set(("sr sra srta sres dr dra d dña prof profa ing lic ej pág págs p pp núm nº n.º art cap fig vol ed ee uu aa vv av avda tel ud uds vd vds st mr mrs ms vs e.g i.e inc ltd co jr "
  + "gen col sgt capt rev hon approx dept est no nos").split(" "));
const EMOJI = /[\u{1F000}-\u{1FAFF}\u2600-\u26FF\u2705\u2728\u274C\u274E\u2753-\u2757\u2764\u2B50\u2B55\u231A\u231B\u23E9-\u23F3]\uFE0F?/gu;
const MARKUP = new RegExp([
  "(?<fence>^[ \\t]*(?:```|~~~)[^\\n]*\\n[\\s\\S]*?(?:^[ \\t]*(?:```|~~~)[ \\t]*$|(?![\\s\\S])))", "(?<comment><!--[\\s\\S]*?-->)", "(?<image>!\\[[^\\]\\n]*\\]\\([^)\\n]*\\))",
  "(?<link>\\[(?<label>[^\\]\\n]+)\\]\\([^)\\n]*\\))", "(?<code>`[^`\\n]+`)", "(?<url>https?:\\/\\/[^\\s)>\\]]+)", "(?<tag><\\/?[a-zA-Z][^<>\\n]{0,300}>)",
  "(?<mark>\\*\\*\\*|\\*\\*|__|~~|(?<![\\p{L}\\p{N}_*])\\*(?=[^\\s*])|(?<=[^\\s*])\\*(?![\\p{L}\\p{N}_*])|(?<![\\p{L}\\p{N}_])_(?=[^\\s_])|(?<=[^\\s_])_(?![\\p{L}\\p{N}_]))",
].join("|"), "gmu");
const HEAD = /^\s{0,3}#{1,6}\s+/u, RULER = /^\s*(?:[-*_=]\s*){3,}$/u, ITEM = /^\s*(?:[-*+•‣▪]|[0-9]{1,3}[.)])\s+/u;
const SPEAK = /^\s*(?:[—―–]|--)\s?(?=[^\s-])/u, HYPHEN = /^\s*-\s?(?=[¿¡«"“A-ZÁÉÍÓÚÜÑ])/u;
const ES = new Set("el la los las de del que y en un una por con para no se su lo como más pero es al le ya o este sí porque esta entre cuando muy sin sobre también me hasta hay donde quien desde todo nos".split(" "));
const EN = new Set("the of and to in a is that for it as was with be by on not he his but at are this have from or had an they which you were her she there been their has will would what i my".split(" "));
const W = "0-9A-Za-z_\\u00AA\\u00B5\\u00BA\\u00C0-\\u00D6\\u00D8-\\u00F6\\u00F8-\\u024F\\u1E00-\\u1EFF";

const BY_ID = new Map(DATA.rules.map((r) => [r.id, r]));
const SETS = Object.fromEntries(Object.entries(DATA.sets).map(([lang, s]) => [lang, Object.fromEntries(Object.entries(s).map(([k, v]) => [k, k === "synonyms" ? v : new Set(v)]))]));
const compiled = new Map();
function pattern(source) {
  let re = compiled.get(source);
  if (!re) compiled.set(source, re = new RegExp(source, "gu"));
  return re;
}
const all = (re, text) => [...text.matchAll(re)];
const isUpper = (c) => !!c && c === c.toUpperCase() && c !== c.toLowerCase();
const isLower = (c) => !!c && c === c.toLowerCase() && c !== c.toUpperCase();
const isSpace = (c) => !!c && /\s/u.test(c);
const isAlpha = (c) => !!c && /\p{L}/u.test(c);
function strip(text, chars) {
  let a = 0, b = text.length;
  while (a < b && chars.includes(text[a])) a++;
  while (b > a && chars.includes(text[b - 1])) b--;
  return text.slice(a, b);
}
/** How many of these spans, in order, start at `place` or before. */
export function after(spans, place) {
  let low = 0, high = spans.length;
  while (low < high) { const mid = (low + high) >> 1; if (spans[mid][0] <= place) low = mid + 1; else high = mid; }
  return low;
}
const countWords = (text) => { let n = 0; for (const _ of text.matchAll(WORD)) n++; return n; };
const escape = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
/** Rounds a half to the even digit, as the Python twin does. */
export function round(value, digits) {
  const k = 10 ** digits, x = value * k, low = Math.floor(x), rest = x - low;
  return (Math.abs(rest - 0.5) < 1e-9 ? (low % 2 ? low + 1 : low) : Math.round(x)) / k;
}

/** Every rule: `{id, group, grades: {genre: grade}, why, hint}`. */
export function rules() {
  return DATA.rules.map((r) => ({ id: r.id, group: r.group, why: r.why, hint: r.hint, grades: Object.fromEntries(DATA.genres.map((g, i) => [g, GRADES[LETTER[r.grades[i]]]]).filter(([, v]) => v)) }));
}
/** The name of each group of rules in both languages. */
export const groups = DATA.groups;

export function genreOf(name) {
  const key = String(name || "").trim().toLowerCase(), known = ALIASES[key] || key;
  return GENRES.includes(known) || known === "line" || known === "gesture" ? known : "general";
}

export function language(text) {
  const words = (text.slice(0, 6000).match(WORD) || []).map((w) => w.toLowerCase());
  let es = 0, en = 0;
  for (const w of words) { if (ES.has(w)) es++; if (EN.has(w)) en++; }
  if (es === en) return /[ñ¿¡áéíóú]/u.test(text.slice(0, 6000)) || !en ? "es" : "en";
  return es > en ? "es" : "en";
}

function lower(text) {
  const low = text.toLowerCase();
  return low.length === text.length ? low : Array.from({ length: text.length }, (_, i) => { const c = text[i].toLowerCase(); return c.length === 1 ? c : text[i]; }).join("");
}

// ------------------------------------------------------------------------------------------------------------ reading the text
export class View {
  constructor(text, lang, genre) {
    Object.assign(this, { text, lang, genre });
    const chars = [], at = [];
    let last = 0, opened = null;
    const keep = (a, b) => { chars.push(text.slice(a, b)); for (let i = a; i < b; i++) at.push(i); };
    this.bold = [];
    const front = /^---[ \t]*\n[\s\S]{0,4000}?\n---[ \t]*(?:\n|$)/u.exec(text);
    if (front && /^[\p{L}\p{N}_][\p{L}\p{N}_ -]*:/mu.test(front[0])) last = front[0].length;
    MARKUP.lastIndex = last;
    for (let m = MARKUP.exec(text); m; m = MARKUP.exec(text)) {
      const start = m.index, end = start + m[0].length, g = m.groups;
      keep(last, start);
      last = end;
      if (g.link !== undefined) keep(start + 1, start + 1 + g.label.length);
      else if (g.code !== undefined || g.url !== undefined) { chars.push("x"); at.push(start); }
      else if (g.fence !== undefined) { chars.push("\n"); at.push(start); }
      else if (g.mark !== undefined && ["**", "__", "***"].includes(g.mark)) {
        if (opened === null) opened = start;
        else if (!text.slice(opened, start).includes("\n")) { this.bold.push([opened, end]); opened = null; } else opened = start;
      }
      if (!m[0].length) MARKUP.lastIndex++;
    }
    MARKUP.lastIndex = 0;
    keep(last, text.length);
    at.push(text.length);
    this.at = at;
    let clean = chars.join("");
    const lines = [];
    let start = 0;
    for (const piece of clean.split("\n")) { lines.push([start, start + piece.length]); start += piece.length + 1; }
    const filled = lines.filter(([a, b]) => clean.slice(a, b).trim()).map(([a, b]) => b - a), inner = filled.filter((n) => n >= 50);
    const wrapped = filled.length >= 6 && filled.length < lines.length - 1 && inner.length >= 0.55 * filled.length && filled.reduce((a, b) => Math.max(a, b), 0) <= 100
      && lines.filter(([a, b]) => b - a >= 50 && !".!?…:»”\"".includes(clean.slice(a, b).trimEnd().slice(-1) || "·")).length >= 0.5 * inner.length;
    const blocks = [], joins = [], fiction = genre === "novel" || genre === "diary";
    let current = null;
    for (const [a, b] of lines) {
      const line = clean.slice(a, b);
      if (!line.trim()) { current = null; continue; }
      if (RULER.test(line) || line.trimStart().startsWith("|")) { current = null; continue; }
      let m = HEAD.exec(line);
      if (m) { blocks.push({ kind: "head", start: a + m[0].length, end: b, level: (m[0].match(/#/g) || []).length }); current = null; continue; }
      let kind = "body", skip = line.length - line.trimStart().length;
      const speak = SPEAK.exec(line) || (fiction ? HYPHEN.exec(line) : null);
      m = ITEM.exec(line);
      if (speak && (fiction || "—―".includes(line.trimStart()[0]) || line.trimStart().startsWith("--"))) { kind = "speech"; skip = speak[0].length; }
      else if (m) { kind = "item"; skip = m[0].length; }
      else if (line.trimStart().startsWith(">")) { kind = "quote"; skip = /^\s*>+\s?/u.exec(line)[0].length; }
      if (current !== null && wrapped && kind === "body") { joins.push(a - 1); current.end = b; continue; }
      current = { kind, start: a + Math.min(skip, line.length), end: b, line: a };
      blocks.push(current);
    }
    if (joins.length) { const pieces = clean.split(""); for (const i of joins) pieces[i] = " "; clean = pieces.join(""); }
    Object.assign(this, { clean, blocks, wrapped, low: lower(clean), words: 0, sentences: [] });
    blocks.forEach((block, n) => {
      block.words = countWords(clean.slice(block.start, block.end));
      this.words += block.words;
      block.first = this.sentences.length;
      if (block.kind !== "head") this.split(block, n);
      block.last = this.sentences.length;
    });
    this.speech = fiction ? this.dialogue() : [];
    this.quoted = fiction ? [] : all(/«[^«»\n]{2,600}»|“[^“”\n]{2,600}”|(?<![\p{L}\p{N}_])"[^"\n]{2,600}"(?![\p{L}\p{N}_])/gu, clean).map((m) => [m.index, m.index + m[0].length]);
  }

  split(block, n) {
    const { clean } = this, end = block.end;
    let start = block.start;
    for (const m of all(END, clean.slice(block.start, end))) {
      const from = block.start + m.index, stop = from + m[0].length, after = clean.slice(stop, end).trimStart();
      if (after && (isLower(after[0]) || ",;:".includes(after[0]))) continue;
      if (m[0] === "." && after) {
        const head = /([^\s(«“"¿¡—]+)$/u.exec(clean.slice(start, from)), word = head ? head[1] : "";
        if (SHORT.has(word.toLowerCase()) || (word.length === 1 && isUpper(word)) || /^(?:[\p{L}\p{N}_]\.)+[\p{L}\p{N}_]$/u.test(word)) continue;
      }
      this.sentence(start, stop, n);
      start = stop;
    }
    this.sentence(start, end, n);
  }

  sentence(a, b, n) {
    const { clean } = this;
    while (a < b && isSpace(clean[a])) a++;
    while (b > a && isSpace(clean[b - 1])) b--;
    const words = clean.slice(a, b).match(WORD) || [];
    if (words.length) this.sentences.push({ start: a, end: b, words: words.length, block: n, first: words[0].toLowerCase(), kind: this.blocks[n].kind });
  }

  dialogue() {
    const spans = [];
    for (const block of this.blocks) {
      const a = block.start, b = block.end, text = this.clean.slice(a, b);
      if (block.kind === "speech") {
        const opening = this.clean.slice(block.line, block.start);
        const mark = /[—―–]/u.test(opening) ? /[—―–]/gu : opening.includes("--") ? /--/gu : /(?<=\s)-(?=[^\s-])|(?<=[^\s-])-(?=[\s.,;:!?])/gu;
        let talking = true, last = a;
        for (const m of all(mark, text)) { if (talking) spans.push([last, a + m.index]); talking = !talking; last = a + m.index + m[0].length; }
        if (talking) spans.push([last, b]);
        continue;
      }
      for (const m of all(/[“"«]([^“”"«»\n]{1,1600})[”"»]|(?<![\p{L}\p{N}_])‘([^‘\n]{2,1600}?)’(?![\p{L}\p{N}_])/gu, text)) {
        const said = (m[1] || m[2] || "").trim();
        if (said && (".,!?…—-".includes(said[said.length - 1]) || (/^[A-ZÁÉÍÓÚÜÑ]/u.test(said) && said.includes(" ")))) spans.push([a + m.index, a + m.index + m[0].length]);
      }
    }
    return spans;
  }

  spoken(a, b) {
    const middle = Math.floor((a + b) / 2), i = after(this.speech, middle) - 1;
    return i >= 0 && middle < this.speech[i][1];
  }
  /** Words of the narrator's that go with a line of dialogue, before it or after it, in the same sentence. */
  beside(a, b) {
    const i = after(this.speech, a) - 1, gaps = [];
    if (i >= 0) gaps.push(this.clean.slice(this.speech[i][1], a));
    if (i + 1 < this.speech.length) gaps.push(this.clean.slice(b, this.speech[i + 1][0]));
    return !this.spoken(a, b) && gaps.some((gap) => gap.length <= 60 && !/[.!?;\n]/.test(gap));
  }
  told(s) { return (s.kind === "body" || s.kind === "quote") && !this.spoken(s.start, s.end); }
  back(a, b) { return b > a ? [this.at[a], this.at[b - 1] + 1] : [this.at[a], this.at[a]]; }
}

// --------------------------------------------------------------------------------------------------------------- the detectors
class Reader {
  constructor(view, genre) {
    Object.assign(this, { view, genre, lang: view.lang, column: DATA.genres.indexOf(genre), sets: SETS[view.lang], found: [] });
    this.lastBlock = view.blocks.filter((b) => b.kind !== "head").at(-1) || null;
  }

  grade(rule) { return LETTER[rule.grades[this.column]] ?? -1; }

  add(id, a, b, { why, fix, grade, raw, hint } = {}) {
    const rule = BY_ID.get(id), level = this.grade(rule), { view } = this;
    if (level < 0) return;
    if (!raw) {
      if (!["chat", "typography"].includes(rule.group) && view.quoted.some(([s, e]) => s < a && b < e)) return;
      if (rule.where && view.speech.length && view.spoken(a, b) === (rule.where === "narration")) return;
    }
    const [start, end] = raw ? [a, b] : view.back(a, b);
    const item = { id, group: rule.group, grade: grade ?? level, weight: rule.weight, start, end, why: why || rule.why };
    if (hint) item.hint = hint;
    if (fix !== undefined && fix !== null) {
      let [fa, fb, text] = Array.isArray(fix) ? fix : [a, b, fix];
      if (!raw) [fa, fb] = view.back(fa, fb);
      item.fix = { start: fa, end: fb, text };
    }
    this.found.push(item);
  }

  patterns() {
    const { view } = this;
    let rawLow = null;
    for (const rule of DATA.rules) {
      if (this.grade(rule) < 0) continue;
      for (const item of rule[this.lang]) {
        const base = item.raw ? (rawLow ??= lower(view.text)) : item.cs ? view.clean : view.low;
        if (item.a && !item.a.some((k) => base.includes(k))) continue;
        const at = item.at || rule.at;
        for (const m of base.matchAll(pattern(item.p))) {
          let a = m.index, b = a + m[0].length;
          if (m.groups?.x) { a = m.index + m[0].indexOf(m.groups.x); b = a + m.groups.x.length; }
          while (b > a && isSpace(base[b - 1]) && item.fix === undefined) b--;
          if (b <= a) continue;
          if (!item.raw && item.fix === undefined && !this.inOneBlock(a, b)) continue;     // words of two paragraphs are not one turn
          if (item.raw) { this.add(rule.id, a, b, { raw: true, fix: "" }); continue; }
          if (at && !this.placed(at, a, b)) continue;
          this.add(rule.id, a, b, { fix: item.fix === undefined ? undefined : this.replacement(item.fix, m, a, b), hint: item.hint });
        }
      }
    }
  }

  inOneBlock(a, b) {
    const { blocks } = this.view;
    let lo = 0, hi = blocks.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (blocks[mid].start <= a) lo = mid + 1; else hi = mid; }
    const block = blocks[lo - 1];
    return !block || a >= block.end || b <= block.end;
  }

  placed(at, a, b) {
    const { view } = this, { clean, blocks } = view;
    if (at === "doc" || at === "block" || at === "whole") {
      const block = blocks.find((x) => x.start <= a && a < x.end);
      if (!block || strip(clean.slice(block.start, a), " «“\"¡¿—")) return false;
      if (at === "whole") return !strip(clean.slice(b, block.end), " .!…");
      return at === "block" || block === blocks[0] || (blocks.length > 1 && block === blocks[1] && blocks[0].kind === "head");
    }
    if (at === "sent") return view.sentences.some((s) => s.start <= a && a < s.end && !strip(clean.slice(s.start, a), " «“\"¡¿—―–-"));
    if (at === "tail") return view.sentences.some((s) => s.end - 1 <= b && b <= s.end + 1);
    const last = this.lastBlock;
    if (!last || (blocks.length < 2 && at === "lastblock")) return false;
    if (at === "lastblock") return last.start <= a && !strip(clean.slice(last.start, a), " «“\"¡¿—");
    const ends = blocks.filter((x) => x.kind !== "head").slice(-2);
    return a >= ends[0].start && (b >= last.start || last.words < 25) && (blocks.length > 1 || a > last.start);
  }

  replacement(template, m, a, b) {
    const { clean } = this.view;
    if (template === "") return [a, b, ""];
    const text = template.replace(/\$([\p{L}\p{N}_])/gu, (_, name) => {
      const value = /[0-9]/.test(name) ? m[Number(name)] : m.groups?.[name];
      if (!value) return "";
      const from = m.index + m[0].indexOf(value);
      return clean.slice(from, from + value.length);
    });
    return isUpper(clean[a]) && isLower(text[0]) ? text[0].toUpperCase() + text.slice(1) : text;
  }

  typography() {
    const { view } = this, { clean } = view, es = this.lang === "es";
    for (const block of view.blocks) {
      if (block.kind === "speech") continue;
      const a = block.start, text = clean.slice(a, block.end);
      if (!text.includes("—") && !text.includes(" – ") && !text.includes(" -- ")) continue;
      const spans = (re) => all(re, text).map((m) => [m.index, m.index + m[0].length]);
      const loose = spans(/\s(?:—|–|--)\s/gu), tight = spans(/(?<=[\p{L}\p{N}_])—(?=[\p{L}\p{N}_])/gu), used = [];
      if (es) {
        loose.forEach(([s, e], i) => {
          if (used.some(([v, u]) => s < u && s >= v)) return;
          const next = loose[i + 1], pair = next && !/[.!?…:]\s/u.test(text.slice(e, next[0])) && next[0] - e <= 160 ? next : null;
          if (pair) {
            const inner = text.slice(e, pair[0]).trim();
            this.add("dash", a + s + 1, a + pair[1] - 1, { fix: [a + s, a + pair[1], inner.includes(",") ? ` (${inner}) ` : `, ${inner}, `] });
            used.push([s, pair[1]]);
          } else this.add("dash", a + s + 1, a + e - 1);
        });
        for (const [s, e] of tight) this.add("dash", a + s, a + e);
        for (const [s, e] of spans(/(?<=\s)—(?=\S)[^—\n]{2,200}(?<=\S)—(?=[\s.,;:)]|$)/gu)) this.add("dash", a + s, a + e, { grade: 0 });
      } else {
        for (const [s, e] of [...loose, ...tight, ...spans(/(?<=[\p{L}\p{N}_])—(?=["“”\s])|(?<=\s)—(?=[\p{L}\p{N}_])/gu)].sort((x, y) => x[0] - y[0] || x[1] - y[1])) {
          this.add("dash", a + s + (isSpace(text[s]) ? 1 : 0), a + e - (isSpace(text[e - 1]) ? 1 : 0), { grade: 0 });
        }
      }
    }
    for (const m of all(EMOJI, view.text)) {
      const stop = m.index + m[0].length;
      this.add("emoji", m.index, stop + (view.text[stop] === " " ? 1 : 0), { raw: true, fix: "" });
    }
    const { text, bold } = view;
    const lead = bold.filter(([x, y]) => /^\s*(?:[-*+•]|[0-9]{1,3}[.)])?\s*$/u.test(text.slice(text.lastIndexOf("\n", x - 1) + 1, x))
      && (text.slice(y - 3, y - 2) === ":" || (text[y] !== undefined ? ":.".includes(text[y]) : true) || [" — ", " – ", " - "].includes(text.slice(y, y + 3))));
    if (lead.length >= 3) for (const [x, y] of lead) this.add("bold-lead", x, y, { raw: true });
    const loud = lead.length >= 3 ? bold.filter((s) => !lead.includes(s)) : bold;
    if (loud.length && (this.genre === "novel" || this.genre === "diary" || (loud.length >= 3 && view.words / loud.length < 120))) {
      for (const [x, y] of loud) this.add("bold", x, y, { raw: true, fix: strip(text.slice(x, y), "*_") });
    }
    const heads = view.blocks.filter((b) => b.kind === "head");
    if (heads.length >= 3 && view.words / heads.length < 90) {
      this.add("heads", heads[0].start, heads[0].end, { why: { es: `${heads.length} títulos para ${view.words} palabras.`, en: `${heads.length} headings for ${view.words} words.` } });
    }
    const titles = [...heads, ...view.blocks.slice(0, 1).filter((b) => b.kind === "body" && b.words <= 14 && !".!?…:,;".includes(clean.slice(b.start, b.end).trimEnd().slice(-1)))];
    for (const b of titles) {
      const title = clean.slice(b.start, b.end).trim();
      if (/^[^:\n]{3,48}: [^:\n]{8,}$/u.test(title) && !/^[\p{L}\p{N}_]+ [0-9]/u.test(title)) this.add("title-colon", b.start, b.end, { grade: Math.min(1, Math.max(0, this.grade(BY_ID.get("title-colon")))) });
      if (es) this.titleCase(b);
    }
    if (es) {
      for (const s of view.sentences) {
        const line = clean.slice(s.start, s.end), tail = line.replace(/["'”’»)\] ]+$/u, "");
        for (const [closing, opening] of [["?", "¿"], ["!", "¡"]]) {
          if (tail.endsWith(closing) && !line.includes(opening) && s.words <= 40) {
            this.add("open-mark", s.start, s.end, { fix: s.words <= 14 && !line.includes(",") && !line.includes("—") && isAlpha(line[0]) ? [s.start, s.start, opening] : undefined });
          }
        }
      }
    }
  }

  titleCase(block) {
    const { clean } = this.view, a = block.start, b = block.end;
    if (clean.slice(a, b).includes("|") || clean.slice(a, b).includes(" - ")) return;
    const words = all(WORD, clean.slice(a, b)).map((m) => ({ at: a + m.index, w: m[0] })).slice(1);
    const allUpper = (w) => w === w.toUpperCase() && w !== w.toLowerCase();
    const long = words.filter(({ w }) => w.length > 3 && !allUpper(w) && isAlpha(w[0])), caps = long.filter(({ w }) => isUpper(w[0]));
    if (caps.length < 2 || caps.length < 0.7 * long.length) return;
    const rest = `${clean.slice(0, a)} ${clean.slice(b)}`;
    const common = caps.filter(({ w }) => new RegExp(`(?<![${W}])${escape(w.toLowerCase())}(?![${W}])`, "u").test(rest));
    if (caps.length < 3 && !common.length) return;
    let text = clean.slice(a, b);
    for (const { at, w } of words) if (isUpper(w[0]) && !allUpper(w)) text = text.slice(0, at - a) + w[0].toLowerCase() + text.slice(at - a + 1);
    this.add("calque-caps", a, b, { fix: common.length === caps.length ? text : undefined });
  }

  shape() {
    const { view } = this, { low, clean, sentences } = view, es = this.lang === "es";
    const both = es ? "(?:y|e|o|u|ni)" : "(?:and|or|nor)", l = "A-Za-z\\u00AA\\u00B5\\u00BA\\u00C0-\\u00D6\\u00D8-\\u00F6\\u00F8-\\u024F", w = `[${l}]+(?:['’\\-][${l}]+)*`;
    const triad = pattern(`(?<a>${w}(?: ${w}){0,2}), (?<b>${w}(?: ${w}){0,1}),? ${both} (?<c>${w}(?: ${w}){0,2})(?=\\s*(?:[.,;:!?…)»”"]|—|$))`);
    for (const s of sentences) {
      const line = low.slice(s.start, s.end);
      if (!line.includes(",")) continue;
      for (const m of line.matchAll(triad)) {
        const { a: ga, b: gb, c: gc } = m.groups, size = gb.split(" ").length, head = ga.split(" ");
        if (head.length < size || gc.split(" ").length > size + 1) continue;
        const from = s.start + m.index, a = from + head.slice(0, -size).join(" ").length + (head.length > size ? 1 : 0);
        if (low.slice(Math.max(s.start, a - 2), a) === ", ") continue;
        const end = from + m[0].length;
        if (isUpper(clean[from + ga.length + 2]) || isUpper(clean[end - gc.length])) continue;
        this.add("triad", a, end);
      }
    }
    let run = [];
    const beat = (s) => s && view.told(s) && s.words <= 4 && /[\p{L}\p{N}]\.$/u.test(clean.slice(s.start, s.end));
    for (const s of [...sentences, null]) {
      if (beat(s) && (!run.length || run.at(-1).block === s.block)) { run.push(s); continue; }
      if (run.length >= 3) this.add("triad-beat", run[0].start, run.at(-1).end);
      run = beat(s) ? [s] : [];
    }
    this.adverbs();
    this.rhythm();
    this.synonyms();
  }

  adverbs() {
    const { view } = this, es = this.lang === "es";
    const found = all(pattern(`(?<![${W}])\\p{L}{3,}${es ? "mente" : "ly"}(?![${W}])`), view.low).filter((m) => !this.sets.mente.has(m[0])).map((m) => [m.index, m.index + m[0].length]);
    for (let i = 0; i < found.length;) {
      let j = i;
      while (j + 1 < found.length && found[j + 1][0] - found[j][1] <= 60 && !/[.!?…;:\n]/u.test(view.clean.slice(found[j][1], found[j + 1][0]))) j++;
      if (j > i && (es || j > i + 1 || found[i + 1][0] - found[i][1] <= 12)) this.add("adverbs", found[i][0], found[j][1]);
      else for (const [a, b] of found.slice(i, j + 1)) this.add("adverb", a, b);
      i = j + 1;
    }
  }

  rhythm() {
    const { view } = this, told = view.sentences.filter((s) => view.told(s));
    let best = null;
    for (let i = 0; i < told.length;) {
      let low = told[i].words, high = low, j = i;
      while (j + 1 < told.length && told[j + 1].words >= 7 && told[j + 1].block - told[j].block <= 1) {
        const n = told[j + 1].words;
        if (Math.max(high, n) - Math.min(low, n) > Math.max(3, 0.25 * (low + high) / 2)) break;
        low = Math.min(low, n); high = Math.max(high, n); j++;
      }
      if (low >= 7 && j - i + 1 >= 5 && (!best || j - i > best[1] - best[0])) best = [i, j];
      i = Math.max(i + 1, j);
    }
    if (best) {
      const part = told.slice(best[0], best[1] + 1).map((s) => s.words), n = part.length, lo = Math.min(...part), hi = Math.max(...part);
      this.add("even", told[best[0]].start, told[best[1]].end, { why: { es: `${n} frases seguidas de entre ${lo} y ${hi} palabras.`, en: `${n} sentences in a row of ${lo} to ${hi} words.` } });
    }
    for (let i = 0; i < told.length;) {
      let j = i;
      while (j + 1 < told.length && told[j + 1].first === told[i].first && told[j + 1].block - told[j].block <= 1) j++;
      if (j - i + 1 >= (this.sets.stop.has(told[i].first) ? 4 : 3)) {
        const word = strip(view.clean.slice(told[i].start, told[i].end).trim().split(/\s+/u)[0], "«“\"¿¡");
        this.add("anaphora", told[i].start, told[j].end, { why: { es: `${j - i + 1} frases seguidas empiezan por «${word}».`, en: `${j - i + 1} sentences in a row start with “${word}”.` } });
      }
      i = j + 1;
    }
    const ends = [];
    let paragraphs = 0;
    for (const block of view.blocks) {
      const part = view.sentences.slice(block.first, block.last);
      if (block.kind !== "body" || part.length < 3 || block.words < 30) continue;
      paragraphs++;
      const last = part.at(-1);
      if (last.words <= 5 && (block.words - last.words) / (part.length - 1) >= 10 && !view.spoken(last.start, last.end)) ends.push(last);
    }
    if (ends.length >= 2 && ends.length >= 0.4 * paragraphs) for (const s of ends) this.add("punchline", s.start, s.end);
  }

  synonyms() {
    const { view } = this, places = new Map();
    let order = 0;
    for (const m of view.low.matchAll(WORD)) {
      order++;
      if (!places.has(m[0])) places.set(m[0], []);
      places.get(m[0]).push([order, m.index, m.index + m[0].length]);
    }
    for (const group of this.sets.synonyms) {
      const hits = [];
      for (const word of group) for (const form of [word, `${word}s`, `${word}es`]) for (const [o, a, b] of places.get(form) || []) hits.push([o, a, b, word]);
      if (new Set(hits.map((h) => h[3])).size < 3) continue;
      hits.sort((x, y) => x[0] - y[0]);
      for (let i = 0; i < hits.length;) {
        const near = hits.slice(i).filter((h) => h[0] - hits[i][0] <= 90), kinds = [...new Set(near.map((h) => h[3]))];
        if (kinds.length < 3) { i++; continue; }
        const third = near.find((h) => h[3] === kinds[2]), listed = kinds.join(", ");
        this.add("synonyms", third[1], third[2], { why: { es: `Cambia de palabra para no repetirla: ${listed}.`, en: `It changes the word so as not to repeat it: ${listed}.` } });
        i += near.length;
      }
    }
    if (view.speech.length) {
      const outside = (set) => [...set].flatMap((word) => places.get(word) || []).filter(([, a, b]) => view.beside(a, b));
      const fancy = outside(this.sets.said), plain = outside(this.sets.plain).length;
      if (fancy.length >= 3 && fancy.length > 0.6 * (fancy.length + plain)) for (const [, a, b] of fancy.sort((x, y) => x[1] - y[1])) this.add("said", a, b);
    }
  }

  labels() {
    const { view } = this;
    for (const block of view.blocks) {
      const text = view.clean.slice(block.start, block.end).trimEnd();
      if (block.words > 0 && block.words <= 3 && text.endsWith(".") && !text.endsWith("..")) {
        const end = block.start + text.length;
        this.add("ui-stop", block.start, end, { fix: [end - 1, end, ""] });
      }
    }
  }
}

// --------------------------------------------------------------------------------------------------------------- the judgement
function settle(reader) {
  const found = reader.found.map((f, i) => [f, i]).sort(([x, i], [y, j]) => x.start - y.start || y.end - x.end || y.grade - x.grade || y.weight - x.weight || i - j).map(([f]) => f);
  const kept = [];
  for (const f of found) {
    const clash = kept.slice(-6).reverse().find((k) => f.start < k.end && k.start < f.end && (k.id === f.id || k.group === f.group || f.id === "empty-word"));
    if (!clash || (["rhythm", "typography"].includes(f.group) && clash.group !== f.group)) kept.push(f);
    else if (f.grade > clash.grade || (f.grade === clash.grade && f.weight > clash.weight)) kept[kept.indexOf(clash)] = f;
  }
  const dense = DATA.tune.dense?.[reader.lang] || {}, usual = { ...dense["*"], ...dense[reader.genre] }, per = 1000 / Math.max(reader.view.words, 1);
  const counts = {};
  for (const f of kept) counts[f.id] = (counts[f.id] || 0) + 1;
  for (const f of kept) {
    const n = counts[f.id];
    if (f.grade === 0 && n >= 3 && n * per > (usual[f.id] ?? 6)) { f.grade = 1; f.piled = n; }
  }
  return kept;
}

function features(reader, found) {
  const { view } = reader, per = 1000 / Math.max(view.words, 1), out = {};
  for (const f of found) out[f.id] = (out[f.id] || 0) + per;
  for (const k of Object.keys(out)) out[k] = Math.log1p(out[k]);
  const told = view.sentences.filter((s) => view.told(s)).map((s) => s.words);
  if (told.length >= 5) {
    const mean = told.reduce((a, b) => a + b, 0) / told.length;
    out["~cv"] = Math.sqrt(told.reduce((a, n) => a + (n - mean) ** 2, 0) / told.length) / mean;
    out["~mean"] = Math.min(mean, 60) / 20;
    out["~short"] = told.filter((n) => n <= 5).length / told.length;
    out["~long"] = told.filter((n) => n >= 35).length / told.length;
  }
  return out;
}

function judge(reader, found) {
  const { words } = reader.view, model = DATA.tune.model?.[reader.lang]?.[["novel", "diary"].includes(reader.genre) ? "novel" : "other"];
  const seen = features(reader, found);
  let parts = {}, score, cut;
  if (model) {
    const mid = model.mid || {};
    for (const [k, v] of Object.entries(seen)) parts[k] = (model.w[k] || 0) * (v - (mid[k] || 0));
    for (const [k, w] of Object.entries(model.w)) if (!(k in seen) && k.startsWith("~")) parts[k] = -w * (mid[k] || 0);
    const total = model.bias + Object.values(parts).reduce((a, b) => a + b, 0);
    score = 1 / (1 + Math.exp(-Math.max(-30, Math.min(30, total))));
    cut = model.cut;
  } else {
    for (const f of found) parts[f.id] = (parts[f.id] || 0) + (f.weight * FACTOR[f.grade] * 1000) / Math.max(words, 1);
    score = 1 - Math.exp(-Object.values(parts).reduce((a, v) => a + Math.min(v, 12), 0) / 25);
    cut = { mixed: 0.45, machine: 0.75 };
  }
  const left = found.some((f) => PROOF.has(f.id) && f.grade === 2);      // nobody writes that; an empty slot or an offer, they might
  if (left) score = Math.max(score, 0.97);
  const reasons = Object.entries(parts).filter(([k, v]) => v > 0 && !k.startsWith("~")).sort((x, y) => y[1] - x[1]).slice(0, 5).map(([k]) => k);
  if (words < 60 && !left) return ["short", round(score, 3), reasons];
  const kinds = new Set(found.map((f) => f.id).filter((id) => !COMMON.has(id))).size;     // one habit, however often, is a writer's; several at once are not
  if (!left && kinds < (cut.kinds ?? 3)) score = Math.min(score, cut.machine - 0.001);
  return [score >= cut.machine || left ? "machine" : score >= cut.mixed ? "mixed" : "clean", round(score, 3), reasons];
}

/** Every tell in `text` with its place, and a verdict. `min` leaves out the lower grades. */
export function check(text, { genre = "general", lang, voice, min = "note", limit = 400 } = {}) {
  const began = now();
  text = String(text ?? "").replace(/\r\n/g, "\n");
  const kind = genreOf(genre), tongue = lang ? (String(lang).toLowerCase().startsWith("en") ? "en" : "es") : language(text);
  if (kind === "line" || kind === "gesture") return checkLine(text, kind, tongue, began);
  const view = new View(text, tongue, kind), reader = new Reader(view, kind);
  reader.patterns();
  reader.typography();
  reader.shape();
  if (kind === "ui") reader.labels();
  let found = settle(reader);
  const [verdict, score, reasons] = judge(reader, found);
  if (voice && voiceHook) found = voiceHook(text, voice, found);
  return answer(text, tongue, kind, found, verdict, score, reasons, view.words, min, limit, began);
}
const now = () => (globalThis.performance ? globalThis.performance.now() : Date.now());
let voiceHook = null;
/** prose-voice.js puts here how a text is held against a voice, so that this module works without it. */
export function setVoiceHook(fn) { voiceHook = fn; }

function answer(text, lang, genre, found, verdict, score, reasons, words, least, limit, began) {
  const floor = Math.max(0, GRADES.indexOf(least)), counts = { note: 0, check: 0, fault: 0 }, out = [];
  const starts = [0, ...all(/\n/g, text).map((m) => m.index + 1)];
  let row = 0;
  for (const f of [...found].sort((x, y) => x.start - y.start || x.end - y.end)) {
    counts[GRADES[f.grade]]++;
    if (f.grade < floor || out.length >= limit) continue;
    while (row + 1 < starts.length && starts[row + 1] <= f.start) row++;
    const hint = f.hint || BY_ID.get(f.id)?.hint || {};
    const item = { id: f.id, group: f.group, grade: GRADES[f.grade], weight: f.weight, start: f.start, end: f.end, line: row + 1, quote: text.slice(f.start, f.end), why: typeof f.why === "object" ? f.why[lang] : f.why, hint: typeof hint === "object" ? hint[lang] || "" : hint };
    if (f.fix) item.fix = f.fix;
    if (f.piled) item.piled = f.piled;
    out.push(item);
  }
  return { ok: true, lang, genre, words, verdict, score, reasons, counts, findings: out, ms: round(now() - began, 1) };
}

function foldChar(ch) {
  const base = ch.normalize("NFD")[0] || ch;
  if (/\p{Mn}/u.test(base)) return ch;
  const low = base.toLowerCase();
  return low.length === 1 ? low : base;
}
function checkLine(text, kind, lang, began) {
  const lists = DATA.lines || {}, found = [], folded = Array.from({ length: text.length }, (_, i) => foldChar(text[i])).join("");
  for (const entry of lists[kind]?.[lang] || []) {
    if (entry.a && !entry.a.some((k) => folded.includes(k))) continue;
    for (const m of folded.matchAll(pattern(entry.p))) {
      if (!m[0].trim()) continue;
      const group = lists.groups[entry.g], start = m.index, end = start + m[0].length;
      const item = { id: entry.g, group: kind, grade: entry.w - 1, weight: entry.w, start, end, why: group.name, hint: group.ask };
      const over = found.findIndex((f) => start < f.end && f.start < end);
      if (over < 0) found.push(item);
      else if (found[over].weight < item.weight) found[over] = item;
    }
  }
  const worst = found.reduce((a, f) => Math.max(a, f.grade), -1);
  return answer(text, lang, kind, found, worst === 2 ? "machine" : worst === 1 ? "mixed" : "clean", null, [], countWords(text), "note", 400, began);
}

// ------------------------------------------------------------------------------------------------------------ using the answer
/** The text with its mechanical fixes applied (only those of `ids` when given): `{text, applied}`. */
export function fix(text, seen, { ids, ...options } = {}) {
  text = String(text ?? "").replace(/\r\n/g, "\n");
  seen ||= check(text, options);
  const wanted = ids ? new Set(ids) : null, applied = [], out = [];
  let last = 0;
  for (const f of seen.findings.filter((x) => x.fix && (!wanted || wanted.has(x.id))).sort((x, y) => x.fix.start - y.fix.start || x.fix.end - y.fix.end)) {
    const { start: a, end: stop, text: put } = f.fix;
    let b = stop, fresh = put;
    if (a < last) continue;
    out.push(text.slice(last, a));
    if (fresh === "" && b > a) {
      const before = out.at(-1).slice(-1);
      while (b < text.length && " \t".includes(text[b]) && (!before || " \t\n".includes(before) || a === 0)) b++;
      const prior = text.slice(0, a).replace(/[ \t]+$/, "").slice(-1);
      if ((a === 0 || "\n.!?…".includes(prior)) && isLower(text[b])) { fresh = text[b].toUpperCase(); b++; }
      if (a === 0 || text[a - 1] === "\n") while (text[b] === "\n" && !fresh) b++;
    }
    out.push(fresh);
    last = b;
    applied.push({ id: f.id, before: text.slice(a, stop), after: put });
  }
  out.push(text.slice(last));
  return { text: out.join(""), applied };
}

/** What to tell whoever writes it again: each fault with its words and what to do, the heaviest first. */
export function advice(seen, { lang, limit = 14 } = {}) {
  const es = (lang || seen.lang) !== "en", heavy = seen.findings.filter((f) => f.grade !== "note");
  if (!heavy.length) return "";
  const byRule = new Map();
  for (const f of heavy) byRule.set(f.id, [...(byRule.get(f.id) || []), f]);
  const load = (g) => g.reduce((n, f) => n + f.weight * FACTOR[GRADES.indexOf(f.grade)], 0);
  const order = [...byRule.values()].map((g, i) => [g, i]).sort(([x, i], [y, j]) => load(y) - load(x) || i - j).map(([g]) => g);
  const lines = [es ? "Corrige solo esto y deja igual lo demás (datos, nombres, cifras y orden):" : "Correct only this and leave the rest as it is (facts, names, figures and order):"];
  for (const g of order.slice(0, limit)) {
    const quotes = g.slice(0, 4).map((f) => f.quote.trim().split(/\s+/u).join(" ")).map((q) => (q.length > 112 ? `${q.slice(0, 110)}…` : q)).map((q) => (es ? `«${q}»` : `“${q}”`)).join("; ");
    const more = g.length > 4 ? (es ? ` (y ${g.length - 4} más)` : ` (and ${g.length - 4} more)`) : "";
    lines.push(`- ${quotes}${more}. ${g[0].why} ${g[0].hint}`);
  }
  lines.push(es ? "No metas otros parecidos al corregir. Contesta solo con el texto." : "Do not bring in others like them. Answer with the text only.");
  return lines.join("\n");
}

const THINGS = [["novel", ["chapter", "writing", "scene", "story", "book"]], ["mail", ["mail", "email", "message", "draft", "letter", "reply"]], ["report", ["report", "document", "minutes"]], ["diary", ["diary", "entry", "journal"]]];

/** The kind of writing of a thing of the family (`hoard://app/type/id`). */
export function genreOfThing(uri) {
  const kind = (String(uri ?? "").split("//").slice(1).join("//").split("/")[1] || "").toLowerCase();
  return THINGS.find(([, kinds]) => kinds.includes(kind))?.[0] ?? "general";
}

/** For an agent that proposes: what reads as if a machine had written it in the text of its changes (`{n, before, after}`) and was not
 * there before. A fault is enough; doubts count when there are two kinds of them. */
export function written(changes, { genre = "general", limit = 10 } = {}) {
  const faults = [], doubts = [], kinds = new Set(), flat = (value) => value.trim().split(/\s+/u).join(" ");
  for (const change of changes) {
    const text = change.after, was = change.before;
    if (typeof text !== "string" || flat(text).split(" ").length < 8) continue;
    const old = typeof was === "string" ? flat(was.toLowerCase()) : "", seen = check(text, { genre, min: "check" });
    for (const f of seen.findings) {
      const quote = flat(f.quote);
      if (old && old.includes(quote.toLowerCase())) continue;
      const shown = quote.length <= 112 ? quote : `${quote.slice(0, 110)}…`, line = seen.lang === "es" ? `[${change.n}] «${shown}»: ${f.hint || f.why}` : `[${change.n}] “${shown}”: ${f.hint || f.why}`;
      if (f.grade === "fault") faults.push(line); else { doubts.push(line); kinds.add(f.id); }
    }
  }
  return [...new Set([...faults, ...(faults.length || kinds.size > 1 ? doubts : [])])].slice(0, limit);
}

const loadOf = (seen) => (seen.findings.reduce((n, f) => n + f.weight * FACTOR[GRADES.indexOf(f.grade)], 0) * 1000) / Math.max(seen.words, 40);

/** Check what an agent is about to hand over; with faults, `again(text, advice)` (may be async) writes it once more, at most twice.
 *  Resolves to the best version: `{text, seen, rounds, changed}`. One that loses figures or a third of its length is thrown away. */
export async function polish(text, again, { genre = "general", lang, voice, tries = 2 } = {}) {
  const facts = (value) => new Set(value.match(/[0-9]+(?:[.,:][0-9]+)*/g) || []);
  const whole = (old, next) => { const b = facts(next); return [...facts(old)].every((x) => b.has(x)); };
  const options = { genre, lang, voice }, done = fix(text, null, { genre, lang });
  let best = done.text, seen = check(best, options);
  const rounds = [{ round: 0, score: seen.score, faults: seen.counts.fault, checks: seen.counts.check, fixed: done.applied.length }];
  for (let n = 1; n <= Math.max(0, Math.min(2, tries)); n++) {
    if (["clean", "short"].includes(seen.verdict) && !seen.counts.fault && new Set(seen.findings.filter((f) => f.grade === "check").map((f) => f.id)).size < 2) break;
    const said = advice(seen);
    if (!said) break;
    let next;
    try { next = String((await again(best, said)) || "").trim(); } catch (error) { rounds.push({ round: n, error: String(error?.message || error).slice(0, 200) }); break; }
    if (!next || !whole(best, next) || next.length < (best.length > 800 ? 0.6 : 0.4) * best.length || next.length > 1.6 * best.length) { rounds.push({ round: n, rejected: next && !whole(best, next) ? "facts" : "length" }); continue; }
    next = fix(next, null, { genre, lang }).text;
    const then = check(next, options), better = then.counts.fault < seen.counts.fault || (then.counts.fault === seen.counts.fault && loadOf(then) < loadOf(seen));
    rounds.push({ round: n, score: then.score, faults: then.counts.fault, checks: then.counts.check, kept: better });
    if (better) { best = next; seen = then; }
  }
  return { text: best, seen, rounds, changed: best !== text };
}
