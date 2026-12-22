"""Which loose things look like one project, from what is already known about them: a name they share, what came from what and
the days they were touched. Plain counting, no model. :func:`groups` takes the rows of the things facet and gives at most a few
groups, best first: ``{"id", "title", "uris", "project"}`` (``project`` when they look like more of one that exists)."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter, defaultdict
from typing import Any, Iterable, Mapping, Sequence

from .matter_groups import phrases
from .own_things import LABELS, is_billed, issuers, names_nothing

#: What a person makes or keeps to work with. Movements, contacts, stock and dates are records: they never start a project.
WORKS = {"text", "document", "deck", "image", "audio", "video", "voice", "mesh", "print", "page", "link", "code", "design", "style",
         "character", "quote", "table", "recipe", "game"}
#: Apps whose tables are their own books.
BOOKS = {"ledger", "homehoard", "people"}
FEW, MANY, DAYS = 3, 40, 24
WHOLE = 150                          # the most that a kind of thing in a month («Exámenes de julio») can gather
_STOP = set("""para como este esta esto estos estas desde hasta sobre entre cada todo toda todos todas pero porque cuando donde quien cual
con sin por los las del una uno unos unas que mas muy hay fue son ser era sus nos les the and for with from into about your this that these
those what when where which who how more very was are his her our their hoja nota notas lista tabla foto fotos imagen imagenes video videos
documento documentos presentacion capitulo parte version copia nuevo nueva prueba final borrador informe resumen guion pagina archivo
fichero proyecto audio texto dibujo plano pieza note notes list table photo photos image images picture document documents deck chapter
part copy new test draft report summary page file project text untitled titulo enero febrero marzo abril mayo junio julio agosto septiembre
octubre noviembre diciembre january february march april june july august september october november december lunes martes miercoles jueves
viernes sabado domingo monday tuesday wednesday thursday friday saturday sunday madrid spain""".split())
_STOP |= LABELS
_WORD = re.compile(r"[^\W\d_][\w'’-]*", re.U)
#: What there are many of, and how a month of them is called.
_COUNTED = {"examen": ("Exámenes de {}", "es"), "ejercicio": ("Ejercicios de {}", "es"), "practica": ("Prácticas de {}", "es"), "apunte": ("Apuntes de {}", "es"),
            "clase": ("Clases de {}", "es"), "tema": ("Temas de {}", "es"), "acta": ("Actas de {}", "es"), "reunion": ("Reuniones de {}", "es"), "carta": ("Cartas de {}", "es"),
            "foto": ("Fotos de {}", "es"), "informe": ("Informes de {}", "es"), "receta": ("Recetas de {}", "es"), "trabajo": ("Trabajos de {}", "es"), "viaje": ("Viajes de {}", "es"),
            "exam": ("{} exams", "en"), "exercise": ("{} exercises", "en"), "lecture": ("{} lectures", "en"), "meeting": ("{} meetings", "en"), "letter": ("{} letters", "en"),
            "photo": ("{} photos", "en"), "report": ("{} reports", "en"), "recipe": ("{} recipes", "en"), "trip": ("{} trips", "en")}
_MONTHS = ("enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split(),
           "january february march april may june july august september october november december".split())
_WITH_ARTICLE = {"el", "la", "los", "las", "del", "al"}                    # «the» stands before anything: «the left hand», «the exact copy»
_ARTICLES = {"el", "la", "los", "las", "un", "una", "the", "a", "an"}


def fold(text: Any) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(text or "")) if not unicodedata.combining(c)).lower()


def stem(word: str) -> str:
    word = fold(word)
    return word[:-2] if len(word) > 6 and word.endswith("es") else word[:-1] if len(word) > 4 and word.endswith("s") else word


def names(title: str) -> dict[tuple[str, ...], str]:
    """The words of a title that can name a project, alone and in pairs, with how they were written."""
    words, out = [(m.group(0), stem(m.group(0))) for m in _WORD.finditer(title)], {}
    good = [len(w) >= 4 and s not in _STOP and fold(w) not in _STOP for w, s in words]
    for i, (word, root) in enumerate(words):
        if not good[i]:
            continue
        out.setdefault((root,), word)
        if i + 1 < len(words) and good[i + 1] and word[0].isupper() and words[i + 1][0][0].isupper():
            out[(root, words[i + 1][1])] = f"{word} {words[i + 1][0]}"
    return out


def month_of_them(title: str) -> dict[tuple[str, ...], str]:
    """«examen 15 julio modelo C resuelto» is one of the exams of July."""
    words = [fold(m.group(0)) for m in _WORD.finditer(title)]
    out: dict[tuple[str, ...], str] = {}
    for word in words:
        said = _COUNTED.get(word) or _COUNTED.get(stem(word)) or _COUNTED.get(word.removesuffix("es"))
        if said is None:
            continue
        for months, lang in zip(_MONTHS, ("es", "en")):
            month = next((m for m in words if m in months), None)
            if month and said[1] == lang:
                out[("#" + said[0], month)] = said[0].format(month if lang == "es" else month.capitalize())
    return out


def subject(title: str, root: str) -> bool:
    """Whether that word is what the title is about: it opens it, it has its article, or it is written as a name in the middle."""
    words = [m.group(0) for m in _WORD.finditer(title)]
    first = next((w for w in words if fold(w) not in _ARTICLES), "")
    return stem(first) == root or any(stem(w) == root and (w[:1].isupper() or fold(before) in _ARTICLES) for before, w in zip(words, words[1:]))


def called(titles: Sequence[str], root: str) -> str:
    """The longest run of words with that one that most of them share: «El puerto bajo la nieve» and not «Puerto»."""
    count: Counter = Counter()
    written: dict[str, Counter] = defaultdict(Counter)
    for title in titles:
        for key, raw in phrases(title).items():
            if root in {stem(w) for w in key.split()}:
                count[key] += 1
                written[key][raw] += 1
    good = [k for k, n in count.items() if n >= .5 * len(titles)]
    if not good:
        return ""
    best = max(sorted(good), key=lambda k: (sum(fold(w) not in _STOP and len(w) > 2 for w in k.split()), len(k)))
    return written[best].most_common(1)[0][0]


#: How a request to a drawing tool, or what the tool calls its result, begins.
_ORDERS = frozenset("background removed draw edit apply render preview sprite layer capa crop upscale upscaled resize resized dibuja recorta quita".split())


def _named(title: str) -> bool:
    """A title and not the sentence something was asked for with, or what a tool did to it («background removed: …»)."""
    first = _WORD.search(title)
    return len(title) <= 90 and first is not None and fold(first.group(0)) not in _ORDERS


def with_article(title: str, root: str, before: Iterable[str] = ()) -> bool:
    """The word said with its article, or after one of ``before`` («to», «in»…)."""
    words, small = [m.group(0) for m in _WORD.finditer(title)], _WITH_ARTICLE | set(before)
    return any(stem(w) == root and fold(b) in small for b, w in zip(words, words[1:]))


def key_of(project: str, words: Sequence[str]) -> str:
    return hashlib.sha1((project + "|" + " ".join(words)).encode("utf-8")).hexdigest()[:12]


def groups(rows: Iterable[Mapping[str, Any]], projects: Sequence[Mapping[str, Any]] = (), *, taken: Iterable[str] = (), refused: Iterable[str] = (),
           day_of: Any = None, limit: int = 3) -> list[dict[str, Any]]:
    """``rows``: loose and placed things alike (``uri, app, kind, type, title, made_from``). ``taken``: the addresses already in a
    project. ``refused``: ids the person said no to. ``day_of(row)`` gives the day number of a row."""
    taken, refused = set(taken), set(refused)
    loose = [r for r in rows if r["uri"] not in taken and r.get("type") in WORKS and r.get("app") not in BOOKS]
    billed = issuers(loose)
    loose = [r for r in loose if not is_billed(r, billed) and _named(str(r.get("title") or ""))][:4000]        # what a shop sent is kept, not worked on
    found: dict[tuple[str, ...], list[Mapping[str, Any]]] = defaultdict(list)
    written: dict[tuple[str, ...], Counter] = defaultdict(Counter)
    for row in loose:
        for words, text in names(str(row.get("title") or "")).items():
            found[words].append(row)
            written[words][text] += 1
    family = defaultdict(set)                                              # what came from what goes along
    by_uri = {r["uri"]: r for r in loose}
    for row in loose:
        source = row.get("made_from")
        source = source.get("uri") if isinstance(source, Mapping) else source
        if source in by_uri:
            family[source].add(row["uri"])
            family[row["uri"]].add(source)
    monthly: dict[tuple[str, ...], list[Mapping[str, Any]]] = defaultdict(list)
    for row in loose:
        for words, text in month_of_them(str(row.get("title") or "")).items():
            monthly[words].append(row)
            written[words][text] += 1
    known = {}
    for p in projects:
        for words in names(str(p.get("title") or "")):
            known.setdefault(words, p)
    ranked = []
    for words, rows_ in found.items():
        if words in known:                                                 # more of a project that exists
            whole = names(str(known[words].get("title") or ""))
            if len(words) == 1 and len(whole) > 1 and len({r["app"] for r in rows_}) < 2:      # one word of its name, in one app: a coincidence
                continue
            ranked.append((3.0 * len(rows_) + 5 * len(words), words, rows_, known[words]))
            continue
        if names_nothing(written[words].most_common(1)[0][0], billed) or sum(
                len(words) > 1 or subject(str(r.get("title") or ""), words[0]) for r in rows_) < .5 * len(rows_):      # «resuelto», a shop: they share it and it names nothing
            continue
        if len(words) == 1 and sum(with_article(str(r.get("title") or ""), words[0]) for r in rows_) < .25 * len(rows_):       # «Pablo», «Draw»: a word alone is the name of something when it has its article
            continue
        rows_ = _together(rows_, day_of)
        apps = {(r["app"], r["kind"]) for r in rows_}
        if len({re.sub(r"[\W\d_]+", " ", fold(r.get("title"))).strip() for r in rows_}) < FEW:      # «Factura 12», «Factura 13»: a series
            continue
        if not FEW <= len(rows_) <= MANY or len(rows_) > max(12, len(loose) * 0.2) or (len(apps) < 2 and len(rows_) < 4):
            continue
        ranked.append((len(rows_) * (1.8 if len(words) > 1 else 1.0) * (1 + 0.6 * (len(apps) - 1)), words, rows_, None))
    for words, rows_ in monthly.items():
        rows_ = _together(rows_, day_of)
        if FEW < len(rows_) <= WHOLE:
            ranked.append((len(rows_) * 1.8, words, rows_, None))
    ranked.sort(key=lambda r: (-r[0], r[1]))
    out, used = [], set()
    for _score, words, rows_, project in ranked:
        uris = [r["uri"] for r in rows_ if r["uri"] not in used]
        for uri in list(uris):
            uris += [u for u in family[uri] if u not in uris and u not in used]
        key = key_of(str(project["id"]) if project else "", words)
        if key in refused or len(uris) < (1 if project else FEW) or (project and len(uris) > MANY):
            continue
        used.update(uris)
        title = str(project["title"]) if project else written[words].most_common(1)[0][0]
        if not project and len(words) == 1:
            longer = called([str(r.get("title") or "") for r in rows_], words[0])
            title = longer if longer and not names_nothing(longer, billed) else title
            if fold(title.split()[0]) in LABELS:                             # «Draw the person shown»: what was asked for, not what it is
                continue
        out.append({"id": key, "title": title[:1].upper() + title[1:], "uris": uris, "project": project["id"] if project else None})
        if len(out) >= limit:
            break
    return out


def _together(rows: list[Mapping[str, Any]], day_of: Any) -> list[Mapping[str, Any]]:
    """The largest run of them touched within a few weeks."""
    if day_of is None or len(rows) < FEW:
        return rows
    dated = sorted(((day_of(r), i) for i, r in enumerate(rows)))
    best: list[tuple[Any, int]] = []
    start = 0
    for end in range(len(dated)):
        while dated[end][0] - dated[start][0] > DAYS:
            start += 1
        if end - start + 1 > len(best):
            best = dated[start:end + 1]
    return [rows[i] for i in sorted(i for _d, i in best)]


__all__ = ["groups", "names", "stem", "WORKS", "BOOKS"]
