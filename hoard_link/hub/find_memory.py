"""What the memory answers, as a person reads it: the thing itself when the memory only speaks of one, a note with its text and
nothing of how it is kept. Pure; ``find.py`` asks and says it.

The memory keeps three sorts of answers. A passage of a thing that an app has (a paper, a page): it is that thing. A card of
something that happened to one («identity …», «Origen: kafka · kafka.document.archived», its number): it is that thing too. And
what nobody else has, a note or an agreement: that is shown, without numbers, brackets or headings that say nothing."""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from .find_index import WORD, fold
from .find_words import Asked, low, stem

#: What these keep has no app that shows it: it lives in the memory.
OWN = frozenset({"faustus", "mopple", "agents"})
TEXT_MAX = 210
ENOUGH = 0.6                    # this much of what was asked is in it, or it is not said

_ID = r"(?:\b[a-z]{1,4}_[0-9a-z]{10,}\b|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f-]{20,}|\b[0-9a-f]{20,}\b|\blegacy-[\w-]+)"
_IDS = re.compile(_ID)
_FROM = re.compile(r"(?:Origen|Origin|Source):\s*([a-z][\w-]*)\s*·\s*\1\.([\w-]+)\.[\w-]+(?:\s*·\s*\d{4}-\d\d-\d\d(?:[ T]\d\d:\d\d)?)?(?:\s*\(\[\[[^\]]*\]\]\))?", re.IGNORECASE)
_LISTED = re.compile(r"(?:Enlaces|Links):\s*(?:\[\[[^\]]*\]\][,;\s]*)+", re.IGNORECASE)
_OUT = tuple(re.compile(p, re.IGNORECASE | re.MULTILINE) for p in (
    r"\(?hoard://[^\s)\]]+\)?", r"#{1,6}\s*(?:Relations|Relaciones|Links|Enlaces|Observations|Observaciones)\b", r"\*\([^)*]*\)?\*?",
    r"(?:^|(?<=\s))#{1,6}\s+", r"\*\*|__|`+", r"\(\s*\)|\[\s*\]", r"[⭐📌]"))
_LINKS = ((re.compile(r"\[\[[^\]|]+\|([^\]]+)\]\]"), r"\1"), (re.compile(r"\[\[([^\]]+)\]\]"), r"\1"), (re.compile(r"!?\[([^\]]*)\]\([^)\s]*\)?"), r"\1"))
_NOBODY = frozenset({"", "capture", "document", "note", "untitled", "sin titulo", "entity", "concept", "text", "page", "item"})


def readable(text: Any) -> str:
    """The words, without what the memory writes for itself."""
    said = re.sub(r"(^|\[\[|\s)identity\s+(?=\S)", r"\1", str(text or ""), flags=re.IGNORECASE)
    said = _LISTED.sub(" ", _FROM.sub(" ", said))
    for shape, put in _LINKS:
        said = shape.sub(put, said)
    for shape in _OUT:
        said = shape.sub(" ", said)
    said = _IDS.sub(" ", said)
    said = re.sub(r"\s+([,.;:])", r"\1", re.sub(r"\s+", " ", said))
    said = re.sub(r"(?:\s*[·—|]\s*){2,}", " · ", said)
    return re.sub(r"^[\s·—|…,.;:\-]+|[\s·—|:\-]+$", "", said)


def about(*texts: Any) -> str:
    """The address of the thing a card of the memory speaks of, or ""."""
    said = " ".join(str(t or "") for t in texts)
    origin, number = _FROM.search(said), re.search(r"\b[a-z]{1,4}_[0-9a-z]{10,}\b", said)
    return f"hoard://{origin[1].lower()}/{origin[2].lower()}/{number[0]}" if origin and number else ""


def title_of(title: Any, text: Any, uri: str = "") -> str:
    """A name a person knows it by; without one, how its text begins."""
    said = re.sub(r"^\d+\.\s+", "", readable(title))
    if fold(said) not in _NOBODY and said != uri.rsplit("/", 1)[-1]:
        return said
    begins = re.sub(r"^\d+\.\s+", "", readable(text))
    first = re.split(r"\s·\s|\s—\s|(?<=[.!?])\s", begins, maxsplit=1)[0]
    return first if len(first) <= 90 else first[:90].rsplit(" ", 1)[0] + "…"


