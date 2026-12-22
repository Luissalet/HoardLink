// The voice of somebody who writes, measured in their own texts: the twin of hoard_link/fam_voice.py (see there what each thing
// means), checked against the same cases. A plain module: no Node, no DOM. It brings the table of usual words with it, so import
// it only where a voice is worked out or compared.
//
//   import { profile, distance, brief } from "./hoard-commons/prose-voice.js";
//   const mine = profile(chapters, { name: "Novela", genre: "novel" });   // strings, or { text, title, uri }
//   distance(page, mine)                                                  // { total, verdict, traits, sites }
//   brief(mine, { about: "una discusión en la cocina" }).text             // what to tell whoever writes for them
//
// Importing it also teaches `check(text, { voice })` of prose.js to hold a text against a voice.
import DATA from "./prose-data.js";
import WORDS from "./prose-words.js";
import { View, genreOf, language, round, setVoiceHook } from "./prose.js";

export const MIN_WORDS = 800;
/** A text under this is read together with its neighbours. */
const SHORT = 150;
/** How far apart the pages of one writer usually are, and how much of what is beyond that counts. */
const WIDE = 3.2, SLOW = 0.3;
const CHUNK = 450, MAX_WORDS = 400_000, SPREADS = [0.057, 0.097, 0.228], PRIOR = 40_000;
const LETTER = "A-Za-z\\u00AA\\u00B5\\u00BA\\u00C0-\\u00D6\\u00D8-\\u00F6\\u00F8-\\u024F\\u1E00-\\u1EFF", W = `0-9_${LETTER}`;
const WORD = new RegExp(`[${LETTER}]+(?:['’\\-][${LETTER}]+)*`, "gu");
const set = (text) => new Set(text.split(" "));
const PERSON = {
  es: [set("yo me mí mi mis conmigo nosotros nos nuestro nuestra nuestros nuestras"), set("él ella ellos ellas su sus le les se lo la")],
  en: [set("i me my mine myself we us our ours i'm i've i'd i'll"), set("he she they him her them his their hers theirs")],
};
const TENSE = {
  es: [set("es está son están hay dice tiene va hace puede sabe quiere mira viene parece queda sale pasa llega sigue"), set("era fue estaba eran estaban había dijo tenía iba hizo podía sabía quería miró vino parecía quedó salió pasó llegó seguía hubo")],
  en: [set("is are has says goes does can knows wants looks comes seems takes stands turns"), set("was were had said went did could knew wanted looked came seemed took stood turned")],
};
const ADDRESS = {
  es: { "tú": set("tú te ti contigo tu tus tienes eres estás puedes quieres sabes dime mira oye"), usted: set("usted ustedes"), vos: set("vos sos tenés querés podés sabés"), vosotros: set("vosotros vosotras os vuestro vuestra vuestros vuestras tenéis sois estáis") },
  en: { you: set("you your yours") },
};
const SAID = { es: set("dijo dice decía digo dije dijeron"), en: set("said says say") };
const INNER = {
  es: set("pensó pensaba sintió sentía supo sabía recordó recordaba imaginó notó comprendió creyó creía temió preguntó preguntaba parecía pareció"),
  en: set("thought felt knew remembered wondered imagined noticed realized realised believed feared seemed supposed"),
};
const LIKE = { es: new RegExp(`(?<![${W}])como (?:un|una|unos|unas|si)(?![${W}])`, "gu"), en: new RegExp(`(?<![${W}])(?:like (?:a|an|the|some)|as if|as though)(?![${W}])`, "gu") };
const SMALLER = new RegExp(`(?<![${W}])[${LETTER}]{2,}(?:ito|ita|itos|itas|illo|illa|illos|illas)(?![${W}])`, "gu");
const NOT_SMALLER = set("cabecilla rodilla rodillas silla sillas milla millas orilla orillas villa villas castillo castillos cuchillo cuchillos bolsillo bolsillos pasillo pasillos amarillo amarilla amarillos amarillas brillo grillo "
  + "martillo ladrillo ladrillos tornillo sencillo sencilla sencillos sencillas mejilla mejillas semilla semillas capilla maravilla maravillas pesadilla pesadillas camilla barbilla plantilla costilla costillas "
  + "rosquilla zapatilla zapatillas anillo anillos grito gritos bendito maldito escrito escrita escritos escritas necesito visita visitas cita citas éxito delito favorito favorita infinito infinita distrito mérito espíritu "
  + "tránsito circuito requisito requisitos depósito propósito propósitos hábito hábitos crédito débito ámbito permito admito evito gratuito gratuita pastilla pastillas guerrilla tortilla tortillas vajilla cerilla "
  + "cerillas cepillo tobillo colmillo colmillos polilla parrilla varilla varillas astilla astillas pandilla taquilla ventanilla mantequilla cosquillas señorita señoritas habilita facilita necesita permita debilita solicita "
  + "evita invita quita grita imita limita visito invito");
const VERY = { es: set("muy tan bastante demasiado absolutamente completamente realmente"), en: set("very so quite really rather absolutely completely") };
const BUT = { es: set("y pero que porque ni o"), en: set("and but because or so nor") };
const SMALL_NAMES = set("— « “ \" - – -- ‘");

