"""«2026», «marzo», «este verano», «los últimos 90 días», «del 3 al 7 de abril», «desde que empecé la novela»: the stretch of time
a yearbook is about, from how a person says it (:func:`read`). What names a thing instead of a date is left to who knows the
things: ``{"since": words}`` or ``{"about": words}``."""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Optional

from .. import fam_materials as fm
from .yearbook_words import MONTHS, month_name

_MONTH = {fm._fold(name): i + 1 for names in MONTHS.values() for i, name in enumerate(names)} | {"setiembre": 9}
_MONTH_RE = "|".join(sorted(_MONTH, key=len, reverse=True))
_SEASONS = {"primavera": ("03-20", "06-20"), "spring": ("03-20", "06-20"), "verano": ("06-21", "09-22"), "summer": ("06-21", "09-22"),
            "otono": ("09-23", "12-20"), "autumn": ("09-23", "12-20"), "fall": ("09-23", "12-20"), "invierno": ("12-21", "03-19"), "winter": ("12-21", "03-19")}
_SEASON_NAMES = {"primavera": ("Primavera", "Spring"), "spring": ("Primavera", "Spring"), "verano": ("Verano", "Summer"), "summer": ("Verano", "Summer"), "otono": ("Otoño", "Autumn"),
                 "autumn": ("Otoño", "Autumn"), "fall": ("Otoño", "Autumn"), "invierno": ("Invierno", "Winter"), "winter": ("Invierno", "Winter")}


def month_end(y: int, m: int) -> date:
    return date(y + m // 12, m % 12 + 1, 1) - timedelta(days=1)


def span(first: date, last: date, kind: str, es: str, en: str, **more: Any) -> dict[str, Any]:
    return {"from": first.isoformat(), "to": last.isoformat(), "kind": kind, "label": {"es": es, "en": en}, **more}


def year(y: int) -> dict[str, Any]:
    return span(date(y, 1, 1), date(y, 12, 31), "year", str(y), str(y))


def month(y: int, m: int) -> dict[str, Any]:
    first = date(y, m, 1)
    es, en = month_name(first, "es", year=True), month_name(first, "en", year=True)
    return span(first, month_end(y, m), "month", es[0].upper() + es[1:], en)


def dates(first: date, last: date) -> dict[str, Any]:
    if first.day == 1 and first.month == 1 and last == date(first.year, 12, 31):
        return year(first.year)
    if first.day == 1 and last == month_end(first.year, first.month):
        return month(first.year, first.month)

    if (last - first).days < 28:
        a = f"{first.day} de {month_name(first, 'es')}" if first.month != last.month else str(first.day)
        b = f"{first.day} {month_name(first, 'en')}" if first.month != last.month else str(first.day)
        return span(first, last, "dates", f"{a} a {last.day} de {month_name(last, 'es', year=True)}" if first != last else f"{first.day} de {month_name(first, 'es', year=True)}",
                    f"{b} to {last.day} {month_name(last, 'en', year=True)}" if first != last else f"{first.day} {month_name(first, 'en', year=True)}")

    def said(lang: str) -> str:
        a, b = month_name(first, lang, year=first.year != last.year), month_name(last, lang, year=True)
        text = b if a == month_name(last, lang) and first.year == last.year else f"{a} {'a' if lang == 'es' else 'to'} {b}"
        return text[0].upper() + text[1:]
    return span(first, last, "dates", said("es"), said("en"))


def read(text: Any, today: date) -> Optional[dict[str, Any]]:
    """The stretch, ``{"since": words}`` / ``{"about": words}`` when it names a thing, or None when it says nothing."""
    said = " ".join(fm._fold(text).replace("«", "").replace("»", "").replace('"', "").split()).strip(" .")
    if not said:
        return None
    if re.fullmatch(r"(?:el (?:ano )?|ano |year )?(?:de )?(?:19|20)\d\d", said):
        return year(int(said[-4:]))
    if re.fullmatch(r"(?:este|mi|tu|el) ano|this year|my year", said):
        return year(today.year)
    if re.fullmatch(r"(?:el )?ano pasado|last year", said):
        return year(today.year - 1)
    if re.fullmatch(r"este mes|this month", said):
        return month(today.year, today.month)
    if re.fullmatch(r"(?:el )?mes pasado|last month", said):
        y, m = divmod(today.year * 12 + today.month - 2, 12)
        return month(y, m + 1)
    found = re.fullmatch(rf"(?:en |in )?({_MONTH_RE})(?: (?:de(?:l)? )?((?:19|20)\d\d))?", said)
    if found:
        m = _MONTH[found[1]]
        return month(int(found[2]) if found[2] else today.year - (m > today.month), m)
    found = re.fullmatch(rf"(?:este |el |la |this )?({'|'.join(_SEASONS)})(?: (?:de(?:l)? )?((?:19|20)\d\d))?", said)
    if found:
        a, b = _SEASONS[found[1]]
        y = int(found[2]) if found[2] else today.year
        first = date.fromisoformat(f"{y - (a > b)}-{a}")
        if not found[2] and first > today:
            y, first = y - 1, date.fromisoformat(f"{y - 1 - (a > b)}-{a}")
        es, en = _SEASON_NAMES[found[1]]
        return span(first, date.fromisoformat(f"{y}-{b}"), "dates", f"{es} de {y}", f"{en} {y}")
    found = re.fullmatch(r"(?:los |las |the )?(?:ultim[oa]s|last) (\d{1,3}) (dias|semanas|meses|days|weeks|months)", said)
    if found:
        n = int(found[1]) * {"d": 1, "s": 7, "w": 7, "m": 30}[found[2][0]]
        return dates(today - timedelta(days=max(1, n) - 1), today)
    found = re.fullmatch(rf"(?:del|from) (\d{{1,2}})(?: de ({_MONTH_RE}))? (?:al|to|a) (\d{{1,2}})(?: de| of)? ({_MONTH_RE})(?: (?:de(?:l)? )?((?:19|20)\d\d))?", said)
    if found:
        m2 = _MONTH[found[4]]
        y = int(found[5]) if found[5] else today.year - (m2 > today.month)
        m1 = _MONTH[found[2]] if found[2] else m2
        try:
            return dates(date(y - (m1 > m2), m1, int(found[1])), date(y, m2, int(found[3])))
        except ValueError:
            return None
    found = re.fullmatch(r"(?:del? |from )?(\d{4}-\d\d-\d\d) (?:a|al|to|/|-) (\d{4}-\d\d-\d\d)", said)
    if found:
        try:
            a, b = date.fromisoformat(found[1]), date.fromisoformat(found[2])
        except ValueError:
            return None
        return dates(a, b) if a <= b else None
    found = re.fullmatch(r"(?:desde|since) (?:que )?(?:i )?(?:empece|empezo|comence|comenzo|arranque|started|began|llego|tengo|estrene) (?:con |a |with )?(?:el |la |los |las |mi |mis |the |my |un |una )?(.+)", said)
    if found:
        return {"since": found[1]}
    found = re.fullmatch(r"(?:desde|since) (.+)", said)
    if found:
        inner = read(re.sub(r"^(?:el|la) ", "", found[1]), today)
        if inner and "from" in inner:
            first = date.fromisoformat(inner["from"])
            return dates(first, today) if first <= today else None
        return {"since": found[1]}
    return {"about": re.sub(r"^(?:(?:el|la|the|mi|my) )?(?:proyecto|project) ", "", said)}