def marked(text: str, asked: Asked) -> dict[str, Any]:
    """The piece of ``text`` that answers, with the words found: what ``found`` is in :mod:`find`."""
    ways = {w for t in asked.terms for w in (t.ways or {t.root: 1.0})}
    even = low(text) if len(low(text)) == len(text) else text.lower()
    spots = [(m.start(), m.end()) for m in WORD.finditer(even) if stem(m.group()) in ways]
    start = 0
    if len(text) > TEXT_MAX and spots and spots[0][0] > 60:
        start = text.rfind(" ", 0, spots[0][0] - 30) + 1
    end = len(text) if len(text) - start <= TEXT_MAX else max(text.rfind(" ", start, start + TEXT_MAX), start + TEXT_MAX // 2)
    return {"text": text[start:end], "marks": [[a - start, b - start] for a, b in spots if a >= start and b <= end], "at": None, "before": start > 0, "after": end < len(text), "by": ["words"] if spots else ["meaning"]}


def enough(asked: Asked, *texts: Any) -> bool:
    """Whether most of what was asked is said there: the memory also answers with what is only near."""
    terms = [t for t in asked.terms if t.weight >= 0.4]
    if not terms:
        return True
    there = {stem(w) for t in texts for w in WORD.findall(low(str(t or "")))}
    has = sum(t.weight for t in terms if there & set(t.ways or {t.root: 1.0}) or t.prefix and any(w.startswith(t.prefix) for w in there))
    return has >= ENOUGH * sum(t.weight for t in terms)


def _number(uri: str) -> str:
    end = re.search(r"(\d+)$", uri)
    return end[1] if end else ""


def tell(hits: Iterable[dict[str, Any]], asked: Asked, shown: Iterable[dict[str, Any]], limit: int = 5) -> list[dict[str, Any]]:
    """What of ``hits`` (:func:`search.mopple_hits`) is worth saying below ``shown`` (rows with uri, app and title): each once.
    ``of`` is there when the row stands for the thing the memory speaks of, which whoever calls has to know."""
    hits, seen, names = list(hits), [(r["uri"], r.get("app") or "", fold(r.get("title") or "")) for r in shown], {}
    for h in hits:
        if h.get("app") in OWN and (of := about(h.get("title"), h.get("snippet"))):
            names.setdefault(fold(readable(h.get("title"))), of)
    out: list[dict[str, Any]] = []
    for h in hits:
        app, uri = str(h.get("app") or ""), str(h.get("ref") or h.get("uri") or h.get("id") or "")
        text = readable(h.get("snippet"))
        title = title_of(h.get("title"), h.get("snippet"), uri)
        of = (about(h.get("title"), h.get("snippet")) or names.get(fold(title), "")) if app in OWN else ""
        uri, app = of or uri, of.split("/")[2] if of else app
        name, number = fold(title), _number(uri)
        more = fold(text).replace(name, "", 1).strip(" .,:;…-")
        if not uri or not title or (app in OWN or h.get("kind") in ("entity", "gap")) and len(more) < 12:
            continue                                                    # only a name: it says nothing
        if any(u == uri or a == app and (t == name or number and _number(u) == number and (t in fold(text) or name in t)) for u, a, t in seen):
            continue
        if not enough(asked, title, text, " ".join(h.get("matched_words") or [])):
            continue
        seen.append((uri, app, name))
        out.append({"uri": uri, "app": app, "kind": h.get("kind") or "", "title": title, "locator": "" if of else h.get("locator") or "", "updated": h.get("date") or None,
                    "found": marked(text, asked), "memory": True, "own": app in OWN, **({"of": True} if of else {"open": h.get("open") or {}})})
        if len(out) >= limit:
            break
    return out


def keeps(item: dict[str, Any], app: str) -> Optional[tuple[str, str]]:
    """Title and text of something the memory keeps, for the index, or None when it only speaks of a thing that is there already."""
    title, text = str(item.get("title") or "").strip(), str(item.get("text") or "")
    if app not in OWN:
        return title, text
    said = readable(text)
    title = title_of(title, text, str(item.get("uri") or ""))
    if about(item.get("title"), text) or len(fold(said).replace(fold(title), "", 1).strip(" .,:;…-")) < 12:
        return None
    return title, said


__all__ = ["OWN", "about", "enough", "keeps", "marked", "readable", "tell", "title_of"]