/** `[id, floor of the spread, unit, Spanish, English]`; `{0}` is the writer's figure and `{1}` the one here. */
export const TRAITS = [
  ["sentence", 1.5, "words", "Sus frases tienen {0} palabras de media; aquí, {1}.", "Their sentences run to {0} words; here, {1}."],
  ["swing", 0.08, "share", "Mezcla frases largas y cortas más que esto (variación de {0}; aquí, {1}).", "They mix long and short sentences otherwise (variation of {0}; here, {1})."],
  ["short", 0.05, "share", "Frases de cinco palabras o menos: {0} en lo suyo, {1} aquí.", "Sentences of five words or fewer: {0} in theirs, {1} here."],
  ["long", 0.04, "share", "Frases de más de treinta palabras: {0} en lo suyo, {1} aquí.", "Sentences over thirty words: {0} in theirs, {1} here."],
  ["paragraph", 14, "words", "Sus párrafos tienen {0} palabras; aquí, {1}.", "Their paragraphs run to {0} words; here, {1}."],
  ["comma", 9, "rate", "Comas por cada mil palabras: {0}; aquí, {1}.", "Commas per thousand words: {0}; here, {1}."],
  ["semicolon", 1.2, "rate", "Punto y coma por cada mil palabras: {0}; aquí, {1}.", "Semicolons per thousand words: {0}; here, {1}."],
  ["colon", 1.4, "rate", "Dos puntos por cada mil palabras: {0}; aquí, {1}.", "Colons per thousand words: {0}; here, {1}."],
  ["aside", 1.4, "rate", "Incisos entre rayas o paréntesis por cada mil palabras: {0}; aquí, {1}.", "Asides in dashes or brackets per thousand words: {0}; here, {1}."],
  ["ellipsis", 1, "rate", "Puntos suspensivos por cada mil palabras: {0}; aquí, {1}.", "Ellipses per thousand words: {0}; here, {1}."],
  ["exclaim", 1.2, "rate", "Exclamaciones por cada mil palabras: {0}; aquí, {1}.", "Exclamations per thousand words: {0}; here, {1}."],
  ["question", 1.8, "rate", "Preguntas por cada mil palabras: {0}; aquí, {1}.", "Questions per thousand words: {0}; here, {1}."],
  ["dialogue", 0.12, "share", "Diálogo: {0} de lo suyo; aquí, {1}.", "Dialogue: {0} of theirs; {1} here."],
  ["line", 2.5, "words", "Sus réplicas tienen {0} palabras; aquí, {1}.", "Their lines of dialogue run to {0} words; here, {1}."],
  ["tagged", 0.12, "share", "Dice quién habla en {0} de las réplicas; aquí, en {1}.", "They say who speaks in {0} of the lines; here, in {1}."],
  ["said", 0.15, "share", "Para acotar usa «dijo» {0} de las veces; aquí, {1}.", "Their tag is “said” {0} of the time; here, {1}."],
  ["adverb", 2, "rate", "Adverbios en -mente por cada mil palabras: {0}; aquí, {1}.", "Adverbs in -ly per thousand words: {0}; here, {1}."],
  ["like", 1.2, "rate", "Comparaciones por cada mil palabras: {0}; aquí, {1}.", "Comparisons per thousand words: {0}; here, {1}."],
  ["inner", 1.6, "rate", "Verbos de pensar y sentir por cada mil palabras: {0}; aquí, {1}.", "Verbs of thinking and feeling per thousand words: {0}; here, {1}."],
  ["first", 0.12, "share", "Primera persona: {0} de los pronombres; aquí, {1}.", "First person: {0} of the pronouns; here, {1}."],
  ["present", 0.15, "share", "Cuenta en presente {0} de las veces; aquí, {1}.", "They tell it in the present {0} of the time; here, {1}."],
  ["links", 0.05, "share", "Empieza por «y», «pero» o «que» {0} de las frases; aquí, {1}.", "They start {0} of the sentences with “and” or “but”; here, {1}."],
  ["smaller", 1, "rate", "Diminutivos por cada mil palabras: {0}; aquí, {1}.", "Diminutives per thousand words: {0}; here, {1}."],
  ["very", 1.6, "rate", "«Muy», «tan» y parecidos por cada mil palabras: {0}; aquí, {1}.", "“Very”, “so” and the like per thousand words: {0}; here, {1}."],
  ["longwords", 0.02, "share", "Palabras de diez letras o más: {0}; aquí, {1}.", "Words of ten letters or more: {0}; here, {1}."],
];
const TRAIT = new Map(TRAITS.map((t) => [t[0], t]));

const tables = {};
function reference(lang) {
  if (!tables[lang]) {
    const items = WORDS[lang].words.split(" "), words = new Map();
    for (let i = 0; i < items.length; i += 4) words.set(items[i], [Number(items[i + 1]), Number(items[i + 2]), Number(items[i + 3])]);
    tables[lang] = { ...WORDS[lang], words };
  }
  return tables[lang];
}
const DATA_SETS = {};
const watched = (lang) => (DATA_SETS[lang] ??= Object.fromEntries(["said", "plain", "mente"].map((k) => [k, new Set(DATA.sets[lang][k])])));
const low = (word) => word.toLowerCase().replaceAll("’", "'");
const sum = (xs) => xs.reduce((a, b) => a + b, 0);
const all = (re, text) => [...text.matchAll(re)];
const count = (text, what) => text.split(what).length - 1;
const wordsOf = (text) => all(WORD, text).map((m) => low(m[0]));
const isUpper = (c) => !!c && c === c.toUpperCase() && c !== c.toLowerCase();
const side = (kind) => (kind === "novel" || kind === "diary" ? "novel" : "other");
const byText = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

function textsOf(source) {
  const items = typeof source === "string" || !Array.isArray(source) ? [source] : source;
  return items.filter(Boolean).map((x) => (typeof x === "string" ? { text: x } : { ...x })).map((x) => ({ ...x, text: String(x.text ?? "").replace(/\r\n/g, "\n") })).filter((x) => x.text.trim());
}

/** Messages and lines of dialogue are too short to measure one by one: those under `SHORT` words are read together, a page at a time. */
function bundles(items) {
  const out = [], joined = (pile) => (pile.length === 1 ? pile[0] : { text: pile.map((p) => p.text).join("\n\n") });
  let pile = [], words = 0;
  for (const item of items) {
    const n = wordsOf(item.text).length;
    if (n >= SHORT) { out.push(item); continue; }
    pile.push(item);
    words += n;
    if (words >= CHUNK) { out.push(joined(pile)); pile = []; words = 0; }
  }
  if (pile.length) out.push(joined(pile));
  return out;
}

