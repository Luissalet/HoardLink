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
    r"(?:^|(?<=\s))#{1,6}\s+", r"\*\*|__|`+", r"\(\s*\)|\[\s*\]", r"[⭐📌]", r"^\s*(?:Fecha|Date):\s*[\d-]+"))
#: The head of a note as its file has it, and what is left of one when the piece begins half way.
_HEAD = re.compile(r"^.{0,400}?\b(?:hub_key|permalink|aliases|tags):.*?(?:\s---\s|$)|^\S*\"?\s*---\s+", re.IGNORECASE | re.DOTALL)
_KEYS = re.compile(r"\b(?:tags|date|created|updated|hub_key|permalink|aliases|id|type|source):\s*(?:\[[^\]]*\]|\"[^\"]*\"?|\S+)", re.IGNORECASE)
_WEB = re.compile(r"\]?\(?https?://(?:www\.)?([^/\s)]+)[^\s)]*\)?")
_CODE = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)+")
_LINKS = ((re.compile(r"\[\[[^\]|]+\|([^\]]+)\]\]"), r"\1"), (re.compile(r"\[\[([^\]]+)\]\]"), r"\1"), (re.compile(r"!?\[([^\]]*)\]\([^)\s]*\)?"), r"\1"))
_NOBODY = frozenset({"", "capture", "document", "note", "untitled", "sin titulo", "entity", "concept", "text", "page", "item"})


def readable(text: Any) -> str:
    """The words, without what the memory writes for itself."""
    said = re.sub(r"(^|\[\[|\s)identity\s+(?=\S)", r"\1", str(text or "").lstrip("… "), flags=re.IGNORECASE)
    said = _LISTED.sub(" ", _FROM.sub(" ", said))
    if _KEYS.search(said) and "hub_key" in said or re.match(r"\S*\"?\s*---\s", said):
        said = _KEYS.sub(" ", _HEAD.sub(" ", said) if "---" in said else said)
        said = re.sub(r"^\s*\d{4}-\d\d-\d\dT[\d:.+Z-]+", " ", said)
    for shape, put in _LINKS:
        said = shape.sub(put, said)
    said = _WEB.sub(r" \1 ", said)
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
    said = re.sub(r"^(?:\d+\.\s+|\d+\s*\|\s*)", "", readable(title))
    if fold(said) not in _NOBODY and said != uri.rsplit("/", 1)[-1]:
        return said
    begins = re.sub(r"^(?:\d+\.\s+|\d+\s*\|\s*)", "", readable(text))
    first = re.split(r"\s·\s|\s—\s|\s\|\s|(?<=[.!?])\s", begins, maxsplit=1)[0]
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


def address(uri: str) -> str:
    """The one address of a thing that the memory also calls ``document/<kind>-<number>``."""
    kept = re.fullmatch(r"hoard://([^/]+)/document/([a-z]+)-(\d+)", uri)
    uri = f"hoard://{kept[1]}/{kept[2]}/{kept[3]}" if kept else uri
    return uri.replace("hoard://darwin/capture/", "hoard://darwin/source/")


def _name(title: str) -> str:
    return re.sub(r"[\W_]+", " ", re.sub(r"\.(?:docx?|pdf|md|txt|html?|pptx?)$", "", re.sub(r"^(?:enlace|link):\s*", "", fold(title)))).strip()


def _same(a: str, b: str) -> bool:
    """Two names of the same: one is the other with something around it."""
    short, long = sorted((a, b), key=len)
    return a == b or len(short) > 24 and short in long


def tell(hits: Iterable[dict[str, Any]], asked: Asked, shown: Iterable[dict[str, Any]], limit: int = 5) -> list[dict[str, Any]]:
    """What of ``hits`` (:func:`search.mopple_hits`) is worth saying below ``shown`` (rows with uri, app and title): each once.
    ``of`` is there when the row stands for the thing the memory speaks of, which whoever calls has to know."""
    hits, names = list(hits), {}
    seen = [(address(r["uri"]), r.get("app") or "", _name(r.get("title") or "")) for r in shown]
    pieces: set[str] = set()
    for h in hits:
        if h.get("app") in OWN and (of := about(h.get("title"), h.get("snippet"))):
            names.setdefault(_name(readable(h.get("title"))), of)
    out: list[dict[str, Any]] = []
    for h in hits:
        app, uri = str(h.get("app") or ""), str(h.get("ref") or h.get("uri") or h.get("id") or "")
        text = readable(h.get("snippet"))
        title = title_of(h.get("title"), h.get("snippet"), uri)
        name = _name(title)
        of = (about(h.get("title"), h.get("snippet")) or names.get(name, "")) if app in OWN else ""
        uri, app = (of, of.split("/")[2]) if of else (address(uri), app)
        more, piece = _name(text).replace(name, "", 1).strip(), _name(text)[:80]
        if not uri or not name or _CODE.fullmatch(title) or (app in OWN or h.get("kind") == "entity") and len(re.findall(r"[^\W\d]{2,}", more)) < 3:
            continue                                                    # a name with nothing under it, or the name of a tool
        if any(u == uri or a == app and _same(t, name) for u, a, t in seen) or len(piece) > 40 and piece in pieces:
            continue
        if not enough(asked, title, text, " ".join(h.get("matched_words") or [])):
            continue
        seen.append((uri, app, name))
        pieces.add(piece)
        text = re.sub(r"^(?:\d+\.\s+|\d+\s*\|\s*)", "", text)
        text = text[len(title):].lstrip(" |·—–:.-➖") if text.startswith(title) else text       # it is said already, right above
        out.append({"uri": uri, "app": app, "kind": uri.split("/")[3] if uri.count("/") > 3 else h.get("kind") or "", "title": title, "locator": "" if of or uri != str(h.get("ref") or uri) else h.get("locator") or "",
                    "updated": h.get("date") or None, "found": marked(text if len(more) >= 3 else "", asked), "memory": True, "own": app in OWN,
                    **({"of": True} if of else {"open": h.get("open") or {}} if uri == h.get("ref") else {})})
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
    if about(item.get("title"), text) or len(re.findall(r"[^\W\d]{2,}", _name(said).replace(_name(title), "", 1))) < 3:
        return None
    return title, said


__all__ = ["OWN", "about", "enough", "keeps", "marked", "readable", "tell", "title_of"]
