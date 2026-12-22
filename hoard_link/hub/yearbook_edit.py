"""The editor of the yearbook: from what the apps remember to a book worth leafing through.

:func:`edit` is a pure function: the rows gathered by :mod:`yearbook_gather` and what the person decided go in, a book goes out
(chapters, stories, first and last versions, what stays open, an index). It counts nothing for the sake of counting:

* a **chapter** (a month; a week in a short span, a quarter in a long one) opens with what set it apart from the others: the
  month a novel grew most, a trip, a first time, fourteen recipes when three were usual. Then a handful of things, from
  different apps, each once. A month with nothing says so in a line, and several in a row share it;
* a **story** is what only shows when apps are put side by side: a subject that goes through several of them, a work that
  stops the month another thing arrives, one that comes back after a silence. Dates are set next to each other; no cause is
  claimed, because the data has none;
* **first and last** puts the first version of something beside the latest;
* **still open** lists what began and did not end, with where it stands.

Every row keeps the address of its thing.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import Any, Iterable, Optional

from .. import fam_materials as fm
from .. import fam_milestones as ms
from . import yearbook_words as w

MAX_STORIES = 4
MAX_ITEMS = 7
MAX_THREADS = 10
MAX_OPEN = 9
MAX_PAIRS = 3

BASE = {"finished": 1.0, "published": 1.0, "went": 1.05, "learned": .95, "resumed": .7, "arrived": .62, "started": .6, "made": .5, "played": .42,
        "read": .36, "dropped": .3}
#: How much of a unit makes a thread worth telling.
ENOUGH = {"palabra": 3000, "página": 40, "hora": 8, "minuto": 400, "día": 5, "impresión": 4, "foto": 12, "receta": 4, "plato": 4, "lectura": 6,
          "tarjeta": 50, "ejercicio": 30, "sesión": 5, "versión": 3, "cambio": 15}
_AUTO = re.compile(r"^(?:(?:img|dsc|dscn|pxl|vid|mvi|screenshot|captura|scan|image|imagen|photo|foto|file|document|documento)[\s_.-]*\(?[\d\s_.:-]*\)?(?:\.\w+)?"
                   r"|[0-9a-f]{8,}(?:-[0-9a-f]+)*|[\W\d_]+|(?:untitled|sin t[ií]tulo|nuevo|new|copy of|copia de|test|prueba)\b.*)$", re.I)
_STOP = frozenset("""a al algo ante antes como con contra cual cuando de del desde donde dos el ella ellas ellos en entre era es esa ese eso esta este esto
    fue ha hasta hay la las le les lo los mas me mi mis muy ni no nos o otra otro para pero por porque que quien se segun ser si sin sobre son su sus tal
    también tambien te tiene todo todos tras tres tu un una uno unos y ya the and for from with without into over under about your you how what when where why
    are was were has have not this that these those its his her their our new best more than all one two three part vol""".split())
#: Words so common in titles that sharing one means nothing.
_PLAIN = frozenset("""receta recipe capitulo chapter version pieza piece foto photo imagen image prueba test casa home nuevo nueva grande pequeno primera primero
    segunda segundo guia guide hacer mejor mejores easy facil notas notes lista list proyecto project curso course libro book parte final plan informe report
    modelo model soporte holder base caja tapa cover manual diario daily semana week enero febrero marzo abril mayo junio julio agosto septiembre octubre
    noviembre diciembre january february march april june july august september october november december lunes martes miercoles jueves viernes sabado domingo
    trabajo work personal general datos data grupo group archivo file documento document texto text tarea task cosas things hoard hoards app tarde noche""".split())
CLOTHS = ("#26382f", "#5a2a2c", "#25364a", "#4a3a26", "#3c3148", "#23413f", "#6a4a22", "#36363a")


def month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, 1)


def stem(word: str) -> str:
    """«faros» and «faro», «trenes» and «tren» are the same word here."""
    if len(word) > 5 and word.endswith("es") and word[-3] in "nrlzdj":
        return word[:-2]
    return word[:-1] if len(word) > 4 and word.endswith("s") else word


def words_of(text: Any) -> list[str]:
    return [stem(x) for x in re.findall(r"[^\W\d_]{4,}", fm._fold(text)) if x not in _STOP and x not in _PLAIN and stem(x) not in _PLAIN]


# ---------------------------------------------------------------------------------------------------------------------
# chapters
# ---------------------------------------------------------------------------------------------------------------------
def chapters_of(first: date, last: date, lang: str) -> list[dict[str, Any]]:
    """The span cut into weeks (a month or so), months (up to two years) or quarters."""
    days, out = (last - first).days + 1, []
    if days <= 45:
        at = first
        while at <= last:
            end = min(last, at + timedelta(days=6 - at.weekday()))
            out.append({"key": f"w-{at.isoformat()}", "first": at, "last": end, "name": w.sentence(w.span(at, end, lang)).rstrip(".") if at != end
                        else w.sentence(w.day(at, lang)).rstrip(".")})
            at = end + timedelta(days=1)
        return out
    step = 1 if days <= 740 else 3
    at = date(first.year, first.month if step == 1 else (first.month - 1) // 3 * 3 + 1, 1)
    several = first.year != last.year
    while at <= last:
        nxt = add_months(at, step)
        end = nxt - timedelta(days=1)
        if step == 1:
            name = w.month_name(at, lang)
        else:
            name = f"{w.month_name(at, lang)} {'a' if lang == 'es' else 'to'} {w.month_name(end, lang)}"
        name = name[0].upper() + name[1:]
        out.append({"key": month_key(at) if step == 1 else f"{at.year}-q{(at.month + 2) // 3}", "first": max(at, first), "last": min(end, last), "name": name,
                    "year": at.year if several and (not out or out[-1]["first"].year != at.year) else None})
        at = nxt
    return out


class Editor:
    def __init__(self, raw: dict[str, Any], decided: Optional[dict[str, Any]] = None, lang: str = "es"):
        decided = decided or {}
        self.raw, self.lang = raw, "en" if lang == "en" else "es"
        self.range = raw["range"]
        self.first, self.last = date.fromisoformat(self.range["from"]), date.fromisoformat(self.range["to"])
        self.kind = self.range.get("kind") or "dates"
        self.names = {a: v.get("name") or a for a, v in (raw.get("apps") or {}).items()}
        self.pictures = raw.get("pictures") or {}
        self.out = {str(x.get("key") if isinstance(x, dict) else x) for x in decided.get("out") or []}
        self.added = [str(u) for u in decided.get("added") or []]
        self.front = dict(decided.get("front") or {})
        self.texts = dict(decided.get("texts") or {})
        self.chapters = chapters_of(self.first, self.last, self.lang)
        self.whole = {"es": "del año", "en": "the year's"}[self.lang] if self.kind == "year" else {"es": "de estas páginas", "en": "those in these pages"}[self.lang]
        self.threads: list[dict[str, Any]] = []
        self.rows: list[dict[str, Any]] = []
        self.shown: dict[str, set[str]] = defaultdict(set)      # uri -> places
        self.alias: dict[str, str] = {}                         # what is told under the address of its twin
        self._prepare()

    # -- what there is -------------------------------------------------------------------------------------------------
    def t(self, es: str, en: str) -> str:
        return en if self.lang == "en" else es

    def chapter_of(self, d: date) -> Optional[str]:
        return next((c["key"] for c in self.chapters if c["first"] <= d <= c["last"]), None)

    def gone(self, uri: str, app: str = "") -> bool:
        return uri in self.out or f"app:{app}" in self.out

    def _prepare(self) -> None:
        for t in self.raw.get("threads") or []:
            if self.gone(t["uri"], t["app"]) or _AUTO.match(t["title"]):
                continue
            t = dict(t)
            t["started_day"], t["last_day"], t["ended_day"] = (ms.day_of(t.get(k)) for k in ("started", "last", "ended"))
            inside: dict[str, float] = {}
            for month, value in (t.get("months") or {}).items():
                y, m = map(int, month.split("-"))
                d = date(y, m, 1)
                key = self.chapter_of(max(d, self.first)) if month_key(d) >= month_key(self.first) and d <= self.last else None
                if key and len(self.chapters) and not key.startswith("w-"):
                    inside[key] = inside.get(key, 0) + value
            t["inside"], t["sum"] = inside, sum(inside.values()) or (t.get("months") or {}).get(month_key(self.first), 0)
            enough = ENOUGH.get((t.get("unit") or {"es": [""]})["es"][0], 4)
            t["imp"] = math.sqrt(max(1, len(inside))) * min(1.0, (t["sum"] or 0) / enough)
            t["enough"] = enough
            self.threads.append(t)
        gone_threads = {t["uri"] for t in self.raw.get("threads") or []} - {t["uri"] for t in self.threads}
        by_thread = {t["uri"]: t for t in self.threads}
        seen: set[tuple[str, str, str]] = set()
        rows = []
        for m in self.raw.get("milestones") or []:
            if self.gone(m["uri"], m["app"]) or (m.get("of") in gone_threads and m.get("of") in self.out) or _AUTO.match(m["title"]):
                continue
            rows.append(dict(m))
        told = {(m["uri"], m["what"]) for m in rows}
        for t in self.threads:                                        # a thread that began, ended or came back in these dates
            if t["started_day"] and self.first <= t["started_day"] <= self.last and (t["uri"], "started") not in told and t["imp"] >= .5:
                rows.append(self._from_thread(t, "started", t["started"]))
            if t["ended_day"] and self.first <= t["ended_day"] <= self.last and (t["uri"], "finished") not in told and t["state"] == "finished":
                rows.append({**self._from_thread(t, "finished", t["ended"]), "rank": 5 if t["imp"] >= 1.5 else 4})
        count: Counter[tuple[str, str, str]] = Counter()
        for m in rows:
            day = ms.day_of(m["at"])
            end = ms.day_of(m.get("until")) or day
            if day is None:
                continue
            m["day"], m["end"] = day, max(end or day, day)
            m["chapter"] = self.chapter_of(day) or self.chapter_of(m["end"])
            once = (m["uri"], m["what"], m["chapter"] or "")
            if m["chapter"] is None or once in seen:
                continue
            seen.add(once)
            m["thread"] = by_thread.get(m.get("of") or m["uri"])
            m["key"] = f"{m['uri']}|{m['what']}"
            count[(m["app"], m["what"], m["kind"])] += 1
            self.rows.append(m)
        self.count = count
        self.rows.sort(key=lambda m: (m["day"], m["uri"], m["what"]))
        self._bind()
        for m in self.rows:
            m["weight"] = self._weight(m)
        # The same title twice in a chapter (a model and its print, a chapter and its file) is told once.
        best: dict[tuple[str, str], dict[str, Any]] = {}

        def worth(m: dict[str, Any]) -> tuple[bool, float]:
            return bool(self.picture(m) or m.get("quote")), m["weight"]
        for m in self.rows:
            same = (m["chapter"], fm._fold(m["title"]))
            if same not in best or worth(m) > worth(best[same]):
                best[same] = m
        kept = [m for m in self.rows if best[(m["chapter"], fm._fold(m["title"]))] is m or m["uri"] in self.added]
        left = {m["uri"] for m in kept}
        self.alias = {m["uri"]: best[(m["chapter"], fm._fold(m["title"]))]["uri"] for m in self.rows if m["uri"] not in left}
        self.rows = kept
        self._bind()

    def _from_thread(self, t: dict[str, Any], what: str, at: Any) -> dict[str, Any]:
        return {"uri": t["uri"], "app": t["app"], "kind": t["kind"], "type": t["type"], "title": t["title"], "what": what, "at": at, "until": None, "of": t["uri"],
                "note": None, "quote": None, "rank": 4 if t["imp"] >= 1.2 else 3, "first": False, "picture": t.get("picture"), "about": t.get("about"), "derived": True}

    def _bind(self) -> None:
        """Which rows go together: joined by hand or by a conversion, or naming the same uncommon word in different apps."""
        by_uri: dict[str, list[int]] = defaultdict(list)
        for i, m in enumerate(self.rows):
            by_uri[m["uri"]].append(i)
        parent = {u: u for u in by_uri}

        def root(u: str) -> str:
            while parent[u] != u:
                u = parent[u]
            return u
        same = self.alias.get
        self.edges = [(a, b) for a, b in ((same(str(e[0]), str(e[0])), same(str(e[1]), str(e[1]))) for e in self.raw.get("edges") or []) if a in by_uri and b in by_uri and a != b]
        for a, b in self.edges:
            parent[root(a)] = root(b)
        chains: dict[str, list[str]] = defaultdict(list)
        for u in by_uri:
            chains[root(u)].append(u)
        self.chains = [c for c in chains.values() if 2 < len(c) <= 24]
        where: dict[str, set[str]] = defaultdict(set)
        for u, places in by_uri.items():
            m = self.rows[places[0]]
            for token in set(words_of(m["title"])):
                where[token].add(u)
        app_of = {u: self.rows[p[0]]["app"] for u, p in by_uri.items()}
        self.themes = {tok: us for tok, us in where.items() if 3 <= len(us) <= 16 and len({app_of[u] for u in us}) >= 2}
        self.by_uri = by_uri
        self.joined = {u for c in self.chains for u in c} | {u for us in self.themes.values() for u in us}

    def picture_key(self, row: dict[str, Any]) -> str:
        return f"{row['app']}|{row['picture']}" if row.get("picture") else row["uri"]

    def picture(self, row: dict[str, Any]) -> Optional[dict[str, Any]]:
        got = self.pictures.get(self.picture_key(row))
        return got if got and got.get("file") else None

    def _weight(self, m: dict[str, Any]) -> float:
        same = self.count[(m["app"], m["what"], m["kind"])]
        weight = BASE.get(m["what"], .4) * (.45 + .2 * m["rank"]) * (1 + 1 / math.sqrt(max(1, same))) / 1.6
        weight *= 1.5 if m.get("first") else 1
        weight += (.2 if self.picture(m) else 0) + (.12 if m.get("quote") else 0) + (.12 if m["uri"] in self.joined else 0)
        return weight + (5 if m["uri"] in self.added else 0)

    # -- a row, ready to be set ----------------------------------------------------------------------------------------
    def item(self, m: dict[str, Any], place: str, *, inside: Optional[date] = None, quote: bool = True) -> dict[str, Any]:
        self.shown[m["uri"]].add(place)
        note = (m.get("note") or {}).get(self.lang) or ""
        text = w.caption(m["what"], m["type"], m["day"], m["end"], self.lang, inside=inside, note=note)
        key = f"cap:{m['key']}"
        return {"uri": m["uri"], "app": m["app"], "app_name": self.names.get(m["app"], m["app"]), "title": m["title"], "type": m["type"], "kind": m["kind"],
                "caption": self.texts.get(key, text), "key": key, "at": m["day"].isoformat(), "quote": (m.get("quote") if quote else None), "picture": self.picture(m),
                "ask": self.picture_key(m), "what": m["what"]}

    def say(self, key: str, text: str) -> dict[str, Any]:
        return {"key": key, "text": str(self.texts.get(key, text))}

    @staticmethod
    def _refs(rows: Iterable[dict[str, Any]]) -> list[dict[str, str]]:
        """What a sentence names, so its title opens the thing."""
        return [{"title": m["title"].strip().rstrip("."), "uri": m["uri"]} for m in {m["uri"]: m for m in rows if m.get("uri") and m.get("title")}.values()]

    # -- what set a chapter apart -------------------------------------------------------------------------------------
    def _leads(self) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {c["key"]: [] for c in self.chapters}
        order = [c["key"] for c in self.chapters]
        for t in self.threads:
            live = [k for k in order if t["inside"].get(k)]
            for k in live:
                value, i = t["inside"][k], order.index(k)
                if value < t["enough"] / 4:
                    continue
                before = sum(t["inside"].get(p, 0) for p in order[max(0, i - 2):i]) if i >= 2 else 0
                part, best = value / t["sum"], value == max(t["inside"].values())
                score = t["imp"] * (part * 1.2 + (.35 if best else 0) + (.15 if before and value > before else 0))
                out[k].append({"kind": "peak", "about": t["uri"], "score": score, "thread": t,
                               "text": w.peak(t["title"], value, t["unit"], before, part, best and len(live) > 2, len(live), self.whole, self.lang)})
                last = next((p for p in reversed(order[:i]) if t["inside"].get(p)), None)
                if last is not None and i - order.index(last) >= 4:
                    gone = i - order.index(last) - 1
                    out[k].append({"kind": "back", "about": t["uri"], "score": .9 * max(1.0, t["imp"] * .7), "thread": t, "text": self._back(t, last, gone, value)})
        usual: dict[tuple[str, str, str], Counter[str]] = defaultdict(Counter)
        for m in self.rows:
            usual[(m["app"], m["what"], m["type"])][m["chapter"]] += 1
        for (app, what, type_), per in usual.items():
            if len(order) < 4 or what in ("went", "started", "finished"):
                continue
            unit = self._unit(type_, what)
            for k, n in per.items():
                rest = (sum(per.values()) - n) / (len(order) - 1)
                if unit and n >= 4 and n >= 2.2 * max(rest, .5):
                    out[k].append({"kind": "many", "about": f"{app}:{type_}", "score": .55 + min(.9, math.log2(n / max(rest, .5)) * .28),
                                   "rows": [m for m in self.rows if m["chapter"] == k and (m["app"], m["what"], m["type"]) == (app, what, type_)],
                                   "text": w.many(n, unit, rest, self.lang)})
        for m in self.rows:
            days, about = (m["end"] - m["day"]).days + 1, (m["thread"] or m)["uri"]
            c = next(c for c in self.chapters if c["key"] == m["chapter"])
            if m["what"] == "went":
                out[m["chapter"]].append({"kind": "trip", "about": m["uri"], "score": 1.25 + min(.5, days / 14), "row": m, "text": self._trip(m, days, c["first"])})
            elif m.get("first") or (m["rank"] >= 4 and not (m["what"] == "made" and m["type"].startswith("image"))) or m["what"] in ("finished", "published", "learned", "started"):
                out[m["chapter"]].append({"kind": "row", "about": about, "score": m["weight"] * (1.2 if m.get("first") or m["what"] == "finished" else .95), "row": m,
                                          "text": self._one(m, c["first"])})
        for k, uri in self.front.items():
            for lead in out.get(k, ()):
                if lead["about"] == uri or (lead.get("row") or {}).get("uri") == uri:
                    lead["score"] += 50
            if k in out and not any((x.get("row") or {}).get("uri") == uri for x in out[k]):
                m = next((m for m in self.rows if m["uri"] == uri and m["chapter"] == k), None)
                if m:
                    out[k].append({"kind": "row", "about": uri, "score": 50, "row": m, "text": self._one(m, m["day"])})
        return out

    @staticmethod
    def _unit(type_: str, what: str) -> Optional[dict[str, Any]]:
        name = {"recipe": "recipes", "mesh": "prints", "print": "prints", "image": "photos", "page": "links", "link": "links"}.get(type_.split("/")[0])
        return ms.unit_of(name) if name else None

    def _back(self, t: dict[str, Any], last: str, gone: int, value: float) -> str:
        month = next(c for c in self.chapters if c["key"] == last)["first"]
        return w.sentence(self.t(f"Volvió {w.quoted(t['title'], 'es')}, que no se tocaba desde {w.month_name(month, 'es')}: {w.amount(value, t['unit'], 'es')}",
                                 f"{w.quoted(t['title'], 'en')} came back, untouched since {w.month_name(month, 'en')}: {w.amount(value, t['unit'], 'en')}"))

    def _trip(self, m: dict[str, Any], days: int, inside: date) -> str:
        said = w.amount(days, {"es": ["día", "días"], "en": ["day", "days"]}, self.lang)
        when = w.span(m["day"], m["end"], self.lang, inside=inside)
        return w.sentence(f"{m['title'].rstrip('.')}, {when}" if days <= 1 else self.t(f"{said} de viaje: {m['title'].rstrip('.')}, {when}", f"{said} away: {m['title'].rstrip('.')}, {when}"))

    def _one(self, m: dict[str, Any], inside: date) -> str:
        text, on = w.clause(m, (m["end"] - m["day"]).days + 1, self.lang), w.on(m["day"], self.lang, inside=inside)
        noun = w.noun(m, self.lang).split(" ", 1)[-1]
        if m.get("first") and noun and m["what"] in ("made", "finished", "published", "went"):
            feminine = w.noun(m, "es").startswith("la ")
            return w.sentence(self.t(f"{'la primera' if feminine else 'el primer'} {noun}, {on}: {w.quoted(m['title'], 'es')}", f"the first {noun}, {on}: {w.quoted(m['title'], 'en')}"))
        t, tail = m["thread"], ""
        if m["what"] == "finished" and t and t["uri"] == m["uri"] and t["started_day"] and (m["day"] - t["started_day"]).days > 45:
            tail = self.t(f", que empezó {w.in_month(t['started_day'], 'es', ref=self.last)}", f", begun {w.in_month(t['started_day'], 'en', ref=self.last)}")
        return w.sentence(f"{on} {text}{tail}" if self.lang == "es" else f"{on}, {text}{tail}")

    def _choose(self) -> dict[str, list[dict[str, Any]]]:
        """One or two leads for each chapter, without telling the same thing month after month."""
        leads, chosen = self._leads(), {}
        order = [c["key"] for c in self.chapters]
        used: Counter[str] = Counter()

        def ranked(k: str) -> list[tuple[float, dict[str, Any]]]:
            i = order.index(k)
            near = [chosen[n][0] for n in order[max(0, i - 1):i] + order[i + 1:i + 2] if chosen.get(n)]
            return sorted(((x["score"] * .5 ** used[x["about"]] * (.85 if any(n["kind"] == x["kind"] for n in near) else 1)
                            * (.6 if any(n["about"] == x["about"] for n in near) else 1), x) for x in leads[k]), key=lambda p: -p[0])
        left = [k for k in order if leads[k]]
        while left:
            best = max(left, key=lambda k: ranked(k)[0][0])
            options = ranked(best)
            first = options[0][1]
            second = next((x for score, x in options[1:] if x["about"] != first["about"] and x["kind"] != first["kind"] and score >= .8), None)
            chosen[best] = [first, *([second] if second else [])]
            used[first["about"]] += 1
            left.remove(best)
        return chosen

    # -- stories ------------------------------------------------------------------------------------------------------
    def _subject_stories(self) -> list[dict[str, Any]]:
        out = []
        groups = [("chain", None, set(c)) for c in self.chains] + [("subject", token, set(us)) for token, us in self.themes.items()]
        for kind, token, uris in groups:
            rows = sorted((self.rows[i] for u in uris for i in self.by_uri[u]), key=lambda m: m["day"])
            apps = {m["app"] for m in rows}
            if len(apps) < 2 or len(uris) < 3 or (rows[-1]["day"] - rows[0]["day"]).days < 6:
                continue
            best = sorted({m["weight"] for m in rows}, reverse=True)[:4]
            score = len(apps) * .5 + min(6, len(uris)) * .16 + sum(best) / len(best) + (.7 if kind == "chain" else 0) + .1 * sum(1 for m in rows if self.picture(m))
            told = self._pick(rows, 5)
            out.append({"kind": kind, "score": score, "rows": told, "uris": {m["uri"] for m in rows}, "main": {m["uri"] for m in told}, "end": rows[-1]["day"],
                        "id": f"{kind}:{token or min(uris)}", "title": self._subject(token, rows), "text": self._tell(told)})
        return out

    def _subject(self, token: Optional[str], rows: list[dict[str, Any]]) -> str:
        if token:                                                     # as it is written most often
            forms = Counter(x for m in rows for x in re.findall(r"[^\W\d_]{4,}", m["title"]) if stem(fm._fold(x)) == token)
            many = [x for x in forms if fm._fold(x) != token]          # a common noun said in both numbers: the plural
            form = max(many or forms, key=lambda x: (forms[x], x[0].isupper()))
            return form[0].upper() + form[1:]
        ends = [m for m in rows if m["what"] in ("finished", "published")] or [m for m in rows if m["what"] in ("made", "learned")] or rows
        return max(ends, key=lambda m: (m["weight"], m["day"]))["title"]

    @staticmethod
    def _pick(rows: list[dict[str, Any]], most: int) -> list[dict[str, Any]]:
        """First, last and what weighs most between them, one row for each thing and as many apps as can be."""
        once: dict[str, dict[str, Any]] = {}
        for m in rows:
            same = fm._fold(m["title"])
            if same not in once or m["weight"] > once[same]["weight"]:
                once[same] = m
        rows = sorted(once.values(), key=lambda m: (m["day"], -m["weight"]))
        if len(rows) <= most:
            return rows
        kept, apps = [rows[0], rows[-1]], Counter((rows[0]["app"], rows[-1]["app"]))
        middle = rows[1:-1]
        while len(kept) < most and middle:
            nxt = max(middle, key=lambda m: m["weight"] * .55 ** apps[m["app"]])
            middle.remove(nxt)
            kept.append(nxt)
            apps[nxt["app"]] += 1
        return sorted(kept, key=lambda m: (m["day"], -m["weight"]))

    def _tell(self, rows: list[dict[str, Any]]) -> str:
        """The rows as running text, in the order of their dates."""
        lang, parts, at = self.lang, [], rows[0]["day"]
        head = rows[0]
        parts.append(self.t(f"Empezó con {w.named(head, 'es') if head['what'] != 'went' else 'un viaje, ' + w.quoted(head['title'], 'es')}, {w.on(head['day'], 'es')}",
                            f"It began with {w.named(head, 'en') if head['what'] != 'went' else 'a trip, ' + w.quoted(head['title'], 'en')}, {w.on(head['day'], 'en')}"))
        by_month: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
        for m in rows[1:]:
            by_month[(m["day"].year, m["day"].month)].append(m)
        for i, ((y, month), group) in enumerate(by_month.items()):
            said = w.listed([w.clause(m, (m["end"] - m["day"]).days + 1, lang) for m in group], lang)
            same = (at.year, at.month) == (y, month)
            when = self.t("Ese mismo mes", "That same month") if same else w.in_month(date(y, month, 1), lang, ref=at)
            if i == len(by_month) - 1 and i and not same:
                when = self.t("Y ", "And ") + when
            parts.append(f"{when} {said}" if lang == "es" else f"{when}, {said}")
            at = group[-1]["day"]
        return " ".join(w.sentence(p) for p in parts)

    def _relay_stories(self) -> list[dict[str, Any]]:
        """A work that stops when another thing arrives, and works that come back after a silence."""
        order = [c["key"] for c in self.chapters]
        if len(order) < 5 or order[0].startswith("w-"):
            return []
        arrivals = self._arrivals(order)
        out = []
        for t in self.threads:
            values = [t["inside"].get(k, 0) for k in order]
            if t["sum"] < t["enough"] * 2.5 or t["state"] == "finished" or sum(1 for v in values if v) < 3:
                continue
            found = None
            for i in range(2, len(order)):
                window = values[max(0, i - 3):i]
                before, after = sum(window) / len(window), sum(values[i:i + 3]) / len(values[i:i + 3])
                if before >= t["enough"] / 4 and values[i] <= before * .2 and after <= before * .2 and sum(values[:i]) >= t["sum"] * .5 and len(values[i:]) >= 2:
                    found = i
                    break
            if found is None:
                continue
            back = next((i for i in range(found + 2, len(order)) if values[i] >= t["enough"] / 5 and not any(values[found + 1:i - 1] or [0])
                         and values[i] > 2 * max(values[found:i] or [0])), None)
            # Whoever arrived the month it stopped, or the one before.
            other = max((a for a in arrivals if a["app"] != t["app"] and a["at"] in (found - 1, found) and a["uri"] != t["uri"]), key=lambda a: a["score"], default=None)
            if other is None and back is None:
                continue
            out.append(self._relay(t, values, found, back, other, order))
        return out

    def _arrivals(self, order: list[str]) -> list[dict[str, Any]]:
        """What began in the span and went on: threads, and whole apps whose first thing ever is here."""
        out = []
        for t in self.threads:
            live = [i for i, k in enumerate(order) if t["inside"].get(k)]
            if live and t["started_day"] and t["started_day"] >= self.first and len(live) >= 2:
                out.append({"app": t["app"], "uri": t["uri"], "at": live[0], "score": t["imp"], "row": next((m for m in self.rows if m["uri"] == t["uri"]), None),
                            "what": None, "title": t["title"], "thread": t})
        per_app: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for m in self.rows:
            per_app[m["app"]].append(m)
        for app, rows in per_app.items():
            first = next((m for m in rows if m.get("first")), None)
            if first is None or app not in w.ARRIVALS:
                continue
            at = order.index(first["chapter"])
            following = [m for m in rows if m["day"] >= first["day"]]
            if len(following) >= 4:
                out.append({"app": app, "uri": first["uri"], "at": at, "score": 1.2 + min(1.5, len(following) / 10), "row": first, "what": w.ARRIVALS[app],
                            "title": first["title"], "thread": None, "count": len(following)})
        return out

    def _relay(self, t: dict[str, Any], values: list[float], stop: int, back: Optional[int], other: Optional[dict[str, Any]], order: list[str]) -> dict[str, Any]:
        lang, chapter = self.lang, {c["key"]: c for c in self.chapters}
        live = [i for i in range(stop) if values[i]]
        until, unit = chapter[order[live[-1]]]["first"], t["unit"]
        total = w.amount(sum(values[:stop]), unit, lang)
        top = max(range(stop), key=lambda i: values[i])
        high = chapter[order[top]]["first"]
        most = w.number(values[top], lang)
        begun = w.month_name(chapter[order[live[0]]]["first"], lang)
        parts = [self.t(f"De {begun} a {w.month_name(until, 'es')}, {w.quoted(t['title'], 'es')} sumó {total}, {most} de ellas en {w.month_name(high, 'es')}" if w.is_feminine(unit) else
                        f"De {begun} a {w.month_name(until, 'es')}, {w.quoted(t['title'], 'es')} sumó {total}, {most} de ellos en {w.month_name(high, 'es')}",
                        f"From {begun} to {w.month_name(until, 'en')}, {w.quoted(t['title'], 'en')} grew by {total}, {most} of them in {w.month_name(high, 'en')}")]
        rows = [m for m in self.rows if m["thread"] is t and m["day"] < chapter[order[stop]]["first"]]
        told = sorted(sorted(rows, key=lambda m: -m["weight"])[:2], key=lambda m: m["day"])
        if other:
            row = other["row"]
            when = w.in_month(chapter[order[other["at"]]]["first"], lang, ref=self.last)
            if other["what"]:
                inside = chapter[order[other["at"]]]["first"]
                said = self.t(f"{when} llegó {other['what'][0]}, y {w.on(row['day'], 'es', inside=inside)} salió la primera pieza, {w.quoted(row['title'], 'es')}" if other["app"] == "vulcan" else
                              f"{when} empezó {other['what'][0]}, con {w.quoted(row['title'], 'es')}",
                              f"{when} {other['what'][1]} arrived, and {w.on(row['day'], 'en', inside=inside)} came the first piece, {w.quoted(row['title'], 'en')}" if other["app"] == "vulcan" else
                              f"{when} came {other['what'][1]}, with {w.quoted(row['title'], 'en')}")
            else:
                said = self.t(f"{when} empezó {w.quoted(other['title'], 'es')}", f"{when} {w.quoted(other['title'], 'en')} began")
            parts.append(said)
            theirs = [m for m in self.rows if m["app"] == other["app"] and m["day"] >= chapter[order[other["at"]]]["first"] and (not other["thread"] or m["thread"] is other["thread"])]
            told += [m for m in ([row] if row else []) if m] + sorted(sorted((m for m in theirs if m is not row), key=lambda m: -m["weight"])[:2], key=lambda m: m["day"])
        rest = sum(values[stop:back] if back is not None else values[stop:])
        span_end = chapter[order[(back if back is not None else len(order)) - 1]]["last"]
        since = w.month_name(chapter[order[stop]]["first"], lang)
        its = w.noun(t, lang) or w.quoted(t["title"], lang)
        its = self.t(its, its) if t["kind"] not in ("model",) else w.quoted(t["title"], lang)
        if rest:
            few = w.amount(rest, unit, lang)
            parts.append(self.t(f"Desde entonces y hasta {w.month_name(span_end, 'es')}, {its} sumó {few}", f"From then until {w.month_name(span_end, 'en')}, {its} grew by {few}"))
        else:
            parts.append(self.t(f"De {since} a {w.month_name(span_end, 'es')}, {its} se quedó como estaba", f"From {since} to {w.month_name(span_end, 'en')}, {its} stayed as it was"))
        if back is not None:
            when = w.in_month(chapter[order[back]]["first"], lang, ref=self.last)
            parts.append(self.t(f"{when} volvió: {w.amount(sum(values[back:]), unit, 'es')} más", f"{when} it came back: {w.amount(sum(values[back:]), unit, 'en')} more"))
            told += sorted((m for m in self.rows if m["thread"] is t and m["chapter"] in order[back:]), key=lambda m: -m["weight"])[:1]
        title = self.t(f"{t['title']} y {other['what'][0] if other['what'] else other['title']}", f"{t['title']} and {other['what'][1] if other['what'] else other['title']}") if other else t["title"]
        once = {fm._fold(m["title"]): m for m in told}
        # A whole way of doing things that arrives (the printer) says more than another project that begins.
        strength = (other["score"] * .8 + .7 if other["what"] else other["score"] * .4) if other else .2
        return {"kind": "relay" if other else "back", "id": f"relay:{t['uri']}", "score": t["imp"] * .6 + strength + (.4 if back is not None else 0),
                "rows": sorted(once.values(), key=lambda m: m["day"]), "uris": {t["uri"], *([other["uri"]] if other else [])}, "main": {t["uri"], *([other["uri"]] if other else [])},
                "end": chapter[order[back if back is not None else min(len(order) - 1, stop + 2)]]["last"], "title": title, "text": " ".join(w.sentence(p) for p in parts),
                "threads": [t["uri"], *([other["uri"]] if other and other["thread"] else [])]}

    def _long_stories(self) -> list[dict[str, Any]]:
        out = []
        for t in self.threads:
            begun, end = t["started_day"], t["ended_day"]
            if not begun or not end or t["state"] != "finished" or not self.first <= end <= self.last or (end - begun).days < 150 or t["imp"] < .8:
                continue
            months = round((end - begun).days / 30.4)
            live = len(t.get("months") or {})
            span_ = w.amount(months, {"es": ["mes", "meses"], "en": ["month", "months"]}, self.lang)
            total = t.get("total") or sum((t.get("months") or {}).values())
            text = self.t(f"Empezó {w.on(begun, 'es', year=True)} y se terminó {w.on(end, 'es', year=begun.year != end.year)}: {span_}"
                          + (f", {w.spelled(live, 'es')} de ellos con algo hecho" if 1 < live < months else "") + f". En total, {w.amount(total, t['unit'], 'es')}",
                          f"Begun {w.on(begun, 'en', year=True)} and finished {w.on(end, 'en', year=begun.year != end.year)}: {span_}"
                          + (f", {w.spelled(live, 'en')} of them with something done" if 1 < live < months else "") + f". In all, {w.amount(total, t['unit'], 'en')}")
            rows = self._pick([m for m in self.rows if m["thread"] is t], 4)
            if rows:
                out.append({"kind": "long", "id": f"long:{t['uri']}", "score": .9 + t["imp"] * .35 + min(.6, months / 24), "rows": rows, "uris": {t["uri"]} | {m["uri"] for m in rows},
                            "main": {t["uri"]}, "end": end, "title": t["title"], "text": w.sentence(text), "threads": [t["uri"]]})
        return out

    def _stories(self) -> list[dict[str, Any]]:
        if len(self.rows) < 6:
            return []
        found = [s for s in [*self._relay_stories(), *self._subject_stories(), *self._long_stories()] if f"story:{s['id']}" not in self.out]
        kept: list[dict[str, Any]] = []
        kinds: Counter[str] = Counter()
        while found and len(kept) < MAX_STORIES:
            best = max(found, key=lambda s: s["score"] * .78 ** kinds[s["kind"]])
            found.remove(best)
            if best["score"] < 1.5 or any(len(best["uris"] & k["uris"]) > .34 * min(len(best["uris"]), len(k["uris"])) or best["main"] & k["main"] and best["kind"] == k["kind"] for k in kept):
                continue
            kept.append(best)
            kinds[best["kind"]] += 1
        out = []
        for s in sorted(kept, key=lambda s: s["end"]):
            place = f"story:{s['id']}"
            title = s["title"].strip()
            named = [*s["rows"], *(t for t in self.threads if t["uri"] in (s.get("threads") or []))]
            out.append({"id": s["id"], "kind": s["kind"], "title": self.say(f"{place}:title", title[0].upper() + title[1:]), "text": {**self.say(f"{place}:text", s["text"]), "refs": self._refs(named)},
                        "items": [self.item(m, place) for m in s["rows"]], "after": self.chapter_of(min(s["end"], self.last)) or self.chapters[-1]["key"],
                        "ribbon": [self._ribbon_row(t) for t in self.threads if t["uri"] in (s.get("threads") or [])]})
        return out

    # -- the rest of the book -------------------------------------------------------------------------------------------
    def _ribbon_row(self, t: dict[str, Any]) -> dict[str, Any]:
        top = max(t["inside"].values(), default=0) or 1
        return {"uri": t["uri"], "title": t["title"], "app": t["app"], "app_name": self.names.get(t["app"], t["app"]), "type": t["type"], "state": t["state"],
                "values": [round(math.sqrt(t["inside"].get(c["key"], 0) / top), 3) for c in self.chapters],
                "said": [w.amount(t["inside"][c["key"]], t["unit"], self.lang) if t["inside"].get(c["key"]) else "" for c in self.chapters],
                "before": bool(t["started_day"] and t["started_day"] < self.first), "ended": self.chapter_of(t["ended_day"]) if t["ended_day"] else None}

    def _ribbons(self) -> list[dict[str, Any]]:
        """What went on: the threads, and the habits (things of one kind made in several months) of apps that have none."""
        if len(self.chapters) < 4 or self.chapters[0]["key"].startswith("w-"):
            return []
        rows = [t for t in sorted(self.threads, key=lambda t: -t["imp"]) if len(t["inside"]) >= 2][:MAX_THREADS]
        out = [self._ribbon_row(t) for t in rows]
        threaded = {t["app"] for t in rows}
        per: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
        for m in self.rows:
            if m["app"] not in threaded and m["what"] in ("made", "read", "finished", "played"):
                per[(m["app"], m["type"])][m["chapter"]] += 1
        for (app, type_), months in sorted(per.items(), key=lambda p: -sum(p[1].values())):
            head, unit = w.HEADS.get(type_.split("/")[0]), self._unit(type_, "")
            if not head or not unit or len(months) < 3 or sum(months.values()) < 6 or len(out) >= MAX_THREADS:
                continue
            top = max(months.values())
            out.append({"uri": None, "title": head[self.lang == "en"], "app": app, "app_name": self.names.get(app, app), "type": type_, "state": "open",
                        "values": [round(math.sqrt(months.get(c["key"], 0) / top), 3) for c in self.chapters],
                        "said": [w.amount(months[c["key"]], unit, self.lang) if months.get(c["key"]) else "" for c in self.chapters], "before": False, "ended": None})
        # In the order they appear, so the eye goes down the page as the year goes on.
        return sorted(out, key=lambda r: (not r["before"], next((i for i, v in enumerate(r["values"]) if v), 99)))

    def _pairs(self) -> list[dict[str, Any]]:
        out = []
        for t in self.threads:
            a, b = t.get("first"), t.get("latest")
            if not a or not b or f"pair:{t['uri']}" in self.out:
                continue
            first, last = ms.day_of(a["at"]), ms.day_of(b["at"])
            text = bool(a.get("text") and b.get("text"))
            seen = {k: self.pictures.get(f"{t['app']}|{v['picture']}") if v.get("picture") else None for k, v in (("a", a), ("b", b))}
            shown = all((seen[k] or {}).get("file") for k in seen)
            if last and (last - self.last).days > 31:                     # the latest one belongs to another book: this is April's, and it is from December
                continue
            if not first or not last or (last - first).days < 10 or not (shown or text) or (text and not shown and fm._fold(a["text"]) == fm._fold(b["text"])):
                continue

            def side(v: dict[str, Any], d: date, k: str) -> dict[str, Any]:
                return {"at": d.isoformat(), "when": w.sentence(w.day(d, self.lang, year=True)).rstrip("."), "text": None if shown else v["text"], "picture": seen[k] if shown else None,
                        "ask": f"{t['app']}|{v['picture']}" if v.get("picture") else None, "uri": v.get("uri") or t["uri"]}
            out.append(((last - first).days / 90 + t["imp"] + (.5 if shown else 0), {
                "uri": t["uri"], "app": t["app"], "app_name": self.names.get(t["app"], t["app"]), "type": t["type"], "title": t["title"], "first": side(a, first, "a"), "last": side(b, last, "b"),
                "between": w.sentence(self._between(t)) if (t.get("unit") or {}).get("es", [""])[0] == "versión" and t["sum"] > 2 else ""}))
        kept = [p for _score, p in sorted(out, key=lambda p: -p[0])[:MAX_PAIRS]]
        for p in kept:
            self.shown[p["uri"]].add("pairs")
        return kept

    def _between(self, t: dict[str, Any]) -> str:
        n = int(sum((t.get("months") or {}).values())) - 2
        return self.t(f"Entre una y otra hubo {w.amount(n, t['unit'], 'es')}", f"There {'was' if n == 1 else 'were'} {w.amount(n, t['unit'], 'en')} in between") if n > 0 else ""

    def _open(self) -> list[dict[str, Any]]:
        ended = {m["uri"] for m in self.rows if m["what"] in ("finished", "published", "learned")}
        rows: list[tuple[Any, dict[str, Any]]] = []
        for t in self.threads:
            if t["state"] == "finished" or t["uri"] in ended or not t["started_day"] or t["started_day"] > self.last or f"open:{t['uri']}" in self.out:
                continue
            rows.append(((t["started_day"] < self.first, t["last_day"] or self.last), {"uri": t["uri"], "row": t, "began": t["started_day"], "last": t["last_day"],
                                                                                    "where": (t.get("where") or {}).get(self.lang) or ""}))
        known = {r["uri"] for _k, r in rows} | {t["uri"] for t in self.threads}
        for m in self.rows:
            if m["what"] in ("started", "dropped") and m["uri"] not in ended | known and f"open:{m['uri']}" not in self.out:
                known.add(m["uri"])
                rows.append(((False, m["day"]), {"uri": m["uri"], "row": m, "began": m["day"] if m["what"] == "started" else None, "last": m["day"] if m["what"] == "dropped" else None,
                                                 "where": (m.get("note") or {}).get(self.lang) or ""}))
        out = []
        for _key, r in sorted(rows, key=lambda p: p[0])[:MAX_OPEN]:
            began, last, row = r["began"], r["last"], r["row"]
            parts = [self.t(f"Empezó {w.on(began, 'es', year=began.year != self.last.year)}", f"Begun {w.on(began, 'en', year=began.year != self.last.year)}")] if began else []
            parts += [r["where"]] if r["where"] else []
            if last and last != began:
                parts.append(self.t(f"Lo último es {w.on(last, 'es', year=last.year != self.last.year).replace('el ', 'del ', 1)}", f"Last touched {w.on(last, 'en', year=last.year != self.last.year)}"))
            key = f"open:{r['uri']}"
            self.shown[r["uri"]].add("open")
            out.append({"uri": r["uri"], "app": row["app"], "app_name": self.names.get(row["app"], row["app"]), "title": row["title"], "type": row["type"], "key": key,
                        "text": self.texts.get(key, " ".join(w.sentence(p) for p in parts)), "picture": self.picture(row), "ask": self.picture_key(row)})
        return out

    def _chapters(self, stories: list[dict[str, Any]]) -> list[dict[str, Any]]:
        chosen, out = self._choose(), []
        in_story = {i["uri"]: s["id"] for s in stories for i in s["items"]}
        told: set[str] = set()
        for c in self.chapters:
            rows = [m for m in self.rows if m["chapter"] == c["key"]]
            leads = chosen.get(c["key"]) or []
            place = f"chapter:{c['key']}"
            hero = self._hero(c, leads, rows, in_story)
            taken = {hero["uri"]} if hero else set()
            pool = [m for m in rows if m["uri"] not in taken and (m["uri"] not in told or m["what"] in ("finished", "published", "learned", "resumed") or m["uri"] in self.added)]
            items, apps = [], Counter([hero["app"]] if hero else [])
            subjects = Counter([(hero["thread"] or hero)["uri"]] if hero else [])
            only = len({m["app"] for m in rows}) <= 2
            while pool and len(items) < MAX_ITEMS:
                best = max(pool, key=lambda m: m["weight"] * (.8 if only else .62) ** apps[m["app"]] * .75 ** subjects[(m["thread"] or m)["uri"]] * (.7 if m["uri"] in in_story else 1))
                value = best["weight"] * (.8 if only else .62) ** apps[best["app"]]
                if value < .2 and len(items) >= 3:
                    break
                pool = [m for m in pool if m["uri"] != best["uri"]]
                items.append(best)
                apps[best["app"]] += 1
                subjects[(best["thread"] or best)["uri"]] += 1
            items.sort(key=lambda m: m["day"])
            told |= taken | {m["uri"] for m in items}
            also: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for m in sorted(pool, key=lambda m: -m["weight"]):
                head = w.HEADS.get(m["type"].split("/")[0])
                if head and m["uri"] not in told and len(also[head[self.lang == "en"]]) < 8 and all(m["uri"] != x["uri"] for x in also[head[self.lang == "en"]]):
                    also[head[self.lang == "en"]].append(m)
            first = {"key": c["key"], "name": c["name"], "year": c.get("year"), "first": c["first"].isoformat(), "last": c["last"].isoformat()}
            text = " ".join(x["text"] for x in leads)
            spoken = [x.get("row") or x.get("thread") or {} for x in leads]
            # What the opening already says in full is not said again below.
            items = [m for m in items if m["picture"] or m.get("quote") or m.get("note") or self.picture(m) or all(m["uri"] != s.get("uri") or s.get("what") != m["what"] for s in spoken)]
            row = {**first, "lead": {**self.say(f"{place}:lead", text), "refs": self._refs(spoken)}, "about": leads[0]["about"] if leads else None,
                   "hero": self.item(hero, place, inside=c["first"]) if hero else None, "items": [], "also": [], "more": len(pool)}
            for s in spoken:
                if s.get("uri"):
                    self.shown[s["uri"]].add(place)
            for m in items:
                shown = self.item(m, place, inside=c["first"])
                if m["uri"] in in_story:                                       # once in full, and here where to find it
                    shown.update(story=in_story[m["uri"]], picture=None, quote=None, ask=None)
                row["items"].append(shown)
            for head, ms_ in list(also.items())[:4]:
                row["also"].append({"head": head, "rows": [{"uri": m["uri"], "title": m["title"], "app": m["app"]} for m in ms_]})
                for m in ms_:
                    self.shown[m["uri"]].add(place)
            row["empty"] = not rows and not leads
            out.append(row)
        return self._quiet(out)

    def _hero(self, c: dict[str, Any], leads: list[dict[str, Any]], rows: list[dict[str, Any]], in_story: dict[str, str]) -> Optional[dict[str, Any]]:
        """What is shown large: the thing the opening speaks of, if it has something to show; else the best picture or passage."""
        front = self.front.get(c["key"])
        if front:
            named = next((m for m in rows if m["uri"] == front), None)
            if named:
                return named
        def worth(m: dict[str, Any]) -> float:                # a picture that is told in a story is seen there
            return m["weight"] + (.3 if self.picture(m) else 0) - (.8 if m["uri"] in in_story else 0)
        for lead in leads:
            options = [lead["row"]] if lead.get("row") else lead.get("rows") or [m for m in rows if m["thread"] is lead.get("thread")]
            options = [m for m in options if self.picture(m) or m.get("quote")]
            if options:
                return max(options, key=worth)
        return max((m for m in rows if self.picture(m) or m.get("quote")), key=worth, default=None)

    def _quiet(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Chapters with nothing, joined when they follow each other: one line."""
        out: list[dict[str, Any]] = []
        for r in rows:
            if r["empty"] and out and out[-1]["empty"]:
                out[-1]["until"] = r
            else:
                out.append(r)
        for r in out:
            if r["empty"]:
                last = r.pop("until", None)
                a, b = r["name"], last["name"] if last else ""
                low = (lambda s: s[0].lower() + s[1:]) if self.lang == "es" else (lambda s: s)
                if last:
                    r["name"], r["last"] = f"{a} {self.t('a', 'to')} {low(b)}", last["last"]
                if r["key"].startswith("w-"):
                    text = self.t("No hay nada guardado", "Nothing was kept")
                else:
                    text = self.t(f"De {low(a)} a {low(b)} no hay nada guardado" if last else f"De {low(a)} no hay nada guardado", f"Nothing was kept from {a} to {b}" if last else f"Nothing was kept from {a}")
                r["lead"] = self.say(f"chapter:{r['key']}:lead", w.sentence(text))
        return out

    def _cover(self, chapters: list[dict[str, Any]]) -> dict[str, Any]:
        best = max((m for m in self.rows if self.picture(m)), key=lambda m: m["weight"] + (.25 if 1.1 < self._ratio(m) < 1.9 else 0) + (.7 if m["type"].startswith("image") else 0) + (3 if m["uri"] == self.front.get("cover") else 0), default=None)
        label = self.range.get("label") or {}
        title = label.get(self.lang) or label.get("es") or f"{self.first.isoformat()} – {self.last.isoformat()}"
        dates = "" if self.kind in ("year", "month") else self.t(f"{w.day(self.first, 'es', year=True)} a {w.day(self.last, 'es', year=True)}", f"{w.day(self.first, 'en', year=True)} to {w.day(self.last, 'en', year=True)}")
        cloth = CLOTHS[int(hashlib.sha1(f"{self.range['from']}{self.range['to']}{title}".encode()).hexdigest(), 16) % len(CLOTHS)]
        return {"title": self.say("cover:title", title), "dates": self.say("cover:dates", dates), "cloth": self.texts.get("cover:cloth", cloth), "cloths": list(CLOTHS),
                "picture": self.picture(best) if best else None, "uri": best["uri"] if best else None, "ask": self.picture_key(best) if best else None}

    def _ratio(self, m: dict[str, Any]) -> float:
        p = self.picture(m) or {}
        return (p.get("w") or 1) / (p.get("h") or 1)

    def _colophon(self) -> dict[str, str]:
        used = {m["app"] for m in self.rows} | {t["app"] for t in self.threads}
        names = w.listed(sorted((self.names.get(a, a) for a in used), key=str.casefold), self.lang)
        made = ms.day_of(self.raw.get("made")) or self.last
        away = [x for x in ms.ABOUT if x not in (self.raw.get("about") or [])]
        word = {"money": ("el dinero", "money"), "health": ("la salud", "health"), "mail": ("el correo", "mail")}
        kept_out = w.listed([word[x][self.lang == "en"] for x in away], self.lang)
        one = len(used) == 1
        parts = [self.t(f"Hecho {w.on(made, 'es', year=True)}" + (f" con lo que {'guarda' if one else 'guardan'} {names}" if names else ""),
                        f"Made {w.on(made, 'en', year=True)}" + (f" from what {names} {'keeps' if one else 'keep'}" if names else ""))]
        if kept_out:
            parts.append(self.t(f"{kept_out} no {'están' if len(away) > 1 else 'está'}", f"{kept_out} {'are' if len(away) > 1 else 'is'} not here"))
        parts.append(self.t("Nada ha salido de este equipo", "Nothing left this computer"))
        return self.say("colophon", " ".join(w.sentence(p) for p in parts))

    def _index(self) -> list[dict[str, Any]]:
        rows: dict[str, dict[str, Any]] = {}
        for m in [*self.threads, *self.rows]:
            if self.shown.get(m["uri"]):
                rows.setdefault(m["uri"], {"uri": m["uri"], "title": m["title"], "app": m["app"], "app_name": self.names.get(m["app"], m["app"]), "type": m["type"],
                                           "places": sorted(self.shown[m["uri"]])})
        return sorted(rows.values(), key=lambda r: re.sub(r"^\W+|^(?:el|la|los|las|un|una|the|a|an)\s+", "", fm._fold(r["title"])))

    def book(self) -> dict[str, Any]:
        stories = self._stories()
        chapters = self._chapters(stories)
        pairs, open_ = self._pairs(), self._open()
        ribbons = self._ribbons()
        for r in ribbons:
            if r["uri"]:
                self.shown[r["uri"]].add("ribbon")
        labels = [{"key": c["key"], "short": (c["name"][:3].lower() if self.lang == "es" else c["name"][:3]) if re.fullmatch(r"\d{4}-\d{2}", c["key"]) else c["name"].split(" ")[0][:3].lower(),
                   "name": c["name"], "year": c["first"].year} for c in self.chapters]
        return {"lang": self.lang, "range": self.range, "cover": self._cover(chapters), "columns": labels, "ribbon": ribbons, "chapters": chapters, "stories": stories, "pairs": pairs,
                "open": open_, "index": self._index(), "colophon": self._colophon(), "things": len({m["uri"] for m in self.rows})}

    def more(self, key: str) -> list[dict[str, Any]]:
        """The rest of a chapter: what the editor left out, for the person to bring in."""
        place = f"chapter:{key}"
        self.book()
        rows, seen = [], set()
        for m in sorted((m for m in self.rows if m["chapter"] == key), key=lambda m: -m["weight"]):
            if place in self.shown[m["uri"]] and any(m["uri"] == x for x in self._large(key)) or m["uri"] in seen:
                continue
            seen.add(m["uri"])
            rows.append(m)
        inside = next((c["first"] for c in self.chapters if c["key"] == key), None)
        return [self.item(m, "more", inside=inside, quote=False) for m in rows[:80]]

    def _large(self, key: str) -> Iterable[str]:
        row = next((c for c in self._chapters([]) if c["key"] == key), None) or {}
        return [i["uri"] for i in [row.get("hero") or {}, *(row.get("items") or [])] if i.get("uri")]


def edit(raw: dict[str, Any], decided: Optional[dict[str, Any]] = None, lang: str = "es") -> dict[str, Any]:
    return Editor(raw, decided, lang).book()


__all__ = ["Editor", "edit", "chapters_of"]