// ------------------------------------------------------------------------------------------------------------------ measuring
function pagesOf(view) {
  const pages = [];
  let start = null, words = 0;
  for (const block of view.blocks) {
    start ??= block.line ?? block.start;
    words += block.words;
    if (words >= CHUNK) { pages.push([start, block.end]); start = null; words = 0; }
  }
  if (start !== null) {
    if (pages.length && words < CHUNK * 0.5) pages[pages.length - 1] = [pages.at(-1)[0], view.blocks.at(-1).end];
    else pages.push([start, view.blocks.at(-1).end]);
  }
  return pages;
}
function first(starts, place) {
  let a = 0, b = starts.length;
  while (a < b) { const mid = (a + b) >> 1; if (starts[mid] < place) a = mid + 1; else b = mid; }
  return a;
}
const within = (items, starts, a, b) => items.slice(first(starts, a), first(starts, b));
const index = (view) => (view.starts ??= { sentences: view.sentences.map((s) => s.start), blocks: view.blocks.map((b) => b.start), speech: view.speech.map(([s]) => s) });

function measure(view, a, b) {
  const { lang, clean } = view, text = clean.slice(a, b), lower = view.low.slice(a, b), words = wordsOf(lower), n = Math.max(words.length, 1), per = 1000 / n, at = index(view);
  const sentences = within(view.sentences, at.sentences, a, b), told = sentences.filter((s) => view.told(s) || !view.speech.length).map((s) => s.words);
  const blocks = within(view.blocks, at.blocks, a, b).filter((x) => x.kind !== "head" && x.words), out = {};
  if (told.length >= 4) {
    const mean = sum(told) / told.length;
    out.sentence = mean;
    out.swing = Math.sqrt(sum(told.map((x) => (x - mean) ** 2)) / told.length) / mean;
    out.short = told.filter((x) => x <= 5).length / told.length;
    out.long = told.filter((x) => x > 30).length / told.length;
  }
  const body = blocks.filter((x) => x.kind === "body").map((x) => x.words);
  if (body.length >= 2) out.paragraph = sum(body) / body.length;
  Object.assign(out, { comma: count(text, ",") * per, semicolon: count(text, ";") * per, colon: count(text, ":") * per, ellipsis: (count(text, "…") + count(text, "...")) * per, exclaim: all(/!+/g, text).length * per, question: all(/\?+/g, text).length * per });
  let aside = count(text, "(") + sum(blocks.filter((x) => x.kind !== "speech").map((x) => all(/(?<=\s)[—–](?=\S)[^—–\n]{2,200}(?<=\S)[—–]/gu, clean.slice(Math.max(a, x.start), x.end)).length));
  if (lang === "en") aside += all(new RegExp(`(?<=[${W}])—(?=[${W}])|\\s[—–]\\s`, "gu"), text).length;
  out.aside = aside * per;
  const talk = within(view.speech, at.speech, a, b), starts = talk.map(([s]) => s);
  if (view.speech.length) {
    out.dialogue = sum(talk.map(([s, e]) => all(WORD, clean.slice(s, e)).length)) / n;
    const lines = blocks.filter((x) => within(starts, starts, x.start, x.end).length);
    if (lines.length >= 4) {
      const verbs = watched(lang);
      let tags = 0, said = 0, size = 0;
      for (const x of lines) {
        const own = within(talk, starts, x.start, x.end);
        size += sum(own.map(([s, e]) => all(WORD, clean.slice(s, e)).length));
        const tag = all(WORD, clean.slice(x.start, x.end)).filter((m) => { const p = x.start + m.index; return !own.some(([s, e]) => s <= p && p < e); }).map((m) => low(m[0])).find((w) => verbs.plain.has(w) || verbs.said.has(w));
        if (tag) { tags++; if (SAID[lang].has(tag)) said++; }
      }
      out.line = size / lines.length;
      out.tagged = tags / lines.length;
      if (tags >= 3) out.said = said / tags;
    }
  }
  const { mente } = watched(lang), ending = lang === "es" ? "mente" : "ly";
  out.adverb = words.filter((w) => w.endsWith(ending) && w.length > 5 && !mente.has(w)).length * per;
  out.like = all(LIKE[lang], lower).length * per;
  out.inner = words.filter((w) => INNER[lang].has(w)).length * per;
  if (lang === "es") out.smaller = all(SMALLER, lower).filter((m) => !NOT_SMALLER.has(m[0])).length * per;
  out.very = words.filter((w) => VERY[lang].has(w)).length * per;
  out.longwords = words.filter((w) => w.length >= 10).length / n;
  const outside = view.speech.length ? all(WORD, lower).filter((m) => !view.spoken(a + m.index, a + m.index + m[0].length)).map((m) => low(m[0])) : words;
  const [me, they] = PERSON[lang].map((s) => outside.filter((w) => s.has(w)).length);
  if (me + they >= 8) out.first = me / (me + they);
  const [now, then] = TENSE[lang].map((s) => outside.filter((w) => s.has(w)).length);
  if (now + then >= 5) out.present = now / (now + then);
  if (sentences.length >= 5) out.links = sentences.filter((s) => BUT[lang].has(s.first)).length / sentences.length;
  return out;
}

function rates(words, small) {
  const counts = new Map();
  for (const w of words) counts.set(w, (counts.get(w) || 0) + 1);
  const per = 1000 / Math.max(words.length, 1);
  return small.map((w) => (counts.get(w) || 0) * per);
}
const likely = (x, mean, sd, usual, spread) => Math.max(-3, Math.min(3, -0.5 * ((x - mean) / sd) ** 2 - Math.log(sd) + 0.5 * ((x - usual) / spread) ** 2 + Math.log(spread)));
const blend = (own, n, known, weight = 8) => Math.sqrt((own * own * n + known * known * weight) / (n + weight));
const ratio = (n, total, base) => Math.log((n + PRIOR * base) / (total + PRIOR) / base);
const baseOf = (word, usual) => { const e = usual.get(word); return e ? Math.max(e[0], e[1], 3) / 1e6 : 4e-6; };

function raw(own, traits, bag, size, small, figures, vocabulary, table, where) {
  const wide = Math.max(1, size), usual = table.traits[where];
  const apart = own.map((x, i) => likely(x, small[0][i], small[1][i] * wide, table.pop[where][i][0], table.pop[where][i][1]));
  const known = Object.entries(figures).filter(([k]) => k in traits && k in usual).map(([k, v]) => likely(traits[k], v.mean, v.sd * wide, usual[k][0], usual[k][1]));
  let n = 0, total = 0;
  for (const [word, times] of bag) { const k = Math.min(times, 3); total += k * Math.max(-1.5, Math.min(2.5, vocabulary(word))); n += k; }
  return total / Math.max(n, 1) / SPREADS[0] + sum(apart) / Math.max(apart.length, 1) / SPREADS[1] + sum(known) / Math.max(known.length, 1) / SPREADS[2];
}

