"""The words of the yearbook (:mod:`yearbook_edit`), in Spanish and in English.

Plain captions, as under the photographs of an album: what happened, when, and one detail. No congratulations, no records,
no figures for their own sake, and nothing the data does not say. Every function takes ``lang`` (``es`` or ``en``) last.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Iterable, Optional

MONTHS = {
    "es": ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"),
    "en": ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"),
}
_NUMBERS = {
    "es": ("cero", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve", "diez", "once", "doce", "trece", "catorce", "quince",
           "dieciséis", "diecisiete", "dieciocho", "diecinueve", "veinte"),
    "en": ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen",
           "sixteen", "seventeen", "eighteen", "nineteen", "twenty"),
}
#: Nouns of feminine gender among the units, for «una receta», «veintiuna fotos».
_FEMININE = {"palabra", "página", "hora", "impresión", "foto", "receta", "lectura", "tarjeta", "sesión", "versión", "cosa", "pieza"}

#: What a thing is called inside a sentence: ``type: (Spanish with article, English)``.
NOUNS: dict[str, tuple[str, str]] = {
    "text": ("el texto", "the text"), "quote": ("el pasaje", "the passage"), "document": ("el documento", "the document"), "deck": ("la presentación", "the presentation"),
    "table": ("la tabla", "the table"), "image": ("la foto", "the photo"), "audio": ("la grabación", "the recording"), "video": ("el vídeo", "the video"),
    "voice": ("la voz", "the voice"), "mesh": ("la pieza", "the piece"), "print": ("la pieza", "the piece"), "page": ("el artículo", "the article"),
    "link": ("el enlace", "the link"), "code": ("el proyecto", "the project"), "design": ("el diseño", "the design"), "character": ("el personaje", "the character"),
    "place": ("el lugar", "the place"), "task": ("la tarea", "the task"), "deadline": ("la cita", "the date"), "product": ("el paquete", "the parcel"),
    "item": ("el objeto", "the object"), "recipe": ("la receta", "the recipe"), "game": ("el juego", "the game"), "card": ("el curso", "the course"),
    "model": ("el modelo", "the model"),
}
#: The same by what the app calls it, when the type says too little.
KIND_NOUNS: dict[str, tuple[str, str]] = {
    "book": ("el libro", "the book"), "novel": ("la novela", "the novel"), "chapter": ("el capítulo", "the chapter"), "trip": ("el viaje", "the trip"),
    "course": ("el curso", "the course"), "subject": ("la asignatura", "the subject"), "exam": ("el examen", "the exam"), "repo": ("el proyecto", "the project"),
    "article": ("el artículo", "the article"), "collection": ("la colección", "the collection"), "session": ("la sesión", "the session"),
    "character": ("el personaje", "the character"), "place": ("el lugar", "the place"), "note": ("la nota", "the note"), "print": ("la pieza", "the piece"),
    "photo": ("la foto", "the photo"), "album": ("el álbum", "the album"), "menu": ("el menú", "the menu"),
}
#: What an app brought into the year, when what matters is that it began: ``app: (Spanish, English)``.
ARRIVALS: dict[str, tuple[str, str]] = {
    "vulcan": ("la impresora", "the printer"), "writer": ("la escritura", "the writing"), "gamerhoard": ("los juegos", "the games"), "cookhoard": ("la cocina", "the kitchen"),
    "cook": ("la cocina", "the kitchen"), "hypatia": ("el estudio", "the studying"), "daguerre": ("la fotografía", "the photographs"), "repos": ("el código", "the code"),
    "links": ("las lecturas", "the reading"), "nikias": ("los pinceles", "the brushes"), "seurat": ("los vóxeles", "the voxels"),
}


def number(n: Any, lang: str) -> str:
    """«21.450» in Spanish, «21,450» in English; whole numbers unless small."""
    value = float(n or 0)
    if value % 1 and value < 10:
        text = f"{value:.1f}"
        return text.replace(".", ",") if lang == "es" else text
    text = f"{round(value):,}"
    return text.replace(",", ".") if lang == "es" else text


def spelled(n: int, lang: str, feminine: bool = False) -> str:
    """Small numbers in words, as in running text."""
    if not 0 <= n <= 20:
        return number(n, lang)
    if n == 1:
        return "one" if lang == "en" else "una" if feminine else "un"
    return _NUMBERS[lang][n]


def amount(n: Any, unit: dict[str, Any], lang: str) -> str:
    """«21.450 palabras», «catorce recetas», «una hora»."""
    one, many = (list(unit.get(lang) or ["", ""]) + [""])[:2]
    value = float(n or 0)
    whole = round(value) if value >= 10 or not value % 1 else 0
    feminine = one in _FEMININE
    text = spelled(whole, lang, feminine) if 1 <= whole <= 20 and value % 1 < .05 else number(value, lang)
    return f"{text} {one if whole == 1 else many}"


def is_feminine(unit: dict[str, Any]) -> bool:
    return unit["es"][0] in _FEMININE


def sentence(text: str) -> str:
    text = " ".join(text.split())
    if not text:
        return ""
    i = next((i for i, c in enumerate(text) if c.isalnum()), 0)
    text = text[:i] + text[i].upper() + text[i + 1:]
    return text if text[-1] in ".!?…" or text[-2:] in (".»", "?»", "!»", "…»", ".”", "?”", "!”") else text + "."


def quoted(title: str, lang: str) -> str:
    title = title.strip().rstrip(".")
    return f"«{title}»" if lang == "es" else f"“{title}”"


def listed(parts: Iterable[str], lang: str) -> str:
    parts = [p for p in parts if p]
    if len(parts) < 2:
        return "".join(parts)
    last = parts[-1]
    if lang == "en":
        return ", ".join(parts[:-1]) + (", and " if len(parts) > 2 else " and ") + last
    first = last.lstrip("«").lower()
    joint = " e " if first.startswith(("i", "hi")) and not first.startswith(("hie", "hia", "ia", "ie", "io")) else " y "
    return ", ".join(parts[:-1]) + joint + last


# ---------------------------------------------------------------------------------------------------------------------
# dates
# ---------------------------------------------------------------------------------------------------------------------
def month_name(d: date, lang: str, *, year: bool = False) -> str:
    name = MONTHS[lang][d.month - 1]
    return name + (f" de {d.year}" if lang == "es" else f" {d.year}") if year else name


def day(d: date, lang: str, *, month: bool = True, year: bool = False) -> str:
    """«14 de marzo de 2026»; without the month, «14»."""
    if not month:
        return str(d.day) if lang == "es" else f"the {_ordinal(d.day)}"
    if lang == "es":
        return f"{d.day} de {MONTHS['es'][d.month - 1]}" + (f" de {d.year}" if year else "")
    return f"{d.day} {MONTHS['en'][d.month - 1]}" + (f" {d.year}" if year else "")


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def on(d: date, lang: str, *, inside: Optional[date] = None, year: bool = False) -> str:
    """«el 14», «el 14 de marzo»; ``inside`` is the month being told, which is not said again."""
    month = inside is None or (inside.year, inside.month) != (d.year, d.month)
    year = year or bool(inside and inside.year != d.year)
    if lang == "es":
        return "el " + day(d, lang, month=month, year=year and month)
    return "on " + day(d, lang, month=month, year=year and month)


def span(a: date, b: date, lang: str, *, inside: Optional[date] = None) -> str:
    """«del 3 al 7 de abril», «del 30 de marzo al 2 de abril»."""
    if a == b:
        return on(a, lang, inside=inside)
    here = inside is not None and (inside.year, inside.month) == (a.year, a.month) == (b.year, b.month)
    if (a.year, a.month) == (b.year, b.month):
        if lang == "es":
            return f"del {a.day} al {b.day}" + ("" if here else f" de {MONTHS['es'][b.month - 1]}")
        return f"from the {_ordinal(a.day)} to the {_ordinal(b.day)}" + ("" if here else f" of {MONTHS['en'][b.month - 1]}")
    years = a.year != b.year
    return (f"del {day(a, lang, year=years)} al {day(b, lang, year=years)}" if lang == "es" else f"from {day(a, lang, year=years)} to {day(b, lang, year=years)}")


def in_month(d: date, lang: str, *, ref: Optional[date] = None) -> str:
    """«en marzo», with the year when it is another than that of ``ref``."""
    name = month_name(d, lang, year=ref is None or ref.year != d.year)
    return f"en {name}" if lang == "es" else f"in {name}"


# ---------------------------------------------------------------------------------------------------------------------
# captions
# ---------------------------------------------------------------------------------------------------------------------
#: ``(type, what): (Spanish, English)`` with ``{on}`` (the day). The type "" is the rest.
_CAPTIONS: dict[tuple[str, str], tuple[str, str]] = {
    ("", "started"): ("Empezó {on}", "Begun {on}"),
    ("", "finished"): ("Se terminó {on}", "Finished {on}"),
    ("", "made"): ("Se hizo {on}", "Made {on}"),
    ("", "arrived"): ("Llegó {on}", "Arrived {on}"),
    ("", "went"): ("{span}", "{span}"),
    ("", "read"): ("Se leyó {on}", "Read {on}"),
    ("", "played"): ("Se jugó {on}", "Played {on}"),
    ("", "learned"): ("Se aprobó {on}", "Passed {on}"),
    ("", "published"): ("Se publicó {on}", "Published {on}"),
    ("", "resumed"): ("Volvió {on}", "Taken up again {on}"),
    ("", "dropped"): ("Se dejó {on}", "Set aside {on}"),
    ("mesh", "made"): ("Salió de la impresora {on}", "Off the printer {on}"),
    ("print", "made"): ("Salió de la impresora {on}", "Off the printer {on}"),
    ("recipe", "made"): ("Se cocinó {on}", "Cooked {on}"),
    ("recipe", "arrived"): ("Entró en el recetario {on}", "Joined the recipes {on}"),
    ("image", "made"): ("Foto {of}", "Taken {on}"),
    ("audio", "made"): ("Se grabó {on}", "Recorded {on}"),
    ("video", "made"): ("Vídeo {of}", "Filmed {on}"),
    ("text", "made"): ("Se escribió {on}", "Written {on}"),
    ("document", "made"): ("Se escribió {on}", "Written {on}"),
    ("page", "made"): ("Se guardó {on}", "Saved {on}"),
    ("link", "made"): ("Se guardó {on}", "Saved {on}"),
    ("deck", "made"): ("Se montó {on}", "Put together {on}"),
    ("character", "made"): ("Apareció {on}", "First seen {on}"),
    ("place", "made"): ("Apareció {on}", "First seen {on}"),
    ("game", "arrived"): ("Entró en la estantería {on}", "Joined the shelf {on}"),
    ("game", "started"): ("Primera partida {on}", "First played {on}"),
    ("game", "finished"): ("Créditos finales {on}", "Credits {on}"),
    ("game", "dropped"): ("Se quedó ahí {on}", "Left there {on}"),
    ("code", "started"): ("Primer cambio {on}", "First change {on}"),
}


def caption(what: str, type_: str, at: date, until: Optional[date], lang: str, *, inside: Optional[date] = None, note: str = "") -> str:
    """«Salió de la impresora el 9. A la tercera.»"""
    pair = _CAPTIONS.get((type_.split("/")[0], what)) or _CAPTIONS.get(("", what)) or _CAPTIONS[("", "made")]
    text = pair[lang == "en"]
    if until and until != at:
        # What lasted says from when to when, whatever it was.
        text = {"es": "{span}", "en": "{span}"}[lang] if what in ("went", "made", "played", "read") else text
    where = on(at, lang, inside=inside)
    text = text.format(on=where, of=where.replace("el ", "del ", 1), span=span(at, until or at, lang, inside=inside))
    return sentence(text) + (" " + sentence(note) if note else "")


def noun(row: dict[str, Any], lang: str) -> str:
    pair = KIND_NOUNS.get(str(row.get("kind") or "")) or NOUNS.get(str(row.get("type") or "").split("/")[0])
    return pair[lang == "en"] if pair else ""


def named(row: dict[str, Any], lang: str) -> str:
    """«la receta «Bacalao dorado»» inside a sentence."""
    word = noun(row, lang)
    return f"{word} {quoted(row['title'], lang)}" if word else quoted(row["title"], lang)


# ---------------------------------------------------------------------------------------------------------------------
# what distinguished a month
# ---------------------------------------------------------------------------------------------------------------------
_SHARES = {
    "es": ((.95, "{all}"), (.72, "casi {all}"), (.52, "más de la mitad de {the}"), (.45, "cerca de la mitad de {the}"), (.31, "un tercio de {the}")),
    "en": ((.95, "all of {the}"), (.72, "nearly all of {the}"), (.52, "more than half of {the}"), (.45, "about half of {the}"), (.31, "a third of {the}")),
}


def share(part: float, unit: dict[str, Any], whole: str, lang: str) -> str:
    """«un tercio de las del año», «a third of the year's». ``whole``: «del año», «the year's»."""
    text = next((text for least, text in _SHARES[lang] if part >= least), "")
    article = "las" if unit["es"][0] in _FEMININE else "los"
    return text.format(all=("todas " if article == "las" else "todos ") + f"{article} {whole}", the=f"{article} {whole}") if lang == "es" else text.format(the=whole)


def peak(title: str, value: float, unit: dict[str, Any], before: float, part: float, best: bool, months: int, whole: str, lang: str) -> str:
    """A month that was mostly of one thing, with one comparison that is true of it."""
    said = amount(value, unit, lang)
    if months <= 1:
        tail = ""
    elif before and value > before * 1.05:
        tail = "más que en los dos meses anteriores juntos" if lang == "es" else "more than in the two months before put together"
    elif part >= .31:
        tail = share(part, unit, whole, lang)
    elif best:
        tail = "el mes que más" if lang == "es" else "its best month"
    else:
        tail = ""
    return sentence(f"{quoted(title, lang)}: {said}" + (f", {tail}" if tail else ""))


# ---------------------------------------------------------------------------------------------------------------------
# running text
# ---------------------------------------------------------------------------------------------------------------------
_CLAUSES: dict[tuple[str, str], tuple[str, str]] = {
    ("", "started"): ("empezó {it}", "{it} began"),
    ("", "finished"): ("se terminó {it}", "{it} was finished"),
    ("", "made"): ("se hizo {it}", "{it} was made"),
    ("", "arrived"): ("llegó {it}", "{it} arrived"),
    ("", "went"): ("hubo un viaje de {days}, {title}", "there was a trip of {days}, {title}"),
    ("", "read"): ("se leyó {it}", "{it} was read"),
    ("", "played"): ("se jugó {it}", "{it} was played"),
    ("", "learned"): ("se aprobó {it}", "{it} was passed"),
    ("", "published"): ("se publicó {it}", "{it} was published"),
    ("", "resumed"): ("volvió {it}", "{it} was taken up again"),
    ("", "dropped"): ("se dejó {it}", "{it} was set aside"),
    ("mesh", "made"): ("salió de la impresora {it}", "{it} came off the printer"),
    ("print", "made"): ("salió de la impresora {it}", "{it} came off the printer"),
    ("recipe", "made"): ("se cocinó {it}", "{it} was cooked"),
    ("recipe", "arrived"): ("entró en el recetario {it}", "{it} joined the recipes"),
    ("page", "made"): ("se guardó {it}", "{it} was saved"),
    ("link", "made"): ("se guardó {it}", "{it} was saved"),
    ("text", "made"): ("se escribió {it}", "{it} was written"),
    ("document", "made"): ("se escribió {it}", "{it} was written"),
}


def clause(row: dict[str, Any], days: int, lang: str) -> str:
    """«se cocinó la receta «Bacalao dorado»», without saying when."""
    pair = _CLAUSES.get((str(row.get("type") or "").split("/")[0], row["what"])) or _CLAUSES[("", row["what"])]
    if row["what"] == "went" and days <= 1:
        pair = ("hubo un día fuera, {title}", "there was a day away, {title}")
    unit = {"es": ["día", "días"], "en": ["day", "days"]}
    return pair[lang == "en"].format(it=named(row, lang), title=quoted(row["title"], lang), days=amount(max(1, days), unit, lang))


#: How a list of small things of one kind is headed: ``type or what: (Spanish, English)``.
HEADS: dict[str, tuple[str, str]] = {
    "recipe": ("En la cocina", "In the kitchen"), "mesh": ("De la impresora", "Off the printer"), "print": ("De la impresora", "Off the printer"),
    "page": ("Lecturas", "Reading"), "link": ("Lecturas", "Reading"), "image": ("Fotos", "Photographs"), "game": ("Juegos", "Games"),
    "document": ("Escrito", "Written"), "text": ("Escrito", "Written"), "code": ("Código", "Code"), "deck": ("Presentaciones", "Presentations"),
    "design": ("Diseños", "Designs"), "audio": ("Audios", "Recordings"), "video": ("Vídeos", "Videos"), "card": ("Estudio", "Study"),
    "character": ("Personajes", "Characters"), "place": ("Lugares", "Places"), "table": ("Tablas", "Tables"), "item": ("Objetos", "Objects"),
    "product": ("Paquetes", "Parcels"), "task": ("Tareas", "Tasks"), "expense": ("Gastos", "Expenses"), "deadline": ("Citas", "Dates"),
}


def many(n: int, unit: dict[str, Any], usual: float, lang: str) -> str:
    """«Catorce recetas; un mes corriente fueron tres.»"""
    said, common = amount(n, unit, lang), max(1, round(usual))
    feminine = unit["es"][0] in _FEMININE
    if lang == "es":
        other = "una o ninguna" if usual < .8 and feminine else "uno o ninguno" if usual < .8 else ("una" if feminine else "uno") if common == 1 else spelled(common, lang, feminine)
        return sentence(f"{said}. En un mes corriente, {other}")
    return sentence(f"{said}. In an ordinary month, {'one or none' if usual < .8 else spelled(common, lang)}")