function ownWords(view, named, plain) {
  const starts = new Set(view.sentences.map((s) => s.start)), out = [];
  for (const m of view.clean.matchAll(WORD)) {
    const w = m[0], key = low(w);
    if (isUpper(w[0])) {
      if (key !== "i" && !key.startsWith("i'") && !starts.has(m.index) && !/[¿¡«“"(—–\-:.!?…]\s*$/u.test(view.clean.slice(Math.max(0, m.index - 3), m.index))) { named?.set(key, (named.get(key) || 0) + 1); continue; }
    } else plain?.set(key, (plain.get(key) || 0) + 1);
    out.push([key, m.index, m.index + w.length]);
  }
  return out;
}

// ------------------------------------------------------------------------------------------------------------------ the profile
/** The voice in `texts` (strings, or `{text, title, uri}`), all of one person and one kind of writing. */
export function profile(texts, { name = "", genre = "general", lang, examples = 14 } = {}) {
  const items = textsOf(texts), kind = genreOf(genre), tongue = lang ? (String(lang).toLowerCase().startsWith("en") ? "en" : "es") : language(items.slice(0, 20).map((t) => t.text.slice(0, 4000)).join("\n"));
  const where = side(kind), table = reference(tongue), pages = [], small = [], bags = [], origin = [], named = new Map(), plain = new Map(), counts = new Map(), spread = new Map(), openings = new Map(), greetings = new Map(), farewells = new Map();
  const address = {}, marks = {}, passages = [], lengths = [];
  const more = (map, key, n = 1) => map.set(key, (map.get(key) || 0) + n);
  let total = 0, sentences = 0;
  for (const [number, item] of bundles(items).entries()) {
    const view = new View(item.text, tongue, kind);
    if (!view.blocks.length) continue;
    const words = ownWords(view, named, plain), places = words.map((w) => w[1]), cut = pagesOf(view);
    cut.forEach(([a, b], i) => {
      const inside = within(words, places, a, b);
      if (inside.length < 60) return;
      pages.push(measure(view, a, b));
      small.push(rates(wordsOf(view.clean.slice(a, b)), table.small));
      const page = pages.length - 1, bag = new Map();
      for (const [w] of inside) { more(bag, w); more(counts, w); if (!spread.has(w)) spread.set(w, new Set()); spread.get(w).add(page); }
      bags.push(bag);
      origin.push(number);
      total += inside.length;
      passages.push(...passagesOf(view, a, b, page, item, number, i === 0, i === cut.length - 1));
    });
    for (const s of view.sentences) {
      if (!view.told(s) && view.speech.length) continue;
      lengths.push(s.words);
      sentences++;
      const parts = all(WORD, view.low.slice(s.start, Math.min(s.end, s.start + 60))).map((m) => m[0]);
      for (const size of [2, 3]) if (parts.length > size) more(openings, parts.slice(0, size).join(" "));
    }
    for (const [form, forms] of Object.entries(ADDRESS[tongue])) {
      const hits = words.filter(([w, s, e]) => forms.has(w) && (!view.speech.length || view.spoken(s, e))).length;
      if (hits) address[form] = (address[form] || 0) + hits;
    }
    for (const block of view.blocks) if (block.kind === "speech") { const mark = view.clean.slice(block.line, block.start).trim().slice(0, 2); marks[mark] = (marks[mark] || 0) + 1; }
    for (const [s] of view.speech) if ("«“\"‘".includes(view.clean[s])) marks[view.clean[s]] = (marks[view.clean[s]] || 0) + 1;
    if (total > MAX_WORDS) break;
  }
  if (kind === "mail") for (const item of items.slice(0, 2000)) letter(new View(item.text, tongue, kind), greetings, farewells);
  for (const w of [...counts.keys()]) {                     // the names that also start sentences
    if (plain.has(w) || (!named.has(w) && table.words.has(w))) continue;
    total -= counts.get(w);
    for (const page of spread.get(w)) bags[page].delete(w);
    counts.delete(w);
    spread.delete(w);
  }
  const figures = figuresOf(pages, table, where), [centre, spreads] = centreOf(small, table), vocabulary = ratios(counts, spread, total, table, pages.length);
  const own = onThemselves(pages, small, bags, origin, counts, spread, total, table, where);
  lengths.sort((x, y) => x - y);
  const at = (q) => (lengths.length ? lengths[Math.min(lengths.length - 1, Math.floor(q * lengths.length))] : 0);
  const names = new Set([...named].filter(([w, n]) => n > (plain.get(w) || 0)).map(([w]) => w));     // Concha, though there is a shell on some page
  const [favourites, never] = vocabularyOf(counts, spread, pages.length, total, table, where, names);
  const ranked = (map) => [...map].sort((x, y) => y[1] - x[1] || byText(x[0], y[0]));
  const found = {
    v: 1, name, genre: kind, lang: tongue, texts: items.length, words: total, pages: pages.length, enough: total >= MIN_WORDS, traits: figures,
    sentences: { p10: at(0.1), p50: at(0.5), p90: at(0.9), p99: at(0.99) }, favourites, never,
    openings: ranked(openings).filter(([k, v]) => v >= Math.max(3, sentences * 0.006) && !k.split(" ").some((w) => names.has(w))).slice(0, 14),
    address: Object.fromEntries(Object.entries(address).sort((x, y) => y[1] - x[1])), marks: Object.fromEntries(Object.entries(marks).sort((x, y) => y[1] - x[1] || byText(x[0], y[0]))),
    small: [centre, spreads], vocabulary: vocabulary.map(([w, v]) => `${w} ${v}`).join(" "), unseen: round(Math.log(PRIOR / (total + PRIOR)), 3), own,
  };
  if (kind === "mail") {
    found.greetings = ranked(greetings).map(([k]) => k).slice(0, 5);
    found.farewells = ranked(farewells).map(([k]) => k).slice(0, 5);
  }
  found.examples = choose(passages, pages, small, centre, spreads, figures, examples);
  return found;
}

function figuresOf(pages, table, where, skip = new Set()) {
  const out = {};
  for (const [key, floor] of TRAITS) {
    const values = pages.filter((p, i) => key in p && !skip.has(i)).map((p) => p[key]);
    if (values.length >= Math.min(3, pages.length) && values.length) {
      const mean = sum(values) / values.length, known = (table.traits[where][key] || [0, floor, floor])[2];
      out[key] = { mean: round(mean, 4), sd: round(Math.max(floor * 0.4, blend(Math.sqrt(sum(values.map((v) => (v - mean) ** 2)) / values.length), values.length, known)), 4) };
    }
  }
  return out;
}
function centreOf(small, table, skip = new Set()) {
  const rows = small.filter((_, i) => !skip.has(i)), n = rows.length;
  if (!n) return [[], []];
  const means = rows[0].map((_, i) => sum(rows.map((r) => r[i])) / n);
  return [means.map((m) => round(m, 3)), means.map((m, i) => round(blend(Math.sqrt(sum(rows.map((r) => (r[i] - m) ** 2)) / n), n, table.within[i]), 3))];
}
function ratios(counts, spread, total, table, pages, keep = 1400) {
  const enough = pages >= 12 ? 3 : 2, rows = [];
  for (const [word, n] of counts) {
    if (spread.get(word).size < enough) continue;
    const value = ratio(n, total, baseOf(word, table.words));
    rows.push([Math.abs(value) * Math.sqrt(n), word, round(value, 2)]);
  }
  return rows.sort((x, y) => y[0] - x[0] || byText(x[1], y[1])).slice(0, keep).map(([, w, v]) => [w, v]);
}
function onThemselves(pages, small, bags, origin, counts, spread, total, table, where) {
  if (pages.length < 3) return [0, -3];
  const apart = new Map();
  origin.forEach((number, page) => apart.set(number, [...(apart.get(number) || []), page]));
  let parts = [...apart.values()];
  if (parts.length < 3 || Math.max(...parts.map((p) => p.length)) > 0.6 * pages.length) {
    const n = Math.min(10, pages.length);
    parts = Array.from({ length: n }, (_, i) => { const out = []; for (let p = Math.floor((i * pages.length) / n); p < Math.floor(((i + 1) * pages.length) / n); p++) out.push(p); return out; });
  } else if (parts.length > 40) parts = Array.from({ length: 40 }, (_, i) => parts.filter((_, j) => j % 40 === i).flat());
  const enough = pages.length >= 12 ? 3 : 2, usual = table.words, values = [];
  for (const part of parts) {
    const skip = new Set(part), gone = new Map();
    for (const page of part) for (const [w, n] of bags[page]) gone.set(w, (gone.get(w) || 0) + n);
    const rest = Math.max(1, total - sum([...gone.values()])), unseen = Math.log(PRIOR / (rest + PRIOR)), centre = centreOf(small, table, skip), figures = figuresOf(pages, table, where, skip);
    const vocabulary = (word) => {
      let left = 0;
      for (const p of spread.get(word)) if (!skip.has(p) && ++left >= enough) break;
      return left >= enough ? ratio(counts.get(word) - gone.get(word), rest, baseOf(word, usual)) : usual.has(word) ? unseen : 0.5 * unseen;
    };
    for (let i = 0; i < part.length; i += Math.max(1, Math.floor(part.length / 12))) {
      const page = part[i];
      values.push(raw(small[page], pages[page], bags[page], Math.sqrt(CHUNK / Math.max(sum([...bags[page].values()]), 60)), centre, figures, vocabulary, table, where));
    }
  }
  values.sort((x, y) => x - y);
  const middle = values[Math.floor(values.length / 2)], lowest = values[Math.floor(0.05 * values.length)];
  // A few odd pages do not make everybody's pages theirs: beyond what writers usually vary, the margin grows slowly.
  const wide = middle - lowest, margin = Math.max(0.6, wide <= WIDE ? wide : WIDE + SLOW * (wide - WIDE));
  return [round(middle, 3), round(middle - margin, 3)];
}

function letter(view, greetings, farewells) {
  const blocks = view.blocks.filter((b) => b.kind !== "head"), more = (map, key) => map.set(key, (map.get(key) || 0) + 1);
  if (blocks.length < 2) return;
  if (blocks[0].words <= 6) more(greetings, view.clean.slice(blocks[0].start, blocks[0].end).trim().replace(new RegExp(`(?<=\\s)[A-ZÁÉÍÓÚÑ][${W}'’\\-]*(?: [A-ZÁÉÍÓÚÑ][${W}'’\\-]*)*`, "gu"), "…"));
  for (const block of blocks.slice(1).reverse()) {
    const last = view.clean.slice(block.start, block.end).trim();
    if (block.words <= 7 && /[,.!]$/.test(last)) { more(farewells, last); return; }
  }
}

function vocabularyOf(counts, spread, pages, total, table, where, names) {
  const usual = table.words, column = where === "novel" ? 0 : 1, strong = [], never = [];
  for (const [word, n] of counts) {
    const size = spread.get(word).size;
    if (n < 4 || word.length < 2 || names.has(word) || size < Math.max(3, 0.08 * pages)) continue;
    const entry = usual.get(word), base = entry ? Math.max(entry[0], entry[1], 12) : 12, rate = (n * 1e6) / Math.max(total, 1);
    const score = Math.log((n + ((6 * base) / 1e6) * 100) / (total + 600)) - Math.log((base + 1) / 1e6), z = score * Math.sqrt(n);
    if (rate >= 2.2 * base && z >= 3) strong.push([z * Math.sqrt(size / Math.max(pages, 1)), word, n, rate / base]);
  }
  strong.sort((x, y) => y[0] - x[0] || byText(x[1], y[1]));
  for (const [word, entry] of total >= 5000 ? usual : []) {           // in a chapter or two an absence says nothing
    const wanted = (Math.min(entry[column], entry[2]) * total) / 1e6;
    if (wanted >= 5 && !counts.has(word) && word.length > 2) never.push([wanted, word]);
  }
  never.sort((x, y) => y[0] - x[0] || byText(x[1], y[1]));
  return [strong.slice(0, 60).map(([, w, n, times]) => [w, n, round(times, 1)]), never.slice(0, 80).map(([, w]) => w)];
}

const KINDS = {
  es: { start: set("arranque principio empieza empezar comienzo inicio"), end: set("final cierre termina acabar despedida"), dialogue: set("diálogo dialogo discusión discuten conversación hablan réplica pelea"), scene: set("descripción describe lugar paisaje casa acción escena") },
  en: { start: set("opening start begin beginning"), end: set("ending end close closing"), dialogue: set("dialogue conversation argument talk argue"), scene: set("description place landscape action scene") },
};

function passagesOf(view, a, b, page, item, number, opening, closing) {
  const at = index(view), blocks = within(view.blocks, at.blocks, a, b).filter((x) => x.kind !== "head"), out = [];
  for (let i = 0; i < blocks.length;) {
    let words = 0, j = i;
    while (j < blocks.length && words < 70) words += blocks[j++].words;
    if (words >= 45 && words <= 190) {
      const [s, e] = view.back(blocks[i].line ?? blocks[i].start, blocks[j - 1].end), part = blocks.slice(i, j);
      const talk = sum(part.filter((x) => x.kind === "speech" || within(view.speech, at.speech, x.start, x.end).length).map((x) => x.words));
      out.push({ text: view.text.slice(s, e).trim(), words, kind: talk > 0.5 * words ? "dialogue" : "scene", place: opening && i === 0 ? "start" : closing && j === blocks.length ? "end" : "", page, from: number,
        ...(item.title ? { title: String(item.title).slice(0, 120) } : {}), ...(item.uri ? { uri: item.uri } : {}) });
    }
    i = Math.max(j, i + 1);
  }
  return out;
}

function choose(passages, pages, small, centre, spreads, traits, limit) {
  const far = (page) => {
    const parts = Object.entries(pages[page]).filter(([k]) => k in traits).map(([k, v]) => Math.min(4, Math.abs(v - traits[k].mean) / traits[k].sd));
    const words = small[page].map((x, i) => Math.min(4, Math.abs(x - centre[i]) / spreads[i]));
    return sum(parts) / Math.max(parts.length, 1) + sum(words) / Math.max(words.length, 1);
  };
  const rank = new Map([...new Set(passages.map((x) => x.page))].map((p) => [p, round(far(p), 4)]));
  const ordered = [...passages].sort((x, y) => rank.get(x.page) - rank.get(y.page) || x.page - y.page || byText(x.text.slice(0, 40), y.text.slice(0, 40)));
  const chosen = [], used = new Set();
  for (const want of ["dialogue", "scene", "start", "end", "dialogue", "scene", "dialogue", "scene", "start", "end", "", "", "", "", "", ""]) {
    if (chosen.length >= limit) break;
    const x = ordered.find((p) => !chosen.includes(p) && !(["dialogue", "scene"].includes(want) && p.kind !== want) && !(["start", "end"].includes(want) && p.place !== want)
      && !used.has(p.page) && chosen.filter((c) => c.from === p.from).length <= Math.max(1, Math.floor(limit / 3)));
    if (x) { chosen.push(x); used.add(x.page); }
  }
  return chosen.map(({ page, from, ...x }) => Object.fromEntries(Object.entries(x).filter(([, v]) => v !== "")));
}

// ------------------------------------------------------------------------------------------------------------ how far from the voice
function shown(value, unit, lang) {
  if (unit === "share") return `${round(value * 100, 0)}${lang === "es" ? " %" : "%"}`;
  const text = (value < 10 ? round(value, 1).toFixed(1) : String(round(value, 0))).replace(/\.0$/, "");
  return lang === "es" ? text.replace(".", ",") : text;
}

/** How far `text` is from a voice: `total` is 0 for a typical page of theirs and 1 at the edge of what they write; `near` up to there, `off` up to 1.8, `far` beyond. */
export function distance(text, voice, { limit = 8 } = {}) {
  text = String(text ?? "").replace(/\r\n/g, "\n");
  const { lang, genre: kind } = voice, view = new View(text, lang, kind), words = wordsOf(view.clean);
  if (!view.blocks.length || !words.length) return { ok: true, words: 0, total: null, verdict: "short", traits: [], sites: [] };
  const table = reference(lang), here = measure(view, 0, view.clean.length), where = side(kind), size = Math.sqrt(CHUNK / Math.max(words.length, 60)), traits = [];
  for (const [key, floor, unit, es, en] of TRAITS) {
    const known = voice.traits[key];
    if (!known || !(key in here)) continue;
    const off = (here[key] - known.mean) / (Math.max(known.sd, floor) * Math.max(1, size));
    if (Math.abs(off) >= 1.2) traits.push({ id: key, theirs: known.mean, here: round(here[key], 4), off: round(off, 2), why: (lang === "es" ? es : en).replace("{0}", shown(known.mean, unit, lang)).replace("{1}", shown(here[key], unit, lang)) });
  }
  traits.sort((x, y) => Math.abs(y.off) - Math.abs(x.off));
  const items = (voice.vocabulary || "").split(" "), known = new Map();
  for (let i = 0; i + 1 < items.length; i += 2) known.set(items[i], Number(items[i + 1]));
  const unseen = voice.unseen || 0, usual = table.words, bag = new Map(), named = new Map(), plain = new Map();
  for (const [w] of ownWords(view, named, plain)) bag.set(w, (bag.get(w) || 0) + 1);
  for (const w of named.keys()) if (!plain.has(w)) bag.delete(w);
  const got = raw(rates(words, table.small), here, bag, size, voice.small, voice.traits, (w) => known.get(w) ?? (usual.has(w) ? unseen : 0.5 * unseen), table, where);
  const [middle, lowest] = voice.own, total = Math.max(0, (middle - got) / ((middle - lowest) * Math.max(1, size)));
  return { ok: true, words: words.length, total: round(total, 2), verdict: words.length < 90 ? "short" : total <= 1 ? "near" : total <= 1.8 ? "off" : "far", traits: traits.slice(0, limit), sites: sitesOf(view, voice) };
}

function sitesOf(view, voice, most = 60) {
  const es = voice.lang === "es", sites = [], never = new Set(voice.never || []), times = new Map();
  const add = (id, a, b, why) => { const [start, end] = view.back(a, b); sites.push({ id, start, end, quote: view.text.slice(start, end), why }); };
  for (const [word, a, b] of ownWords(view)) {
    if (never.has(word) && (times.get(word) || 0) < 4) { times.set(word, (times.get(word) || 0) + 1); add("never", a, b, es ? `Nunca escribe «${word}».` : `They never write “${word}”.`); }
  }
  const top = voice.sentences?.p99 || 0;
  if (top >= 12 && voice.words >= 3000) {
    for (const s of view.sentences) if (s.words > top * 1.15 && (view.told(s) || !view.speech.length)) add("longer", s.start, s.end, es ? `${s.words} palabras; ni una de cada cien suyas pasa de ${top}.` : `${s.words} words; not one in a hundred of theirs goes over ${top}.`);
  }
  if (voice.words >= 3000) {
    for (const [key, mark, name] of [["semicolon", ";", ["punto y coma", "semicolons"]], ["exclaim", "!", ["exclamaciones", "exclamation marks"]], ["ellipsis", "…", ["puntos suspensivos", "ellipses"]]]) {
      if ((voice.traits[key]?.mean ?? 1) >= 0.12) continue;
      let at = view.clean.indexOf(mark);
      for (let i = 0; at >= 0 && i < 6; i++, at = view.clean.indexOf(mark, at + 1)) add(key, at, at + 1, es ? `No usa ${name[0]}.` : `They do not use ${name[1]}.`);
    }
    const marks = Object.keys(voice.marks || {}).filter((m) => SMALL_NAMES.has(m));
    if (marks.length) {
      const block = view.blocks.find((x) => x.kind === "speech" && view.clean.slice(x.line, x.start).trim() && !marks.includes(view.clean.slice(x.line, x.start).trim().slice(0, 2)));
      if (block) add("mark", block.line, block.start, es ? `Abre los diálogos con «${marks[0]}».` : `They open dialogue with ${marks[0]}`);
    }
  }
  return sites.sort((x, y) => x.start - y.start || x.end - y.end).slice(0, most);
}

/** What `check` of prose.js calls with a voice: what its owner does too is not held against the text, and the places that leave the voice are added. */
export function against(text, voice, found) {
  const own = new Set((voice.favourites || []).map(([w]) => w)), es = voice.lang === "es";
  const out = found.filter((f) => !own.has(text.slice(f.start, f.end).toLowerCase()));
  for (const s of distance(text, voice).sites) {
    out.push({ id: `voice-${s.id}`, group: "voice", grade: s.id === "never" ? 0 : 1, weight: 0.8, start: s.start, end: s.end, why: s.why, hint: es ? "Dilo como lo diría quien firma." : "Say it the way the writer would." });
  }
  return out;
}
setVoiceHook(against);

// ------------------------------------------------------------------------------------------------------------------ asking for it
function habits(voice) {
  const es = voice.lang === "es", t = Object.fromEntries(Object.entries(voice.traits).map(([k, v]) => [k, v.mean])), usual = reference(voice.lang).traits[side(voice.genre)] || {}, lines = [];
  const apart = (k) => (usual[k] && k in t ? (t[k] - usual[k][0]) / Math.max(usual[k][1], TRAIT.get(k)[1]) : 0), show = (k) => shown(t[k], TRAIT.get(k)[2], voice.lang), say = (a, b) => { const line = es ? a : b; if (line) lines.push(line); }, s = voice.sentences || {};
  if ("sentence" in t) {
    say(`Frases de ${show("sentence")} palabras de media; lo normal, entre ${s.p10} y ${s.p90}.`, `Sentences of ${show("sentence")} words on average; usually between ${s.p10} and ${s.p90}.`);
    if ((t.short ?? 0) >= 0.18) say(`${show("short")} de las frases no pasan de cinco palabras, sueltas entre otras largas.`, `${show("short")} of the sentences have five words or fewer, loose among longer ones.`);
    else if ((t.short ?? 1) <= 0.05) say("Casi nunca una frase de cinco palabras o menos.", "Hardly ever a sentence of five words or fewer.");
  }
  if ("paragraph" in t && Math.abs(apart("paragraph")) >= 0.5) say(`Párrafos de unas ${show("paragraph")} palabras.`, `Paragraphs of about ${show("paragraph")} words.`);
  if ("semicolon" in t) {
    if (t.semicolon < 0.15) say("Sin punto y coma.", "No semicolons.");
    else if (apart("semicolon") >= 0.8) say(`Usa el punto y coma (${show("semicolon")} por cada mil palabras).`, `Uses semicolons (${show("semicolon")} per thousand words).`);
  }
  for (const [key, few, many] of [["exclaim", ["Sin exclamaciones.", "No exclamation marks."], ["Exclama a menudo.", "Exclaims often."]], ["ellipsis", ["Sin puntos suspensivos.", "No ellipses."], ["Deja frases en puntos suspensivos.", "Lets sentences trail off."]],
    ["aside", ["Sin incisos entre rayas ni paréntesis.", "No asides in dashes or brackets."], ["Mete incisos entre rayas o paréntesis.", "Puts asides in dashes or brackets."]], ["adverb", ["Casi sin adverbios en -mente.", "Hardly any adverbs in -ly."], ["No le molestan los adverbios en -mente.", "Does not mind adverbs in -ly."]],
    ["like", ["Casi sin comparaciones.", "Hardly any comparisons."], ["Compara mucho («como un…», «como si…»).", "Compares a lot (“like a…”, “as if…”)."]], ["smaller", ["", ""], ["Usa diminutivos.", ""]],
    ["inner", ["No dice lo que piensan o sienten: lo deja ver.", "Does not say what people think or feel: lets it be seen."], ["Entra en lo que piensan y sienten.", "Goes into what people think and feel."]]]) {
    if (!(key in t)) continue;
    const z = apart(key), low = ["exclaim", "ellipsis", "aside"].includes(key) ? t[key] < 0.25 : z <= -0.7;
    const line = low ? few : z >= 0.8 ? many : ["", ""];
    say(line[0], line[1]);
  }
  if ((t.dialogue ?? 0) >= 0.03) {
    const mark = { "—": ["raya", "a dash"], "«": ["comillas latinas", "guillemets"], "“": ["comillas", "quotation marks"], '"': ["comillas rectas", "straight quotation marks"], "-": ["guion", "a hyphen"], "‘": ["comillas simples", "single quotation marks"] }[Object.keys(voice.marks || {})[0]];
    if (mark) say(`Abre los diálogos con ${mark[0]}.`, `Opens dialogue with ${mark[1]}.`);
    if ("line" in t) say(`Réplicas de unas ${show("line")} palabras.`, `Lines of about ${show("line")} words.`);
    if ("tagged" in t) {
      if (t.tagged <= 0.35) say(`Casi nunca dice quién habla (${show("tagged")} de las réplicas).`, `Hardly ever says who speaks (${show("tagged")} of the lines).`);
      else if (t.tagged >= 0.7) say("Acota casi todas las réplicas.", "Tags nearly every line.");
      if ((t.said ?? 0) >= 0.6) say("Para acotar, «dijo».", "The tag is “said”.");
    }
  }
  if ((t.first ?? 0) >= 0.5) say("En primera persona.", "In the first person.");
  if ("present" in t) say(t.present >= 0.65 ? "En presente." : t.present <= 0.35 ? "En pasado." : "", t.present >= 0.65 ? "In the present tense." : t.present <= 0.35 ? "In the past tense." : "");
  const [form, hits] = Object.entries(voice.address || {})[0] || [];
  if (es && hits >= 5 && hits >= 0.7 * sum(Object.values(voice.address))) say({ "tú": "Tutea.", usted: "Habla de usted.", vos: "Vosea.", vosotros: "Usa «vosotros»." }[form], "");
  if (apart("links") >= 0.8) say("Empieza frases por «y», «pero» o «que».", "Starts sentences with “and” or “but”.");
  return lines;
}

function vices(lang) {
  const text = DATA.rules.filter((r) => ["empty-word", "connector", "stock-phrase", "announce"].includes(r.id)).flatMap((r) => r[lang].map((i) => i.p)).join(" ");
  return new Set(text.replace(/\\u[0-9A-F]{4}|A-Za-z/g, " ").match(new RegExp(`[${LETTER}]{4,}`, "gu")) || []);
}

/** What to tell a model that writes for this person: habits, words, words to avoid and passages of theirs; `about` picks the passages that look most like what is going to be written. */
export function brief(voice, { about = "", lang, examples = 4, max = 7000 } = {}) {
  const es = !String(lang || voice.lang).startsWith("en"), who = voice.name || (es ? "esta persona" : "this person");
  const lines = [es ? `Escribe con la voz de ${who}. Esto es lo que hace, medido en ${voice.words} palabras suyas:` : `Write in the voice of ${who}. This is what they do, measured in ${voice.words} of their words:`, ...habits(voice).map((h) => `- ${h}`)];
  const favourites = (voice.favourites || []).map(([w]) => w).slice(0, 24), watched = vices(voice.lang), all = voice.never || [], never = [...all.filter((w) => watched.has(w)), ...all.filter((w) => !watched.has(w))].slice(0, 30);
  if (favourites.length) lines.push(`${es ? "- Palabras suyas, si vienen a cuento: " : "- Words of theirs, where they fit: "}${favourites.join(", ")}.`);
  if (never.length) lines.push(`${es ? "- No escribe nunca: " : "- Never writes: "}${never.join(", ")}.`);
  const openings = (voice.openings || []).map(([k]) => k).slice(0, 6);
  if (openings.length) lines.push(`${es ? "- Le salen arranques como: " : "- Sentences tend to start like: "}${openings.map((o) => (es ? `«${o}…»` : `“${o}…”`)).join(", ")}.`);
  if (voice.greetings?.length) lines.push((es ? "- Saluda así: " : "- Greets like this: ") + voice.greetings.slice(0, 3).join(" / "));
  if (voice.farewells?.length) lines.push((es ? "- Se despide así: " : "- Signs off like this: ") + voice.farewells.slice(0, 3).join(" / "));
  if (voice.notes) lines.push(`- ${String(voice.notes).trim()}`);
  const closing = es ? "Fíjate en cómo suenan, no en lo que cuentan: no copies sus frases, sus nombres ni sus cosas." : "Look at how they sound, not at what they tell: do not copy their sentences, names or things.";
  let room = max - sum(lines.map((x) => x.length + 1)) - closing.length - 40;
  const chosen = pick(voice, about, examples).filter((x) => { if (x.text.length + 20 > room) return false; room -= x.text.length + 20; return true; });
  if (chosen.length) {
    lines.push("", es ? "Así escribe:" : "This is how they write:");
    for (const x of chosen) lines.push("", "<<<", x.text, ">>>");
    lines.push("", closing);
  }
  return { ok: true, text: lines.join("\n"), examples: chosen };
}

function pick(voice, about, many) {
  const items = voice.examples || [];
  if (!about || !items.length) {
    const kinds = {}, order = { dialogue: 0, scene: 1 };
    return items.filter((x) => (kinds[x.kind] || 0) < Math.ceil(many / 2) && (kinds[x.kind] = (kinds[x.kind] || 0) + 1)).slice(0, many).map((x, i) => [x, i]).sort(([x, i], [y, j]) => (order[x.kind] ?? 2) - (order[y.kind] ?? 2) || i - j).map(([x]) => x);
  }
  const wanted = new Set(wordsOf(about).filter((w) => w.length > 3)), asked = new Set(Object.values(KINDS).flatMap((k) => Object.entries(k).filter(([, names]) => [...wanted].some((w) => names.has(w))).map(([key]) => key)));
  const fits = (x) => { const words = new Set(wordsOf(x.text)); return (asked.has(x.kind) ? 2 : 0) + (x.place && asked.has(x.place) ? 2.5 : 0) + [...wanted].filter((w) => words.has(w)).length * 0.7; };
  return items.map((x, i) => [fits(x), i, x]).sort((p, q) => q[0] - p[0] || p[1] - q[1]).slice(0, many).map(([, , x]) => x);
}
